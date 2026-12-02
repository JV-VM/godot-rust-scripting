use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::rc::Rc;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use godot::builtin::{AnyDictionary, Array, VarDictionary};
use godot::classes::{
    ClassDb, Engine, FileAccess, IScriptExtension, Object, Script, ScriptExtension, ScriptLanguage,
};
use godot::global::Error;
use godot::meta::ClassId;
use godot::meta::conv::RawPtr;
use godot::meta::error::CallErrorType;
use godot::obj::script::{ScriptInstance, SiMut, create_script_instance};
use godot::prelude::*;
use godot::register::info::{MethodFlags, MethodInfo, PropertyInfo, PropertyUsageFlags};

use crate::{bridge, debug, editor, language, profiling, runtime};

#[derive(GodotClass)]
#[class(base = ScriptExtension, tool, init)]
pub struct RustScript {
    #[var(rename=rust_source_code, get=get_embedded_source, set=set_embedded_source, usage_flags=[STORAGE])]
    source_code: GString,
    last_path: std::sync::Mutex<GString>,
    // Instances can check this without borrowing a Godot object on every callback.
    revision: Arc<AtomicU64>,
    base: Base<ScriptExtension>,
}

impl RustScript {
    pub fn with_source(source: GString) -> Gd<Self> {
        let mut script = Self::new_gd();
        script.bind_mut().source_code = source;
        script
    }

    pub(crate) fn reload_from_disk(mut script: Gd<Self>) {
        let path = script.get_path();
        if !FileAccess::file_exists(&path) {
            return;
        }
        let source = FileAccess::get_file_as_string(&path);
        if source != script.bind().source_code {
            let mut binding = script.bind_mut();
            binding.source_code = source;
            binding.revision.fetch_add(1, Ordering::Release);
            drop(binding);
            script.emit_changed();
        }
    }

    fn source_path(&self) -> String {
        let path = self.base().get_path();
        // FileSystemDock uses Resource::set_path(), which does not invoke the
        // separate _set_path_cache virtual. Reconcile at cold script entry.
        if godot::init::is_main_thread() {
            self.track_path(path.clone());
        }
        path.to_string()
    }
    fn track_path(&self, path: GString) {
        let old = std::mem::replace(
            &mut *self.last_path.lock().unwrap_or_else(|e| e.into_inner()),
            path.clone(),
        );
        if old != path && godot::init::is_main_thread() {
            crate::format::resource_moved(&old.to_string(), &path.to_string(), self.has_marker());
            crate::source_identity::moved(&old.to_string(), &path.to_string());
            // A path change is metadata, not a behavior revision. Replacing
            // the compiled instance here would discard ordinary Rust fields.
            crate::runtime::mark_dirty();
        }
    }

    fn doc_name(&self) -> String {
        editor::metadata(&self.source_code.to_string())
            .global_name
            .unwrap_or_else(|| {
                let path = self.source_path();
                let stem = path
                    .rsplit('/')
                    .next()
                    .unwrap_or("RustScript")
                    .trim_end_matches(".rs");
                format!("RustScript_{stem}")
            })
    }

    fn has_marker(&self) -> bool {
        editor::has_script_marker(&self.source_code.to_string())
    }

    pub(crate) fn compiled_behavior(&self) -> Option<Box<dyn bridge::RustNodeScript>> {
        // Source resources may be read by native editor preview/I/O workers.
        // User factories, Rc behavior and attached instances remain main-only.
        if !godot::init::is_main_thread() {
            return None;
        }
        crate::format::resource_moved("", &self.source_path(), self.has_marker());
        let ancestors = self.ancestor_paths().ok()?;
        if ancestors.is_empty() {
            return bridge::create(&self.source_path())
                .or_else(|| bridge::create_embedded(&self.source_code.to_string()));
        }
        let mut layers = Vec::new();
        let paths = ancestors
            .into_iter()
            .chain(std::iter::once(self.source_path()))
            .collect::<Vec<_>>();
        for path in &paths {
            layers.push(bridge::create(&path)?);
        }
        Some(Box::new(bridge::CompositeScript::new(paths, layers)))
    }

    fn ancestor_paths(&self) -> Result<Vec<String>, String> {
        editor::script_ancestors(&self.source_path(), &self.source_code.to_string(), |path| {
            let path = GString::from(path);
            FileAccess::file_exists(&path)
                .then(|| FileAccess::get_file_as_string(&path).to_string())
        })
    }

    pub(crate) fn callback_methods(&self) -> editor::CallbackMethods {
        let mut callbacks = editor::callback_methods(&self.source_code.to_string());
        if let Ok(ancestors) = self.ancestor_paths() {
            for path in ancestors {
                callbacks.merge(editor::callback_methods(
                    &FileAccess::get_file_as_string(&GString::from(path.as_str())).to_string(),
                ));
            }
        }
        callbacks
    }

    pub(crate) fn callback_lines(&self) -> HashMap<String, i32> {
        editor::symbols(&self.source_code.to_string())
            .into_iter()
            .map(|symbol| (symbol.name, symbol.line))
            .collect()
    }

    pub(crate) fn source_revision(&self) -> u64 {
        self.revision.load(Ordering::Acquire)
    }

    unsafe fn make_instance(
        &self,
        for_object: Gd<Object>,
        placeholder: bool,
    ) -> RawPtr<*mut c_void> {
        if !godot::init::is_main_thread() {
            godot_error!("Rust script instances must be created on Godot's main thread");
            return unsafe { RawPtr::null() };
        }
        if !self.is_valid() {
            return unsafe { RawPtr::null() };
        }
        debug::refresh_active();
        let mut behavior = self
            .compiled_behavior()
            .unwrap_or_else(|| Box::new(bridge::UncompiledScript));
        let in_editor = Engine::singleton().is_editor_hint();
        let can_execute = execution_allowed(placeholder, in_editor, behavior.is_editor_tool());
        let initialize_default =
            can_execute && !crate::script_api::explicit_construction(for_object.instance_id());
        if initialize_default {
            let result = catch_unwind(AssertUnwindSafe(|| -> Result<(), GString> {
                let args =
                    crate::script_api::arguments(behavior.as_ref(), &behavior.constructor(), &[])?;
                behavior.initialize(&mut for_object.clone(), &args.iter().collect::<Vec<_>>())
            }));
            match result {
                Ok(Ok(())) => {}
                Ok(Err(error)) => {
                    godot_error!(
                        "Rust default constructor failed for {}: {}",
                        self.source_path(),
                        error
                    );
                    return unsafe { RawPtr::null() };
                }
                Err(error) => {
                    godot_error!(
                        "Rust default constructor panicked for {}: {}",
                        self.source_path(),
                        debug::panic_text(error.as_ref())
                    );
                    return unsafe { RawPtr::null() };
                }
            }
        }
        let Some(language) = language() else {
            return unsafe { RawPtr::null() };
        };
        let mut callbacks = if can_execute {
            self.callback_methods()
        } else {
            Default::default()
        };
        // Registration happens in _ready, including for scripts that only
        // declare a process callback. Godot still owns the script instance.
        if !placeholder && runtime::enabled() && (callbacks.process || callbacks.physics_process) {
            callbacks.ready = true;
        }
        let method_names = behavior
            .methods()
            .into_iter()
            .map(|method| StringName::from(method.name))
            .collect();
        let native_attachment =
            match crate::native_spaces::install(&for_object, behavior.as_ref(), can_execute) {
                Ok(attachment) => attachment,
                Err(()) => return unsafe { RawPtr::null() },
            };
        let shared = Rc::new(crate::dispatch_state::State::new(
            behavior,
            native_attachment,
        ));
        shared.set_owner(for_object.instance_id());
        crate::ownership::bind(for_object.instance_id(), &shared);
        let parallel = if can_execute {
            shared
                .borrow()
                .as_ref()
                .and_then(|behavior| behavior.parallel_callbacks())
                .map(|endpoint| crate::parallel::Binding::create(endpoint, &shared))
        } else {
            None
        };
        let parallel_enabled = parallel.is_some();
        if parallel_enabled {
            callbacks.process = true;
            callbacks.physics_process = true;
            callbacks.ready = true;
        }
        let shared_for_live_owner = Rc::clone(&shared);
        let applied_revision = Rc::new(Cell::new(self.source_revision()));
        let batching = Rc::new(Cell::new(false));
        let script = self.to_gd();
        let source_path = self.source_path();
        let mut category = PropertyInfo::new_var::<Variant>(&self.doc_name());
        category.usage = PropertyUsageFlags::CATEGORY;
        category.hint_info.hint_string = source_path.as_str().into();
        let mut instance = RustScriptInstance {
            owner_id: for_object.instance_id(),
            category,
            script: script.clone().upcast(),
            script_revision: Arc::clone(&self.revision),
            applied_revision: Rc::clone(&applied_revision),
            batching: Rc::clone(&batching),
            language: language.upcast(),
            behavior: shared,
            parallel,
            initialized: initialize_default,
            cached_properties: RefCell::new(Vec::new()),
            cached_reverts: RefCell::new(HashMap::new()),
            editor_values: RefCell::new(HashMap::new()),
            cached_methods: Vec::new(),
            specific: crate::class_callbacks::active(&callbacks, &self.get_instance_base_type()),
            specific_names: HashMap::new(),
            method_names,
            revision: self.source_revision(),
            placeholder,
            in_editor,
            can_execute,
            callback_names: CallbackNames::new(
                ClassDb::singleton().is_parent_class(&self.get_instance_base_type(), "Node"),
            ),
            callbacks,
            lines: self.callback_lines(),
        };
        instance.specific_names = instance
            .specific
            .iter()
            .map(|kind| (StringName::from(kind.name()), *kind))
            .collect();
        instance.get_property_list();
        instance.cached_methods = instance.get_method_list();
        let process_line = instance.lines.get("process").copied().unwrap_or(0);
        let physics_line = instance.lines.get("physics_process").copied().unwrap_or(0);
        let result = unsafe { create_script_instance(instance, for_object.clone()) };
        // The factory moved this exact State into RustScriptInstance; its Drop
        // detaches before Godot releases the opaque native instance.
        unsafe { shared_for_live_owner.set_native_instance(result) };
        // Godot does not send _ready again when a script is attached to a node
        // that is already in the tree. Register it here as well as in _ready.
        if can_execute {
            if let Ok(mut node) = for_object.clone().try_cast::<godot::classes::Node>() {
                if node.is_inside_tree() {
                    if parallel_enabled {
                        crate::parallel::ensure_runtime(&for_object);
                    } else {
                        runtime::register(
                            &for_object,
                            &shared_for_live_owner,
                            &script,
                            &self.revision,
                            &applied_revision,
                            &batching,
                            &source_path,
                            callbacks.process,
                            callbacks.physics_process,
                            process_line,
                            physics_line,
                        );
                    }
                    // Godot does not run _ready again for a script attached to
                    // an already active node, so enable its declared callbacks.
                    if callbacks.process {
                        node.set_process(true);
                    }
                    if callbacks.physics_process {
                        node.set_physics_process(true);
                    }
                }
            }
        }
        result
    }
}

#[godot_api]
impl RustScript {
    #[func]
    fn _rust_has_live_instances(&self) -> bool {
        crate::ownership::has_script_instances(self.to_gd().instance_id())
    }
    #[func]
    fn _script_call_static(
        &self,
        method: StringName,
        arguments: godot::builtin::VarArray,
    ) -> VarDictionary {
        crate::script_api::native_static_bridge(self, method, arguments)
    }
    #[func]
    fn get_embedded_source(&self) -> GString {
        self.source_code.clone()
    }
    #[func]
    fn set_embedded_source(&mut self, code: GString) {
        if self.source_code != code {
            self.source_code = code;
            self.revision.fetch_add(1, Ordering::Release);
        }
    }
    #[func]
    fn native_contract_errors(&self) -> PackedStringArray {
        self.compiled_behavior()
            .map(|b| {
                crate::native_virtuals::errors(b.as_ref(), &self.get_instance_base_type())
                    .into_iter()
                    .map(|s| GString::from(s.as_str()))
                    .collect()
            })
            .unwrap_or_default()
    }

    #[func(gd_self)]
    fn instantiate(script: Gd<Self>, arguments: godot::builtin::VarArray) -> Variant {
        crate::script_api::instantiate(script, arguments)
    }
    #[func]
    fn invoke_static(&self, method: StringName, arguments: godot::builtin::VarArray) -> Variant {
        crate::script_api::invoke_static(self, method, arguments)
    }
    #[func]
    fn get_static_method_list(&self) -> Array<AnyDictionary> {
        crate::script_api::get_static_method_list(self)
    }
}

#[godot_api]
impl IScriptExtension for RustScript {
    fn editor_can_reload_from_file(&mut self) -> bool {
        true
    }
    fn can_instantiate(&self) -> bool {
        // A valid source-only script should take Godot's editor placeholder path
        // until a new process loads the compiled Rust library.
        self.is_valid() && self.compiled_behavior().is_some()
    }
    fn get_base_script(&self) -> Option<Gd<Script>> {
        self.ancestor_paths().ok()?;
        let parent = editor::metadata(&self.source_code.to_string()).parent_script?;
        godot::classes::ResourceLoader::singleton()
            .load(parent.as_str())?
            .try_cast::<Script>()
            .ok()
    }
    fn get_global_name(&self) -> StringName {
        editor::metadata(&self.source_code.to_string())
            .global_name
            .map_or_else(StringName::default, |name| StringName::from(name.as_str()))
    }
    fn inherits_script(&self, script: Gd<Script>) -> bool {
        self.ancestor_paths()
            .is_ok_and(|paths| paths.contains(&script.get_path().to_string()))
    }
    fn get_instance_base_type(&self) -> StringName {
        if !self.has_marker() {
            return StringName::default();
        }
        let base = self
            .ancestor_paths()
            .ok()
            .and_then(|paths| paths.first().cloned())
            .map(|path| {
                editor::metadata(
                    &FileAccess::get_file_as_string(&GString::from(path.as_str())).to_string(),
                )
                .base_type
            })
            .unwrap_or_else(|| editor::metadata(&self.source_code.to_string()).base_type);
        let base = StringName::from(base.as_str());
        if ClassDb::singleton().class_exists(&base) {
            base
        } else {
            StringName::default()
        }
    }
    unsafe fn instance_create_rawptr(&self, for_object: Gd<Object>) -> RawPtr<*mut c_void> {
        unsafe { self.make_instance(for_object, false) }
    }
    unsafe fn placeholder_instance_create_rawptr(
        &self,
        for_object: Gd<Object>,
    ) -> RawPtr<*mut c_void> {
        unsafe { self.make_instance(for_object, true) }
    }
    fn has_source_code(&self) -> bool {
        true
    }
    fn get_source_code(&self) -> GString {
        self.source_code.clone()
    }
    fn set_source_code(&mut self, code: GString) {
        if self.source_code != code {
            self.source_code = code;
            self.revision.fetch_add(1, Ordering::Release);
        }
    }
    fn reload(&mut self, _keep_state: bool) -> Error {
        if !self.has_marker() || self.is_valid() {
            Error::OK
        } else {
            Error::ERR_PARSE_ERROR
        }
    }
    fn get_doc_class_name(&self) -> StringName {
        self.doc_name().as_str().into()
    }
    fn get_documentation(&self) -> Array<AnyDictionary> {
        let source = self.source_code.to_string();
        let docs = editor::script_docs(&source);
        let mut item = VarDictionary::new();
        let name = self.doc_name();
        let base = editor::metadata(&source)
            .parent_script
            .and_then(|path| {
                FileAccess::file_exists(&GString::from(path.as_str()))
                    .then(|| {
                        editor::metadata(
                            &FileAccess::get_file_as_string(&GString::from(path.as_str()))
                                .to_string(),
                        )
                        .global_name
                    })
                    .flatten()
            })
            .unwrap_or_else(|| self.get_instance_base_type().to_string());
        item.set("name", name.as_str());
        item.set("inherits", base.as_str());
        item.set("description", docs.description.as_str());
        item.set(
            "brief_description",
            docs.description.lines().next().unwrap_or(""),
        );
        item.set("is_script_doc", true);
        item.set("script_path", self.source_path().as_str());
        let mut methods = Array::<AnyDictionary>::new();
        let mut properties = Array::<AnyDictionary>::new();
        let mut signals = Array::<AnyDictionary>::new();
        if let Some(behavior) = self.compiled_behavior() {
            for callback in ["ready", "process", "physics_process"] {
                if let Some(description) = docs.members.get(callback) {
                    let mut entry = VarDictionary::new();
                    entry.set("name", format!("_{callback}").as_str());
                    entry.set("description", description.as_str());
                    methods.push(entry.upcast_any_dictionary());
                }
            }
            for method in behavior.methods() {
                let mut entry = VarDictionary::new();
                entry.set("name", method.name);
                entry.set("return_type", "Variant");
                entry.set(
                    "description",
                    docs.members.get(method.name).map_or("", String::as_str),
                );
                let mut arguments = Array::<AnyDictionary>::new();
                for argument in method.arguments {
                    let mut value = VarDictionary::new();
                    value.set("name", *argument);
                    value.set("type", "Variant");
                    arguments.push(value.upcast_any_dictionary());
                }
                entry.set("arguments", &arguments);
                methods.push(entry.upcast_any_dictionary());
            }
            for property in behavior.exported_properties() {
                let mut entry = VarDictionary::new();
                entry.set("name", property.name);
                let type_name = match property.default.get_type() {
                    VariantType::BOOL => "bool",
                    VariantType::INT => "int",
                    VariantType::FLOAT => "float",
                    VariantType::STRING => "String",
                    _ => "Variant",
                };
                entry.set("type", type_name);
                entry.set(
                    "description",
                    docs.members.get(property.name).map_or("", String::as_str),
                );
                properties.push(entry.upcast_any_dictionary());
            }
            for signal in behavior.signals() {
                let mut entry = VarDictionary::new();
                entry.set("name", signal.name);
                entry.set(
                    "description",
                    docs.members.get(signal.name).map_or("", String::as_str),
                );
                signals.push(entry.upcast_any_dictionary());
            }
        }
        item.set("methods", &methods);
        item.set("properties", &properties);
        item.set("signals", &signals);
        let mut result = Array::new();
        result.push(item.upcast_any_dictionary());
        result
    }
    fn get_script_method_argument_count(&self, method: StringName) -> Variant {
        self.get_script_method_list()
            .iter_shared()
            .find_map(|info| {
                let d = info.try_cast_var_dictionary().ok()?;
                if d.get("name")?.to::<StringName>() != method {
                    return None;
                }
                Some((d.get("args")?.to::<Array<AnyDictionary>>().len() as i64).to_variant())
            })
            .unwrap_or_else(Variant::nil)
    }
    fn set_path_cache(&self, path: GString) {
        self.track_path(path);
    }

    fn get_class_icon_path(&self) -> GString {
        // The script resource has its own file icon. A class icon would also
        // replace the native icon of every node using this script in the Scene tree.
        GString::new()
    }
    fn has_method(&self, method: StringName) -> bool {
        if method == "_init" {
            return self.compiled_behavior().is_some();
        }
        let callback = CallbackMethod::from_name(&method);
        if callback != CallbackMethod::Other
            && (callback == CallbackMethod::Notification
                || ClassDb::singleton().is_parent_class(&self.get_instance_base_type(), "Node"))
        {
            let callbacks = self.callback_methods();
            return callback.enabled(&callbacks)
                || (callback == CallbackMethod::Ready
                    && runtime::enabled()
                    && (callbacks.process || callbacks.physics_process));
        }
        if crate::class_callbacks::active(&self.callback_methods(), &self.get_instance_base_type())
            .iter()
            .any(|kind| kind.name() == method.to_string())
        {
            return true;
        }
        self.compiled_behavior().is_some_and(|behavior| {
            behavior
                .methods()
                .iter()
                .any(|item| item.name == method.to_string())
        })
    }
    fn has_static_method(&self, method: StringName) -> bool {
        crate::native_profile::statics()
            && self.compiled_behavior().is_some_and(|behavior| {
                behavior
                    .static_methods()
                    .iter()
                    .any(|item| item.name == method.to_string())
            })
    }
    fn get_method_info(&self, method: StringName) -> AnyDictionary {
        self.get_script_method_list()
            .iter_shared()
            .find(|info| {
                info.get("name")
                    .is_some_and(|name| name == method.to_variant())
            })
            .unwrap_or_else(|| VarDictionary::new().upcast_any_dictionary())
    }
    fn is_tool(&self) -> bool {
        self.compiled_behavior()
            .is_some_and(|behavior| behavior.is_editor_tool())
    }
    fn is_valid(&self) -> bool {
        self.has_marker()
            && editor::syntax_error(&self.source_code.to_string()).is_none()
            && editor::contract_errors(&self.source_code.to_string()).is_empty()
            && self.ancestor_paths().is_ok()
            && !self.get_instance_base_type().is_empty()
            && crate::class_callbacks::errors(
                &self.callback_methods(),
                &self.get_instance_base_type(),
            )
            .is_empty()
            && self.compiled_behavior().is_none_or(|behavior| {
                crate::native_virtuals::errors(behavior.as_ref(), &self.get_instance_base_type())
                    .is_empty()
            })
            && (ClassDb::singleton().is_parent_class(&self.get_instance_base_type(), "Node") || {
                let c = self.callback_methods();
                !c.requires_node()
            })
    }
    fn get_language(&self) -> Option<Gd<ScriptLanguage>> {
        language().map(|value| value.upcast())
    }
    fn has_script_signal(&self, signal: StringName) -> bool {
        self.compiled_behavior().is_some_and(|behavior| {
            behavior
                .signals()
                .iter()
                .any(|item| item.name == signal.to_string())
        })
    }
    fn get_script_signal_list(&self) -> Array<AnyDictionary> {
        let mut result = Array::new();
        if let Some(behavior) = self.compiled_behavior() {
            for signal in behavior.signals() {
                let mut info = callable_dictionary(
                    signal.name,
                    signal.arguments,
                    &behavior.signal_argument_types(signal.name),
                )
                .try_cast_var_dictionary()
                .expect("untyped signal metadata");
                if let Some(args) = behavior.signal_argument_info(signal.name) {
                    info.set(
                        "args",
                        &args
                            .iter()
                            .map(property_info_dictionary)
                            .collect::<Array<AnyDictionary>>(),
                    );
                }
                result.push(info.upcast_any_dictionary());
            }
        }
        result
    }
    fn has_property_default_value(&self, property: StringName) -> bool {
        self.compiled_behavior()
            .is_some_and(|behavior| behavior.property_revert(&property.to_string()).is_some())
    }
    fn get_property_default_value(&self, property: StringName) -> Variant {
        self.compiled_behavior()
            .and_then(|behavior| behavior.property_revert(&property.to_string()))
            .unwrap_or_else(Variant::nil)
    }
    fn update_exports(&mut self) {
        self.base_mut().emit_changed();
    }
    fn get_script_method_list(&self) -> Array<AnyDictionary> {
        let mut result = Array::new();
        let specific = crate::class_callbacks::active(
            &self.callback_methods(),
            &self.get_instance_base_type(),
        );
        if let Some(behavior) = self.compiled_behavior() {
            result.push(describe_method(behavior.as_ref(), &behavior.constructor()));
            if crate::native_profile::statics() {
                for method in behavior.static_methods() {
                    let mut info = describe_method(behavior.as_ref(), &method)
                        .try_cast_var_dictionary()
                        .expect("static method dictionary");
                    info.set("flags", MethodFlags::STATIC.ord() as i64);
                    result.push(info.upcast_any_dictionary());
                }
            }
            for method in behavior.methods() {
                if specific.iter().any(|kind| kind.name() == method.name) {
                    continue;
                }
                result.push(describe_method(behavior.as_ref(), &method));
            }
        }
        for kind in specific {
            let info = kind.info();
            let mut value = VarDictionary::new();
            value.set("name", kind.name());
            value.set("return", property_info_dictionary(&info.return_type));
            let mut arguments = Array::<AnyDictionary>::new();
            for arg in &info.arguments {
                arguments.push(property_info_dictionary(arg));
            }
            value.set("args", &arguments);
            value.set("flags", MethodFlags::NORMAL.ord() as i64);
            value.set("default_args", &godot::builtin::VarArray::new());
            result.push(value.upcast_any_dictionary());
        }
        result
    }
    fn get_script_property_list(&self) -> Array<AnyDictionary> {
        let mut result = Array::new();
        if let Some(behavior) = self.compiled_behavior() {
            for info in crate::properties::list(behavior.as_ref()) {
                result.push(property_info_dictionary(&info));
            }
        }
        result
    }
    fn get_member_line(&self, member: StringName) -> i32 {
        editor::symbols(&self.source_code.to_string())
            .into_iter()
            .find(|symbol| symbol.name == member.to_string())
            .map_or(-1, |symbol| symbol.line - 1)
    }
    fn get_constants(&self) -> AnyDictionary {
        self.compiled_behavior()
            .map(|b| b.constants())
            .unwrap_or_default()
            .upcast_any_dictionary()
    }
    fn get_members(&self) -> Array<StringName> {
        let mut result = Array::new();
        if let Some(behavior) = self.compiled_behavior() {
            for property in crate::properties::list(behavior.as_ref()) {
                if property.usage.ord() & PropertyUsageFlags::STORAGE.ord() != 0 {
                    result.push(&property.property_name);
                }
            }
        }
        result
    }
    fn is_placeholder_fallback_enabled(&self) -> bool {
        false
    }
    fn get_rpc_config(&self) -> Variant {
        self.compiled_behavior()
            .map(|b| b.rpc_config().to_variant())
            .unwrap_or_else(Variant::nil)
    }
}

struct MetadataNotification<'a>(&'a crate::dispatch_state::State);
impl<'a> MetadataNotification<'a> {
    fn new(state: &'a crate::dispatch_state::State) -> Self {
        state.metadata_notifying.set(true);
        Self(state)
    }
}
impl Drop for MetadataNotification<'_> {
    fn drop(&mut self) {
        self.0.metadata_notifying.set(false);
    }
}

fn script_thread() -> bool {
    if godot::init::is_main_thread() {
        return true;
    }
    godot_error!(
        "Rust script instance access requires the main thread; use WorkerThreadPool for owned data and apply results on the main thread"
    );
    false
}

pub(crate) const REFRESH_PROPERTIES: &str = "__rust_refresh_properties";

struct RustScriptInstance {
    owner_id: InstanceId,
    category: PropertyInfo,
    script: Gd<Script>,
    script_revision: Arc<AtomicU64>,
    applied_revision: Rc<Cell<u64>>,
    batching: Rc<Cell<bool>>,
    language: Gd<ScriptLanguage>,
    behavior: runtime::Behavior,
    parallel: Option<crate::parallel::Binding>,
    initialized: bool,
    cached_properties: RefCell<Vec<PropertyInfo>>,
    cached_reverts: RefCell<HashMap<StringName, Variant>>,
    editor_values: RefCell<HashMap<StringName, Variant>>,
    cached_methods: Vec<MethodInfo>,
    specific: Vec<crate::class_callbacks::Kind>,
    specific_names: HashMap<StringName, crate::class_callbacks::Kind>,
    method_names: HashSet<StringName>,
    revision: u64,
    placeholder: bool,
    in_editor: bool,
    can_execute: bool,
    callback_names: CallbackNames,
    callbacks: editor::CallbackMethods,
    lines: HashMap<String, i32>,
}

impl Drop for RustScriptInstance {
    fn drop(&mut self) {
        self.behavior.detach();
    }
}

/// Placeholders provide editing metadata, never behavior. Non-tool scripts must
/// also remain inert in editor-created real instances and direct method calls.
fn execution_allowed(placeholder: bool, in_editor: bool, is_tool: bool) -> bool {
    !placeholder && (!in_editor || is_tool)
}

struct CallbackNames {
    enter_tree: StringName,
    exit_tree: StringName,
    input: StringName,
    unhandled_input: StringName,
    unhandled_key_input: StringName,
    gui_input: StringName,
    notification: StringName,

    process: StringName,
    physics_process: StringName,
    ready: StringName,
}

impl CallbackNames {
    fn new(node: bool) -> Self {
        let node_name = |name: &str| {
            if node {
                StringName::from(name)
            } else {
                StringName::default()
            }
        };
        Self {
            process: node_name("_process"),
            enter_tree: node_name("_enter_tree"),
            exit_tree: node_name("_exit_tree"),
            input: node_name("_input"),
            unhandled_input: node_name("_unhandled_input"),
            unhandled_key_input: node_name("_unhandled_key_input"),
            gui_input: node_name("_gui_input"),
            notification: "_notification".into(),

            physics_process: node_name("_physics_process"),
            ready: node_name("_ready"),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CallbackMethod {
    EnterTree,
    ExitTree,
    Input,
    UnhandledInput,
    UnhandledKeyInput,
    GuiInput,
    Notification,

    Process,
    PhysicsProcess,
    Ready,
    Other,
}

impl CallbackMethod {
    fn from_name(method: &StringName) -> Self {
        if *method == "_process" {
            Self::Process
        } else if *method == "_physics_process" {
            Self::PhysicsProcess
        } else if *method == "_ready" {
            Self::Ready
        } else if *method == "_enter_tree" {
            Self::EnterTree
        } else if *method == "_exit_tree" {
            Self::ExitTree
        } else if *method == "_input" {
            Self::Input
        } else if *method == "_unhandled_input" {
            Self::UnhandledInput
        } else if *method == "_unhandled_key_input" {
            Self::UnhandledKeyInput
        } else if *method == "_gui_input" {
            Self::GuiInput
        } else if *method == "_notification" {
            Self::Notification
        } else {
            Self::Other
        }
    }

    fn from_cached(method: &StringName, names: &CallbackNames) -> Self {
        if method == &names.process {
            Self::Process
        } else if method == &names.physics_process {
            Self::PhysicsProcess
        } else if method == &names.ready {
            Self::Ready
        } else if method == &names.enter_tree {
            Self::EnterTree
        } else if method == &names.exit_tree {
            Self::ExitTree
        } else if method == &names.input {
            Self::Input
        } else if method == &names.unhandled_input {
            Self::UnhandledInput
        } else if method == &names.unhandled_key_input {
            Self::UnhandledKeyInput
        } else if method == &names.gui_input {
            Self::GuiInput
        } else if method == &names.notification {
            Self::Notification
        } else {
            Self::Other
        }
    }

    fn source_name(self) -> Option<&'static str> {
        match self {
            Self::Process => Some("process"),
            Self::PhysicsProcess => Some("physics_process"),
            Self::Ready => Some("ready"),
            Self::EnterTree => Some("enter_tree"),
            Self::ExitTree => Some("exit_tree"),
            Self::Input => Some("input"),
            Self::UnhandledInput => Some("unhandled_input"),
            Self::UnhandledKeyInput => Some("unhandled_key_input"),
            Self::GuiInput => Some("gui_input"),
            Self::Notification => Some("notification"),

            Self::Other => None,
        }
    }

    fn enabled(self, callbacks: &editor::CallbackMethods) -> bool {
        match self {
            Self::Ready => callbacks.ready,
            Self::EnterTree => callbacks.enter_tree,
            Self::ExitTree => callbacks.exit_tree,
            Self::Input => callbacks.input,
            Self::UnhandledInput => callbacks.unhandled_input,
            Self::UnhandledKeyInput => callbacks.unhandled_key_input,
            Self::GuiInput => callbacks.gui_input,
            Self::Notification => callbacks.notification,

            Self::Process => callbacks.process,
            Self::PhysicsProcess => callbacks.physics_process,
            Self::Other => false,
        }
    }
}

impl RustScriptInstance {
    /// Publish list and revert caches together; a failing provider keeps the previous metadata.
    fn read_metadata(&self) -> Option<Vec<PropertyInfo>> {
        let result = catch_unwind(AssertUnwindSafe(|| {
            let binding = self.behavior.borrow();
            let behavior = binding.as_ref()?;
            let properties = crate::properties::list(behavior.as_ref());
            let defaults = crate::properties::defaults(behavior.as_ref(), &properties);
            Some((properties, defaults))
        }));
        match result {
            Ok(Some((properties, defaults))) => {
                *self.cached_properties.borrow_mut() = properties.clone();
                if !self.can_execute {
                    let mut values = self.editor_values.borrow_mut();
                    for (name, value) in &defaults {
                        values.entry(name.clone()).or_insert_with(|| value.clone());
                    }
                }
                *self.cached_reverts.borrow_mut() = defaults;
                Some(properties)
            }
            Ok(None) => None,
            Err(error) => {
                godot_error!(
                    "Rust property metadata provider panicked; previous metadata retained: {}",
                    debug::panic_text(error.as_ref())
                );
                None
            }
        }
    }
    fn invoke(
        this: &mut SiMut<Self>,
        method: StringName,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        if method == REFRESH_PROPERTIES {
            this.behavior.unschedule_metadata();
            this.behavior.mark_metadata();
            return Ok(Variant::nil());
        }
        if method == "_init"
            && !this
                .behavior
                .borrow()
                .as_ref()
                .is_some_and(|behavior| behavior.native_virtuals().contains(&"_init"))
        {
            if this.initialized || crate::script_api::explicit_construction(this.owner_id) {
                return Ok(Variant::nil());
            }
            return Self::invoke(this, crate::script_api::INITIALIZE.into(), args)
                .map(|_| Variant::nil());
        }
        if method == crate::script_api::INITIALIZE {
            if !this.can_execute || this.initialized {
                return Ok(false.to_variant());
            }
            this.initialized = true;
            let _frame = if debug::is_active_for_frame() {
                Some(Self::enter_debug_frame(
                    this,
                    &StringName::from("_init"),
                    CallbackMethod::Other,
                    args,
                ))
            } else {
                None
            };
            let shared = Rc::clone(&this.behavior);
            let Some(mut lease) = runtime::BehaviorLease::take(&shared) else {
                return Ok(false.to_variant());
            };
            let result = catch_unwind(AssertUnwindSafe(|| {
                let values = args
                    .iter()
                    .map(|value| (*value).clone())
                    .collect::<Vec<_>>();
                let signature = lease.get_mut().constructor();
                let values = crate::script_api::arguments(lease.get_mut(), &signature, &values)?;
                let refs = values.iter().collect::<Vec<_>>();
                lease.get_mut().initialize(&mut this.base_mut(), &refs)?;
                if shared.has_events() {
                    shared.drain(lease.get_mut(), &mut this.base_mut());
                }
                Ok::<(), GString>(())
            }));
            return Ok(match result {
                Ok(Ok(())) => true,
                Ok(Err(error)) => {
                    godot_error!("Rust initializer: {}", error);
                    false
                }
                Err(error) => {
                    godot_error!(
                        "Rust initializer panicked: {}",
                        debug::panic_text(error.as_ref())
                    );
                    false
                }
            }
            .to_variant());
        }
        Self::refresh(this);
        let callback = CallbackMethod::from_cached(&method, &this.callback_names);
        // Native Object/Node methods must fall through even when the Rust
        // behavior is leased by an outer callback (e.g. rpc_id/notification).
        if callback == CallbackMethod::Other {
            if let Some(kind) = this.specific_names.get(&method).copied() {
                return Self::dispatch_specific(this, kind, args);
            }
        }
        if callback == CallbackMethod::Other && !this.method_names.contains(&method) {
            return Err(CallErrorType::InvalidMethod);
        }
        if !this.can_execute {
            // Only consume this script's methods. Native methods such as
            // Object.get_script must still fall through to the engine.
            let declared = callback != CallbackMethod::Other
                || this.behavior.borrow().as_ref().is_some_and(|behavior| {
                    behavior.methods().iter().any(|item| {
                        item.name == method.to_string() && item.arguments.len() == args.len()
                    })
                });
            return if declared {
                Ok(Variant::nil())
            } else {
                Err(CallErrorType::InvalidMethod)
            };
        }
        if callback != CallbackMethod::Other && !callback.enabled(&this.callbacks) {
            return Err(CallErrorType::InvalidMethod);
        }
        if matches!(
            callback,
            CallbackMethod::Process | CallbackMethod::PhysicsProcess
        ) && this.batching.get()
        {
            return Ok(Variant::nil());
        }
        if !profiling::is_active() && !debug::is_active_for_frame() {
            Self::dispatch(this, &method, callback, args)
        } else {
            Self::call_instrumented(this, &method, callback, args)
        }
    }
    fn finish_metadata(this: &mut SiMut<Self>) {
        let shared = Rc::clone(&this.behavior);
        if !shared.metadata_dirty() || shared.borrow().is_none() {
            return;
        }
        if shared.metadata_notifying.get() {
            crate::ownership::defer_metadata(&this.base_mut(), &shared);
            return;
        }
        let result = catch_unwind(AssertUnwindSafe(|| {
            if this.read_metadata().is_none() {
                return;
            }
            shared.clear_metadata();
            let _guard = MetadataNotification::new(&shared);
            this.base_mut().notify_property_list_changed();
        }));
        if let Err(error) = result {
            godot_error!(
                "Rust property metadata refresh failed: {}",
                debug::panic_text(error.as_ref())
            );
        }
    }

    /// Swap a resource's behavior only after the replacement accepts the old state.
    fn refresh(this: &mut SiMut<Self>) {
        // A nested engine event must not replace state extracted by the outer call.
        if this.behavior.borrow().is_none() {
            return;
        }
        if this.revision == this.script_revision.load(Ordering::Acquire) {
            return;
        }
        if this.applied_revision.get() == this.script_revision.load(Ordering::Acquire) {
            let Ok(script) = this.script.clone().try_cast::<RustScript>() else {
                return;
            };
            let script = script.bind();
            if script.is_valid() {
                Self::refresh_metadata(this, &script, script.source_revision());
            }
            return;
        }
        Self::refresh_changed(this);
    }

    fn refresh_metadata(this: &mut SiMut<Self>, script: &RustScript, revision: u64) {
        let methods = this
            .behavior
            .borrow()
            .as_ref()
            .map(|behavior| {
                behavior
                    .methods()
                    .into_iter()
                    .map(|method| StringName::from(method.name))
                    .collect()
            })
            .unwrap_or_default();
        this.method_names = methods;
        this.category.property_name = script.doc_name().as_str().into();
        this.category.hint_info.hint_string = script.source_path().as_str().into();
        this.revision = revision;
        let is_tool = this
            .behavior
            .borrow()
            .as_ref()
            .is_some_and(|behavior| behavior.is_editor_tool());
        this.can_execute = execution_allowed(this.placeholder, this.in_editor, is_tool);
        if !this.can_execute {
            this.parallel = None;
        } else if !this
            .parallel
            .as_ref()
            .is_some_and(|binding| binding.matches(&this.behavior))
        {
            let shared = Rc::clone(&this.behavior);
            let endpoint = shared
                .borrow()
                .as_ref()
                .and_then(|behavior| behavior.parallel_callbacks());
            this.parallel =
                endpoint.map(|endpoint| crate::parallel::Binding::create(endpoint, &shared));
        }
        this.callbacks = if this.can_execute {
            script.callback_methods()
        } else {
            Default::default()
        };
        if runtime::enabled() && (this.callbacks.process || this.callbacks.physics_process) {
            this.callbacks.ready = true;
        }
        if this.parallel.is_some() {
            this.callbacks.process = true;
            this.callbacks.physics_process = true;
            this.callbacks.ready = true;
            this.batching.set(false);
        }
        this.specific =
            crate::class_callbacks::active(&this.callbacks, &script.get_instance_base_type());
        this.specific_names = this
            .specific
            .iter()
            .map(|kind| (StringName::from(kind.name()), *kind))
            .collect();
        this.lines = script.callback_lines();
        this.get_property_list();
        this.cached_methods = this.get_method_list();
        let owner = this.base_mut().clone();
        runtime::update(
            &owner,
            this.callbacks.process,
            this.callbacks.physics_process,
            this.lines.get("process").copied().unwrap_or(0),
            this.lines.get("physics_process").copied().unwrap_or(0),
        );
    }

    #[cold]
    #[inline(never)]
    fn refresh_changed(this: &mut SiMut<Self>) {
        let Ok(script) = this.script.clone().try_cast::<RustScript>() else {
            return;
        };
        let script = script.bind();
        let revision = script.revision.load(Ordering::Acquire);
        if this.revision == revision || !script.is_valid() {
            return;
        }
        let Some(mut candidate) = script.compiled_behavior() else {
            return;
        };
        let snapshot = if this.can_execute {
            this.behavior
                .borrow()
                .as_ref()
                .map(|old| old.save_state())
                .unwrap_or_default()
        } else {
            this.editor_values
                .borrow()
                .iter()
                .map(|(k, v)| (k.to_string(), v.clone()))
                .collect()
        };
        let execute =
            execution_allowed(this.placeholder, this.in_editor, candidate.is_editor_tool());
        if !execute || candidate.restore_state(&snapshot) {
            if !this.behavior.replace(candidate, execute) {
                return;
            }
            this.applied_revision.set(revision);
            Self::refresh_metadata(this, &script, revision);
        }
    }

    #[cold]
    #[inline(never)]
    fn enter_debug_frame(
        this: &SiMut<Self>,
        method: &StringName,
        callback: CallbackMethod,
        args: &[&Variant],
    ) -> debug::FrameGuard {
        let name = method.to_string();
        let path = this.script.get_path().to_string();
        let rust_name = callback.source_name().unwrap_or(if name == "_init" {
            "initialize"
        } else if this.lines.contains_key(&name) {
            &name
        } else {
            "call_method"
        });
        let line = this.lines.get(rust_name).copied().unwrap_or(0);
        let mut locals = Vec::new();
        let binding = this.behavior.borrow();
        if let Some(behavior) = binding.as_ref() {
            let names = behavior
                .methods()
                .into_iter()
                .find(|item| item.name == name)
                .map(|item| item.arguments);
            for (index, value) in args.iter().enumerate() {
                let label = names.and_then(|names| names.get(index).copied()).unwrap_or(
                    if index == 0 && (name == "_process" || name == "_physics_process") {
                        "delta"
                    } else {
                        "argument"
                    },
                );
                locals.push((label.to_string(), (*value).clone()));
            }
        }
        let members = binding
            .as_ref()
            .map(|behavior| {
                behavior
                    .exported_properties()
                    .into_iter()
                    .map(|property| {
                        (
                            property.name.to_string(),
                            behavior
                                .get_property(property.name)
                                .unwrap_or(property.default),
                        )
                    })
                    .collect()
            })
            .unwrap_or_default();
        let frame = debug::FrameGuard::enter(debug::Frame {
            path: path.clone(),
            method: name,
            line,
            locals,
            members,
            owner: this.behavior.stamp(),
        });
        if debug::has_breakpoint(&path, line) {
            debug::break_now();
        }
        frame
    }

    fn dispatch_specific(
        this: &mut SiMut<Self>,
        kind: crate::class_callbacks::Kind,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        let shared = Rc::clone(&this.behavior);
        let result = catch_unwind(AssertUnwindSafe(|| {
            let Some(mut lease) = runtime::BehaviorLease::take(&shared) else {
                godot_error!(
                    "Rust reentrant class callback {} rejected; transient engine contexts cannot be deferred",
                    kind.name()
                );
                return Err(CallErrorType::InvalidMethod);
            };
            let _profile =
                profiling::Guard::new(|| format!("{}::{}", this.script.get_path(), kind.name()));
            let _frame = if debug::is_active_for_frame() {
                let line = this.lines.get(kind.rust_name()).copied().unwrap_or(0);
                let guard = debug::FrameGuard::enter(debug::Frame {
                    path: this.script.get_path().to_string(),
                    method: kind.name().into(),
                    line,
                    locals: kind
                        .info()
                        .arguments
                        .iter()
                        .zip(args)
                        .map(|(info, value)| (info.property_name.to_string(), (*value).clone()))
                        .collect(),
                    members: debug::members(lease.get_mut()),
                    owner: shared.stamp(),
                });
                if debug::has_breakpoint(&this.script.get_path().to_string(), line) {
                    debug::break_now();
                }
                Some(guard)
            } else {
                None
            };
            let result = kind
                .invoke(lease.get_mut(), &mut this.base_mut(), args)
                .map_err(|error| {
                    godot_error!("Rust class callback {}: {}", kind.name(), error);
                    CallErrorType::InvalidMethod
                });
            if shared.has_events() {
                shared.drain(lease.get_mut(), &mut this.base_mut());
            }
            result
        }));
        result.unwrap_or_else(|error| {
            shared.clear_events();
            godot_error!(
                "Rust class callback {} panicked: {}",
                kind.name(),
                debug::panic_text(error.as_ref())
            );
            Err(CallErrorType::InvalidMethod)
        })
    }

    #[cold]
    #[inline(never)]
    fn call_other(
        this: &mut SiMut<Self>,
        behavior: &mut dyn bridge::RustNodeScript,
        method: &StringName,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        let name = method.to_string();
        let Some(declared) = behavior
            .methods()
            .into_iter()
            .find(|item| item.name == name)
        else {
            return Err(CallErrorType::InvalidMethod);
        };
        let defaults = if declared.arguments.is_empty() {
            Vec::new()
        } else {
            behavior.method_default_arguments(&name)
        };
        if defaults.len() > declared.arguments.len() {
            return Err(CallErrorType::InvalidMethod);
        }
        if args.len() > declared.arguments.len() {
            return Err(CallErrorType::TooManyArguments);
        }
        if args.len() + defaults.len() < declared.arguments.len() {
            return Err(CallErrorType::TooFewArguments);
        }
        let missing = declared.arguments.len() - args.len();
        if missing == 0 {
            return behavior
                .call_method(&mut this.base_mut(), &name, args)
                .ok_or(CallErrorType::InvalidArgument);
        }
        let mut full = args
            .iter()
            .map(|value| (*value).clone())
            .collect::<Vec<_>>();
        full.extend(defaults[defaults.len() - missing..].iter().cloned());
        let refs = full.iter().collect::<Vec<_>>();
        behavior
            .call_method(&mut this.base_mut(), &name, &refs)
            .ok_or(CallErrorType::InvalidArgument)
    }

    #[inline(always)]
    fn dispatch(
        this: &mut SiMut<Self>,
        method: &StringName,
        callback: CallbackMethod,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        let shared = Rc::clone(&this.behavior);
        let Some(mut behavior) = runtime::BehaviorLease::take(&shared) else {
            use crate::dispatch_state::Event;
            let event = match callback {
                CallbackMethod::EnterTree => Some(Event::Enter),
                CallbackMethod::ExitTree => Some(Event::Exit),
                CallbackMethod::Input if args.len() == 1 => Some(Event::Input(args[0].to())),
                CallbackMethod::UnhandledInput if args.len() == 1 => {
                    Some(Event::Unhandled(args[0].to()))
                }
                CallbackMethod::UnhandledKeyInput if args.len() == 1 => {
                    Some(Event::Key(args[0].to()))
                }
                CallbackMethod::GuiInput if args.len() == 1 => Some(Event::Gui(args[0].to())),
                CallbackMethod::Notification if args.len() == 1 => {
                    Some(Event::Notification(args[0].to(), false))
                }
                _ => None,
            };
            if let Some(event) = event {
                shared.queue(event);
                return Ok(Variant::nil());
            }
            godot_error!(
                "Rust synchronous reentrant call {} rejected; use call_deferred",
                method
            );
            return Err(CallErrorType::InvalidMethod);
        };
        let result = catch_unwind(AssertUnwindSafe(|| {
            let result = match callback {
                CallbackMethod::Ready => {
                    behavior.get_mut().ready(&mut this.base_mut());
                    if this.parallel.is_some() {
                        crate::parallel::ensure_runtime(&this.base_mut());
                    } else if !this.placeholder
                        && (this.callbacks.process || this.callbacks.physics_process)
                    {
                        let owner = this.base_mut().clone();
                        if let Ok(script) = this.script.clone().try_cast::<RustScript>() {
                            runtime::register(
                                &owner,
                                &this.behavior,
                                &script,
                                &this.script_revision,
                                &this.applied_revision,
                                &this.batching,
                                &this.script.get_path().to_string(),
                                this.callbacks.process,
                                this.callbacks.physics_process,
                                this.lines.get("process").copied().unwrap_or(0),
                                this.lines.get("physics_process").copied().unwrap_or(0),
                            );
                        }
                    }
                    Ok(Variant::nil())
                }
                CallbackMethod::Process if args.len() == 1 => {
                    let delta = args[0].to::<f64>();
                    behavior.get_mut().process(&mut this.base_mut(), delta);
                    Ok(Variant::nil())
                }
                CallbackMethod::PhysicsProcess if args.len() == 1 => {
                    let delta = args[0].to::<f64>();
                    behavior
                        .get_mut()
                        .physics_process(&mut this.base_mut(), delta);
                    Ok(Variant::nil())
                }
                CallbackMethod::EnterTree if args.len() == 0 => {
                    behavior.get_mut().enter_tree(&mut this.base_mut());
                    Ok(Variant::nil())
                }
                CallbackMethod::ExitTree if args.len() == 0 => {
                    behavior.get_mut().exit_tree(&mut this.base_mut());
                    Ok(Variant::nil())
                }
                CallbackMethod::Input if args.len() == 1 => {
                    behavior.get_mut().input(
                        &mut this.base_mut(),
                        args[0].to::<Gd<godot::classes::InputEvent>>(),
                    );
                    Ok(Variant::nil())
                }
                CallbackMethod::UnhandledInput if args.len() == 1 => {
                    behavior.get_mut().unhandled_input(
                        &mut this.base_mut(),
                        args[0].to::<Gd<godot::classes::InputEvent>>(),
                    );
                    Ok(Variant::nil())
                }
                CallbackMethod::UnhandledKeyInput if args.len() == 1 => {
                    behavior.get_mut().unhandled_key_input(
                        &mut this.base_mut(),
                        args[0].to::<Gd<godot::classes::InputEvent>>(),
                    );
                    Ok(Variant::nil())
                }
                CallbackMethod::GuiInput if args.len() == 1 => {
                    behavior.get_mut().gui_input(
                        &mut this.base_mut(),
                        args[0].to::<Gd<godot::classes::InputEvent>>(),
                    );
                    Ok(Variant::nil())
                }
                CallbackMethod::Notification if args.len() == 1 => {
                    behavior.get_mut().notification(
                        &mut this.base_mut(),
                        args[0].to::<i32>(),
                        false,
                    );
                    Ok(Variant::nil())
                }
                _ => Self::call_other(this, behavior.get_mut(), method, args),
            };
            if shared.has_events() {
                shared.drain(behavior.get_mut(), &mut this.base_mut());
            }
            result
        }));
        match result {
            Ok(value) => value,
            Err(payload) => {
                shared.clear_events();
                godot_error!(
                    "Rust script callback {} panicked: {}",
                    method,
                    debug::panic_text(payload.as_ref())
                );
                Err(CallErrorType::InvalidMethod)
            }
        }
    }

    #[cold]
    #[inline(never)]
    fn call_instrumented(
        this: &mut SiMut<Self>,
        method: &StringName,
        callback: CallbackMethod,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        let _profile = profiling::Guard::new(|| format!("{}::{method}", this.script.get_path()));
        let _frame = if debug::is_active_for_frame() {
            Some(Self::enter_debug_frame(this, method, callback, args))
        } else {
            None
        };
        Self::dispatch(this, method, callback, args)
    }
}

impl ScriptInstance for RustScriptInstance {
    type Base = Object;
    fn get_owner(&self) -> Option<Gd<Object>> {
        if !script_thread() {
            return None;
        }
        Gd::try_from_instance_id(self.owner_id).ok()
    }
    fn get_class_category(&self) -> Option<&PropertyInfo> {
        if !script_thread() {
            return None;
        }
        (self.category.hint_info.hint_string == self.script.get_path()).then_some(&self.category)
    }

    fn on_notification(mut this: SiMut<Self>, what: i32, reversed: bool) {
        if !godot::init::is_main_thread() {
            if let Some(binding) = &this.parallel {
                binding.notify(what, reversed);
                return;
            }
        }
        if !script_thread() {
            return;
        }
        if !this.can_execute || !this.callbacks.notification {
            return;
        }
        Self::refresh(&mut this);
        if !this.callbacks.notification {
            return;
        }
        let _frame = if debug::is_active_for_frame() {
            let value = what.to_variant();
            Some(Self::enter_debug_frame(
                &this,
                &StringName::from("_notification"),
                CallbackMethod::Notification,
                &[&value],
            ))
        } else {
            None
        };
        let shared = Rc::clone(&this.behavior);
        let Some(mut lease) = runtime::BehaviorLease::take(&shared) else {
            shared.queue(crate::dispatch_state::Event::Notification(what, reversed));
            return;
        };
        if let Err(payload) = catch_unwind(AssertUnwindSafe(|| {
            lease
                .get_mut()
                .notification(&mut this.base_mut(), what, reversed);
            if shared.has_events() {
                shared.drain(lease.get_mut(), &mut this.base_mut());
            }
        })) {
            shared.clear_events();
            godot_error!(
                "Rust notification {} panicked: {}",
                what,
                debug::panic_text(payload.as_ref())
            );
        }
        drop(lease);
        Self::finish_metadata(&mut this);
    }
    fn class_name(&self) -> GString {
        "RustScript".into()
    }
    fn set_property(mut this: SiMut<Self>, name: StringName, value: &Variant) -> bool {
        if !script_thread() {
            return false;
        }
        Self::refresh(&mut this);
        if !this.can_execute {
            let Some(info) = this
                .cached_properties
                .borrow()
                .iter()
                .find(|p| crate::properties::is_value(p) && p.property_name == name)
                .cloned()
            else {
                return false;
            };
            let typed = this
                .behavior
                .borrow()
                .as_ref()
                .and_then(|b| b.validate_property_value(&name.to_string(), value));
            let compatible = typed.unwrap_or_else(|| {
                info.variant_type == VariantType::NIL
                    || (value.is_nil() && info.variant_type == VariantType::OBJECT)
                    || (value.get_type() == info.variant_type
                        && (info.variant_type != VariantType::OBJECT
                            || info.class_name.is_empty()
                            || value
                                .try_to::<Gd<Object>>()
                                .is_ok_and(|object| object.is_class(&info.class_name))))
            });
            if !compatible {
                return false;
            }
            this.editor_values.borrow_mut().insert(name, value.clone());
            return true;
        }
        let shared = Rc::clone(&this.behavior);
        if shared.borrow().is_none() {
            let Some(info) = this
                .cached_properties
                .borrow()
                .iter()
                .find(|info| crate::properties::is_value(info) && info.property_name == name)
                .cloned()
            else {
                return false;
            };
            if info.variant_type != VariantType::NIL && info.variant_type != value.get_type() {
                godot_error!(
                    "Rust reentrant property write {} has an incompatible type",
                    name
                );
                return false;
            }
            return shared.queue(crate::dispatch_state::Event::Property(name, value.clone()));
        }
        let Some(mut lease) = runtime::BehaviorLease::take(&shared) else {
            return false;
        };
        let result = catch_unwind(AssertUnwindSafe(|| {
            let before = lease.get_mut().property_list_revision();
            let accepted = lease.get_mut().set_property(&name.to_string(), value);
            if before != lease.get_mut().property_list_revision() {
                shared.mark_metadata();
            }
            accepted
        }))
        .unwrap_or_else(|error| {
            shared.mark_metadata();
            godot_error!(
                "Rust setter {} panicked: {}",
                name,
                debug::panic_text(error.as_ref())
            );
            false
        });
        drop(lease);
        Self::finish_metadata(&mut this);
        result
    }

    fn get_property(&self, name: StringName) -> Option<Variant> {
        if !script_thread() {
            return None;
        }
        if !self.can_execute {
            if !self
                .cached_properties
                .borrow()
                .iter()
                .any(|p| crate::properties::is_value(p) && p.property_name == name)
            {
                return None;
            }
            return self
                .editor_values
                .borrow()
                .get(&name)
                .cloned()
                .or_else(|| self.cached_reverts.borrow().get(&name).cloned());
        }
        let binding = self.behavior.borrow();
        if let Some(behavior) = binding.as_ref() {
            return behavior.get_property(&name.to_string());
        }
        if !self
            .cached_properties
            .borrow()
            .iter()
            .any(|info| crate::properties::is_value(info) && info.property_name == name)
        {
            return None;
        }
        if let Some(value) = self.behavior.property_snapshot(&name) {
            return Some(value);
        }
        godot_error!(
            "Rust reentrant property read {} rejected; opt into reentrant_property_snapshot or pass signal payloads/defer the read",
            name
        );
        None
    }
    fn get_property_list(&self) -> Vec<PropertyInfo> {
        if !script_thread() {
            return Vec::new();
        }
        if self.behavior.borrow().is_none() {
            self.behavior.mark_metadata();
            return self.cached_properties.borrow().clone();
        }
        self.read_metadata()
            .unwrap_or_else(|| self.cached_properties.borrow().clone())
    }

    fn get_method_list(&self) -> Vec<MethodInfo> {
        if !script_thread() {
            return Vec::new();
        }
        if self.behavior.borrow().is_none() {
            return self.cached_methods.clone();
        }
        let mut methods = Vec::new();
        if self.callbacks.ready {
            methods.push(method_info("_ready", 1, Vec::new()));
        }
        if self.callbacks.process {
            methods.push(method_info(
                "_process",
                2,
                vec![PropertyInfo::new_var::<f64>("delta")],
            ));
        }
        if self.callbacks.physics_process {
            methods.push(method_info(
                "_physics_process",
                3,
                vec![PropertyInfo::new_var::<f64>("delta")],
            ));
        }
        if self.callbacks.enter_tree {
            methods.push(method_info("_enter_tree", 100, Vec::new()));
        }
        if self.callbacks.exit_tree {
            methods.push(method_info("_exit_tree", 101, Vec::new()));
        }
        if self.callbacks.input {
            methods.push(method_info(
                "_input",
                102,
                vec![PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>(
                    "event",
                )],
            ));
        }
        if self.callbacks.unhandled_input {
            methods.push(method_info(
                "_unhandled_input",
                103,
                vec![PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>(
                    "event",
                )],
            ));
        }
        if self.callbacks.unhandled_key_input {
            methods.push(method_info(
                "_unhandled_key_input",
                104,
                vec![PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>(
                    "event",
                )],
            ));
        }
        if self.callbacks.gui_input {
            methods.push(method_info(
                "_gui_input",
                105,
                vec![PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>(
                    "event",
                )],
            ));
        }
        if self.callbacks.notification {
            methods.push(method_info(
                "_notification",
                106,
                vec![PropertyInfo::new_var::<i32>("what")],
            ));
        }
        for kind in &self.specific {
            methods.push(kind.info());
        }
        let binding = self.behavior.borrow();
        if let Some(behavior) = binding.as_ref() {
            let constructor = behavior.constructor();
            let args = if constructor.arguments.is_empty() {
                Vec::new()
            } else {
                behavior.method_argument_info("_init").unwrap_or_else(|| {
                    constructor
                        .arguments
                        .iter()
                        .enumerate()
                        .map(|(i, n)| {
                            let mut p = PropertyInfo::new_var::<Variant>(n);
                            p.variant_type = behavior
                                .method_argument_types("_init")
                                .get(i)
                                .copied()
                                .unwrap_or(VariantType::NIL);
                            p
                        })
                        .collect()
                })
            };
            let mut constructor_info = method_info("_init", 0, args);
            let mut result = PropertyInfo::new_var::<Variant>("");
            result.usage = PropertyUsageFlags::NONE;
            constructor_info.return_type = result;
            if crate::native_profile::defaults() && !constructor.arguments.is_empty() {
                constructor_info.default_arguments = behavior.method_default_arguments("_init");
            }
            methods.push(constructor_info);
            for (index, method) in behavior.methods().iter().enumerate() {
                if self
                    .specific_names
                    .contains_key(&StringName::from(method.name))
                {
                    continue;
                }
                let mut info = method_info(
                    method.name,
                    index as i32 + 4,
                    method
                        .arguments
                        .iter()
                        .enumerate()
                        .map(|(argument_index, name)| {
                            let mut info = PropertyInfo::new_var::<Variant>(name);
                            if let Some(kind) = behavior
                                .method_argument_types(method.name)
                                .get(argument_index)
                            {
                                info.variant_type = *kind;
                            }
                            info
                        })
                        .collect(),
                );
                if let Some(arguments) = behavior.method_argument_info(method.name) {
                    info.arguments = arguments;
                }
                info.return_type = behavior.method_return_info(method.name).unwrap_or_else(|| {
                    let mut info = PropertyInfo::new_var::<Variant>("");
                    info.variant_type = behavior.method_return_type(method.name);
                    info
                });
                // The official 4.7.2 ABI misreads this pointer array. Only the
                // separately negotiated engine fix may publish native defaults.
                if crate::native_profile::defaults() && !method.arguments.is_empty() {
                    info.default_arguments = behavior.method_default_arguments(method.name);
                }

                methods.push(info);
            }
        }
        for (index, method) in methods.iter_mut().enumerate() {
            method.id = index as i32 + 1;
        }
        methods
    }
    fn call(
        mut this: SiMut<Self>,
        method: StringName,
        args: &[&Variant],
    ) -> Result<Variant, CallErrorType> {
        let parallel_callback = if this.parallel.is_some()
            && method == this.callback_names.process
            && this.callbacks.process
        {
            Some(false)
        } else if this.parallel.is_some()
            && method == this.callback_names.physics_process
            && this.callbacks.physics_process
        {
            Some(true)
        } else {
            None
        };
        if parallel_callback.is_some() {
            if godot::init::is_main_thread() {
                Self::refresh(&mut this);
            }
            if let Some(binding) = &this.parallel {
                if args.len() != 1 {
                    return Err(CallErrorType::InvalidArgument);
                }
                let Ok(delta) = args[0].try_to::<f64>() else {
                    return Err(CallErrorType::InvalidArgument);
                };
                binding.call(parallel_callback.expect("matched callback"), delta);
                return Ok(Variant::nil());
            }
        }
        if !script_thread() {
            return Err(CallErrorType::InvalidMethod);
        }
        let result = Self::invoke(&mut this, method, args);
        Self::finish_metadata(&mut this);
        result
    }
    fn is_placeholder(&self) -> bool {
        self.placeholder
    }
    fn has_method(&self, method: StringName) -> bool {
        if !script_thread() {
            return false;
        }
        if method == REFRESH_PROPERTIES || method == "_init" {
            return true;
        }
        let callback = CallbackMethod::from_cached(&method, &self.callback_names);
        if callback != CallbackMethod::Other {
            return callback.enabled(&self.callbacks);
        }
        self.specific_names.contains_key(&method) || self.method_names.contains(&method)
    }
    fn get_script(&self) -> &Gd<Script> {
        &self.script
    }
    fn get_property_type(&self, name: StringName) -> VariantType {
        if !script_thread() {
            return VariantType::NIL;
        }
        if self.behavior.metadata_dirty() && self.behavior.borrow().is_some() {
            self.get_property_list();
        }
        self.cached_properties
            .borrow()
            .iter()
            .find(|info| crate::properties::is_value(info) && info.property_name == name)
            .map_or(VariantType::NIL, |info| info.variant_type)
    }
    fn to_string(&self) -> GString {
        "RustScriptInstance".into()
    }
    fn get_property_state(&self) -> Vec<(StringName, Variant)> {
        if !script_thread() {
            return Vec::new();
        }
        if !self.can_execute {
            return self
                .cached_properties
                .borrow()
                .iter()
                .filter(|p| p.usage.ord() & PropertyUsageFlags::STORAGE.ord() != 0)
                .filter_map(|p| {
                    self.get_property(p.property_name.clone())
                        .map(|v| (p.property_name.clone(), v))
                })
                .collect();
        }
        if self.behavior.borrow().is_none() {
            return self
                .cached_properties
                .borrow()
                .iter()
                .filter(|info| (info.usage.ord() & PropertyUsageFlags::STORAGE.ord()) != 0)
                .filter_map(|info| {
                    self.get_property(info.property_name.clone())
                        .map(|value| (info.property_name.clone(), value))
                })
                .collect();
        }
        let binding = self.behavior.borrow();
        let Some(behavior) = binding.as_ref() else {
            return Vec::new();
        };
        crate::properties::values(behavior.as_ref(), &self.get_property_list(), true)
    }
    fn on_property_get_revert(&self, name: StringName) -> Option<Variant> {
        if !script_thread() {
            return None;
        }
        if !self.can_execute {
            return self.cached_reverts.borrow().get(&name).cloned();
        }
        let binding = self.behavior.borrow();
        if let Some(behavior) = binding.as_ref() {
            return behavior.property_revert(&name.to_string());
        }
        self.cached_reverts.borrow().get(&name).cloned()
    }
    fn on_validate_property(&self, mut property: PropertyInfo) -> Option<PropertyInfo> {
        if !self.can_execute {
            return None;
        }
        if !script_thread() {
            return None;
        }
        self.behavior.borrow().as_ref().and_then(|behavior| {
            behavior
                .validate_property(&mut property)
                .then_some(property)
        })
    }

    fn get_language(&self) -> Gd<ScriptLanguage> {
        self.language.clone()
    }
    fn on_refcount_decremented(&self) -> bool {
        // No independent GC owns the object. Allow Godot to destroy it at zero.
        // Returning false leaves a zero-refcount zombie invisible to WeakRef.
        true
    }
    fn on_refcount_incremented(&self) {}
    fn property_get_fallback(&self, _name: StringName) -> Option<Variant> {
        None
    }
    fn property_set_fallback(_this: SiMut<Self>, _name: StringName, _value: &Variant) -> bool {
        false
    }
    fn get_method_argument_count(&self, method: StringName) -> Option<u32> {
        if !script_thread() {
            return None;
        }
        match CallbackMethod::from_cached(&method, &self.callback_names) {
            CallbackMethod::EnterTree if self.callbacks.enter_tree => Some(0),
            CallbackMethod::ExitTree if self.callbacks.exit_tree => Some(0),
            CallbackMethod::Input if self.callbacks.input => Some(1),
            CallbackMethod::UnhandledInput if self.callbacks.unhandled_input => Some(1),
            CallbackMethod::UnhandledKeyInput if self.callbacks.unhandled_key_input => Some(1),
            CallbackMethod::GuiInput if self.callbacks.gui_input => Some(1),
            CallbackMethod::Notification if self.callbacks.notification => Some(1),
            CallbackMethod::Ready if self.callbacks.ready => Some(0),
            CallbackMethod::Process if self.callbacks.process => Some(1),
            CallbackMethod::PhysicsProcess if self.callbacks.physics_process => Some(1),
            CallbackMethod::Other => self
                .cached_methods
                .iter()
                .find(|info| info.method_name == method)
                .map(|info| info.arguments.len() as u32),
            _ => None,
        }
    }
}

fn property_info_dictionary(info: &PropertyInfo) -> AnyDictionary {
    let mut value = property_dictionary(&info.property_name.to_string(), info.variant_type)
        .try_cast_var_dictionary()
        .expect("untyped metadata");
    value.set("hint", info.hint_info.hint.ord() as i64);
    value.set("hint_string", &info.hint_info.hint_string);
    value.set("class_name", &info.class_name);
    value.set("usage", info.usage.ord() as i64);
    value.upcast_any_dictionary()
}

fn property_dictionary(name: &str, ty: VariantType) -> AnyDictionary {
    let mut info = VarDictionary::new();
    info.set("name", name);
    info.set("type", ty.ord() as i64);
    info.set("hint", 0);
    info.set("hint_string", "");
    info.set("usage", PropertyUsageFlags::DEFAULT.ord() as i64);
    info.set("class_name", "");
    info.upcast_any_dictionary()
}

pub(crate) fn describe_method(
    behavior: &dyn bridge::RustObjectScript,
    method: &bridge::ScriptMethod,
) -> AnyDictionary {
    let types = if method.arguments.is_empty() {
        Vec::new()
    } else {
        behavior.method_argument_types(method.name)
    };
    let mut info = callable_dictionary(method.name, method.arguments, &types)
        .try_cast_var_dictionary()
        .expect("untyped metadata");
    if !method.arguments.is_empty() {
        if let Some(args) = behavior.method_argument_info(method.name) {
            info.set(
                "args",
                &args
                    .iter()
                    .map(property_info_dictionary)
                    .collect::<Array<AnyDictionary>>(),
            );
        }
    }
    if method.name == "_init" {
        let mut result = PropertyInfo::new_var::<Variant>("");
        result.usage = PropertyUsageFlags::NONE;
        info.set("return", property_info_dictionary(&result));
    } else {
        info.set(
            "return",
            property_dictionary("", behavior.method_return_type(method.name)),
        );
        if let Some(result) = behavior.method_return_info(method.name) {
            info.set("return", property_info_dictionary(&result));
        }
    }
    let defaults: Array<Variant> = if method.arguments.is_empty() {
        Array::new()
    } else {
        behavior
            .method_default_arguments(method.name)
            .into_iter()
            .collect()
    };
    info.set("default_args", &defaults);
    info.upcast_any_dictionary()
}

fn callable_dictionary(name: &str, arguments: &[&str], types: &[VariantType]) -> AnyDictionary {
    let mut info = VarDictionary::new();
    let mut args = Array::<AnyDictionary>::new();
    for (index, argument) in arguments.iter().enumerate() {
        args.push(property_dictionary(
            argument,
            types.get(index).copied().unwrap_or(VariantType::NIL),
        ));
    }
    info.set("name", name);
    info.set("args", &args);
    info.set("return", property_dictionary("", VariantType::NIL));
    info.set("default_args", &Array::<Variant>::new());
    info.set("flags", MethodFlags::NORMAL.ord() as i64);
    info.upcast_any_dictionary()
}

pub(crate) fn method_info(name: &str, id: i32, arguments: Vec<PropertyInfo>) -> MethodInfo {
    MethodInfo {
        id,
        method_name: name.into(),
        class_name: ClassId::new_cached::<RustScript>(|| "RustScript".to_string()),
        return_type: PropertyInfo::new_var::<Variant>(""),
        arguments,
        default_arguments: Vec::new(),
        flags: MethodFlags::NORMAL,
    }
}

#[cfg(test)]
mod execution_tests {
    use super::execution_allowed;

    #[test]
    fn placeholders_never_execute_even_for_tool_scripts() {
        for in_editor in [false, true] {
            for is_tool in [false, true] {
                assert!(!execution_allowed(true, in_editor, is_tool));
            }
        }
    }

    #[test]
    fn editor_execution_requires_an_explicit_tool_behavior() {
        assert!(!execution_allowed(false, true, false));
        assert!(execution_allowed(false, true, true));
    }

    #[test]
    fn runtime_execution_is_available_for_both_tool_and_gameplay_scripts() {
        assert!(execution_allowed(false, false, false));
        assert!(execution_allowed(false, false, true));
    }
}
