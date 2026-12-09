#[cfg(panic = "abort")]
compile_error!(
    "Rust Scripting requires panic=unwind so callbacks and worker panics can be contained; remove panic=abort from your Cargo profile/configuration"
);

use godot::builtin::{AnyDictionary, Array, VarArray, VarDictionary};
use godot::classes::{
    Engine, IScriptLanguageExtension, Object, Script, ScriptLanguage, ScriptLanguageExtension,
};
use godot::global::Error;
use godot::init::{ExtensionLibrary, InitStage, gdextension};
use godot::meta::conv::RawPtr;
use godot::prelude::*;
use std::cell::RefCell;
use std::ffi::c_void;
use std::sync::atomic::{AtomicI64, Ordering};

pub use rust_script_debug::{RustScriptProperties, debug_script, rust_handlers, rust_script};

mod analyzer;
pub mod async_scope;
pub mod bridge;
mod class_callbacks;
mod debug;
mod dispatch_state;
mod editor;
#[cfg(test)]
#[path = "../build_support/embedded.rs"]
mod embedded_tests;
mod format;
pub mod language_support;
pub mod native_audio;
pub mod native_movie;
mod native_profile;
pub mod native_physics_server;
mod native_physics_server_generated;
pub mod native_spaces;
pub mod native_spaces_3d;
mod native_virtuals;
pub mod ownership;
pub mod parallel;
pub mod profiling;
mod properties;
mod resource_graph;
mod runtime;
mod script;
mod script_api;
mod source_identity;
mod source_load;
mod startup;
pub mod tasks;

thread_local! {
    static LANGUAGE: RefCell<Option<Gd<RustScriptLanguage>>> = const { RefCell::new(None) };
    static LOADER: RefCell<Option<Gd<format::RustSourceLoader>>> = const { RefCell::new(None) };
    static SAVER: RefCell<Option<Gd<format::RustSourceSaver>>> = const { RefCell::new(None) };
}

static LANGUAGE_ID: AtomicI64 = AtomicI64::new(0);

fn language() -> Option<Gd<RustScriptLanguage>> {
    let id = InstanceId::try_from_i64(LANGUAGE_ID.load(Ordering::Acquire))?;
    Gd::try_from_instance_id(id).ok()
}

#[derive(GodotClass)]
#[class(base = ScriptLanguageExtension, tool, init)]
struct RustScriptLanguage {
    base: Base<ScriptLanguageExtension>,
}

fn analyzer_root() -> Option<String> {
    if !Engine::singleton().is_editor_hint() {
        return None;
    }
    let root = godot::classes::ProjectSettings::singleton()
        .globalize_path("res://")
        .to_string();
    Some(root.trim_end_matches(['/', '\\']).to_owned())
}

#[godot_api]
impl RustScriptLanguage {
    #[func]
    fn native_profile(&self) -> VarDictionary {
        native_profile::info()
    }
    #[func]
    fn language_status(&self) -> VarDictionary {
        language_support::thread_context_info()
    }
    #[func]
    fn language_protocol_hits(&self) -> VarDictionary {
        language_support::protocol_hits()
    }
    #[func]
    fn get_global_constant(&self, name: GString) -> Variant {
        language_support::global_constant(&name.to_string()).unwrap_or_default()
    }
    #[func]
    fn request_source(&self, path: GString) -> i64 {
        source_load::request(path.to_string())
    }
    #[func]
    fn poll_source(&self, id: i64) -> VarDictionary {
        source_load::poll(id)
    }
    #[func]
    fn cancel_source(&self, id: i64) -> bool {
        source_load::cancel(id)
    }
    #[func]
    fn generate_signal_handler(&self, name: GString, args: PackedStringArray) -> GString {
        editor::make_handler(
            &name.to_string(),
            &args
                .as_slice()
                .iter()
                .map(ToString::to_string)
                .collect::<Vec<_>>(),
        )
        .unwrap_or_default()
        .as_str()
        .into()
    }
    #[func]
    fn analyzer_request(
        &self,
        kind: GString,
        path: GString,
        code: GString,
        argument: GString,
        buffers: GString,
    ) -> i64 {
        analyzer_root().map_or(0, |root| {
            analyzer::request_action(
                &root,
                &kind.to_string(),
                &path.to_string(),
                &code.to_string(),
                &argument.to_string(),
                &buffers.to_string(),
            ) as i64
        })
    }
    #[func]
    fn analyzer_poll(&self, id: i64) -> GString {
        GString::from(analyzer::poll_action(id as u64).to_string().as_str())
    }
    #[func]
    fn analyzer_cancel(&self, id: i64) {
        analyzer::cancel_action(id as u64);
    }
    #[func]
    fn analyzer_open_buffers(&self, buffers: GString) {
        if let Some(root) = analyzer_root() {
            analyzer::open_buffers(&root, &buffers.to_string());
        }
    }
    #[func]
    fn analyzer_sync(&self, path: GString, source: GString) -> bool {
        analyzer_root()
            .is_some_and(|root| analyzer::sync(&root, &path.to_string(), &source.to_string()))
    }

    #[func]
    fn analyzer_completion_update(&self, path: GString, code: GString) -> bool {
        analyzer_root().is_some_and(|root| {
            analyzer::completion_update(&root, &path.to_string(), &code.to_string())
        })
    }

    #[func]
    fn analyzer_metrics(&self) -> GString {
        GString::from(analyzer::metrics().to_string().as_str())
    }

    #[func]
    fn analyzer_status(&self) -> GString {
        GString::from(&analyzer::status())
    }

    #[func]
    fn analyzer_restart(&self) {
        analyzer::restart();
    }

    #[func]
    fn analyzer_diagnostics(&self, path: GString, source: GString) -> Array<AnyDictionary> {
        let mut output = Array::new();
        if let Some(root) = analyzer_root() {
            let path = path.to_string();
            let source = source.to_string();
            analyzer::sync(&root, &path, &source);
            for item in analyzer::diagnostics(&root, &path, &source) {
                let mut value = VarDictionary::new();
                value.set("line", item.line);
                value.set("column", item.column);
                value.set("message", item.message.as_str());
                value.set("severity", item.severity);
                output.push(value.upcast_any_dictionary());
            }
            if editor::has_script_marker(&source) && editor::syntax_error(&source).is_none() {
                for (line, column, message) in editor::contract_errors(&source) {
                    let mut value = VarDictionary::new();
                    value.set("line", line);
                    value.set("column", column);
                    value.set("message", message.as_str());
                    value.set("severity", 1);
                    output.push(value.upcast_any_dictionary());
                }
            }
        }
        output
    }

    #[func]
    fn analyzer_hover(&self, path: GString, code: GString) -> GString {
        analyzer_root()
            .and_then(|root| {
                analyzer::cached_action(&root, "hover", &path.to_string(), &code.to_string(), "")
                    .and_then(|v| v["text"].as_str().map(str::to_owned))
            })
            .map_or_else(GString::new, |value| GString::from(value.as_str()))
    }

    #[func]
    fn analyzer_references(&self, path: GString, code: GString) -> Array<AnyDictionary> {
        let mut output = Array::new();
        if let Some(root) = analyzer_root() {
            if let Some(data) = analyzer::cached_action(
                &root,
                "references",
                &path.to_string(),
                &code.to_string(),
                "",
            ) {
                for item in data["locations"].as_array().into_iter().flatten() {
                    let mut value = VarDictionary::new();
                    value.set("path", item["path"].as_str().unwrap_or_default());
                    value.set("line", item["line"].as_i64().unwrap_or(0));
                    value.set("column", item["column"].as_i64().unwrap_or(0));
                    output.push(value.upcast_any_dictionary());
                }
            }
        }
        output
    }

    #[func]
    fn analyzer_rename(
        &self,
        path: GString,
        code: GString,
        new_name: GString,
    ) -> Array<AnyDictionary> {
        let mut output = Array::new();
        if let Some(root) = analyzer_root() {
            if let Some(data) = analyzer::cached_action(
                &root,
                "rename",
                &path.to_string(),
                &code.to_string(),
                &new_name.to_string(),
            ) {
                for edit in data["edits"].as_array().into_iter().flatten() {
                    output.push(action_edit_dictionary(edit));
                }
            }
        }
        output
    }

    #[func]
    fn analyzer_semantic_tokens(&self, path: GString, source: GString) -> Array<AnyDictionary> {
        let mut output = Array::new();
        if let Some(root) = analyzer_root() {
            for item in analyzer::semantic_tokens(&root, &path.to_string(), &source.to_string()) {
                let mut value = VarDictionary::new();
                value.set("line", item.line);
                value.set("column", item.column);
                value.set("length", item.length);
                value.set("kind", item.kind.as_str());
                output.push(value.upcast_any_dictionary());
            }
        }
        output
    }

    #[func]
    fn analyzer_code_actions(
        &self,
        path: GString,
        source: GString,
        line: i32,
        column: i32,
    ) -> Array<AnyDictionary> {
        let mut output = Array::new();
        if let Some(root) = analyzer_root() {
            let text = source.to_string();
            let Some(at) = analyzer::action_offset(&text, line, column) else {
                return output;
            };
            let code = format!("{}\u{ffff}{}", &text[..at], &text[at..]);
            if let Some(data) =
                analyzer::cached_action(&root, "code_actions", &path.to_string(), &code, "")
            {
                for action in data["actions"].as_array().into_iter().flatten() {
                    if action.get("disabled_reason").is_some() {
                        continue;
                    }
                    let mut item = VarDictionary::new();
                    item.set("title", action["title"].as_str().unwrap_or_default());
                    let mut edits = Array::<AnyDictionary>::new();
                    for edit in action["edits"].as_array().into_iter().flatten() {
                        edits.push(action_edit_dictionary(edit));
                    }
                    item.set("edits", &edits);
                    output.push(item.upcast_any_dictionary());
                }
            }
        }
        output
    }
}

fn action_edit_dictionary(edit: &serde_json::Value) -> AnyDictionary {
    let mut value = VarDictionary::new();
    value.set("path", edit["path"].as_str().unwrap_or_default());
    for key in ["line", "column", "end_line", "end_column"] {
        value.set(key, edit[key].as_i64().unwrap_or(0));
    }
    value.set("new_text", edit["new_text"].as_str().unwrap_or_default());
    value.upcast_any_dictionary()
}

#[godot_api]
impl IScriptLanguageExtension for RustScriptLanguage {
    fn get_name(&self) -> GString {
        "Rust".into()
    }
    fn get_type(&self) -> GString {
        "RustScript".into()
    }
    fn get_extension(&self) -> GString {
        "rs".into()
    }
    fn init_ext(&mut self) {
        language_support::initialize();
    }
    fn finish(&mut self) {
        let _base = self.base_mut();
        parallel::shutdown();
        tasks::shutdown();
        language_support::finish();
        profiling::stop();
    }
    fn get_reserved_words(&self) -> PackedStringArray {
        let mut words = PackedStringArray::new();
        for word in [
            "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum",
            "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod",
            "move", "mut", "pub", "ref", "return", "self", "Self", "static", "struct", "super",
            "trait", "true", "type", "unsafe", "use", "where", "while",
        ] {
            words.push(word);
        }
        words
    }
    fn is_control_flow_keyword(&self, keyword: GString) -> bool {
        matches!(
            keyword.to_string().as_str(),
            "if" | "else" | "match" | "for" | "while" | "loop" | "return" | "break" | "continue"
        )
    }
    fn get_comment_delimiters(&self) -> PackedStringArray {
        let mut values = PackedStringArray::new();
        values.push("//");
        values
    }
    fn get_string_delimiters(&self) -> PackedStringArray {
        let mut values = PackedStringArray::new();
        values.push("\" \"");
        values
    }
    fn make_template(
        &self,
        template: GString,
        _class_name: GString,
        base_class_name: GString,
    ) -> Option<Gd<Script>> {
        let supplied = template.to_string();
        let code = if editor::has_script_marker(&supplied) {
            supplied.as_str()
        } else {
            match base_class_name.to_string().as_str() {
                "Resource" => include_str!("../../templates/godot_resource.rs.template"),
                "RefCounted" => include_str!("../../templates/godot_refcounted.rs.template"),
                _ => include_str!("../../templates/godot_node.rs.template"),
            }
        };
        let base = base_class_name.to_string();
        let base = base
            .strip_prefix('"')
            .and_then(|path| path.strip_suffix('"'))
            .unwrap_or(&base);
        let inheritance = if base.starts_with("res://") && base.ends_with(".rs") {
            format!("// godot-rust-extends: {base}")
        } else if base.is_empty() {
            "// godot-rust-base: Node".to_owned()
        } else {
            format!("// godot-rust-base: {base}")
        };
        let code = code.replace("{{INHERITANCE}}", &inheritance);
        Some(script::RustScript::with_source(GString::from(&code)).upcast())
    }
    fn get_built_in_templates(&self, object: StringName) -> Array<AnyDictionary> {
        let mut templates = Array::new();
        if object != "Node" && object != "RefCounted" && object != "Resource" {
            return templates;
        }
        let mut item = VarDictionary::new();
        let (name, content) = match object.to_string().as_str() {
            "Resource" => (
                "Godot Resource",
                include_str!("../../templates/godot_resource.rs.template"),
            ),
            "RefCounted" => (
                "Godot RefCounted Object",
                include_str!("../../templates/godot_refcounted.rs.template"),
            ),
            _ => (
                "Godot Node Adapter",
                include_str!("../../templates/godot_node.rs.template"),
            ),
        };
        item.set("inherit", &object);
        item.set("name", name);
        item.set(
            "description",
            "Compiled Rust behavior for the selected Godot base class",
        );
        item.set("content", content);
        item.set("id", 0);
        item.set("origin", 0);
        templates.push(item.upcast_any_dictionary());
        templates
    }
    fn is_using_templates(&mut self) -> bool {
        true
    }
    fn validate(
        &self,
        script: GString,
        path: GString,
        validate_functions: bool,
        validate_errors: bool,
        validate_warnings: bool,
        _validate_safe_lines: bool,
    ) -> AnyDictionary {
        let mut result = VarDictionary::new();
        let source = script.to_string();
        let marker = editor::has_script_marker(&source);
        let syntax = editor::syntax_error(&source);
        let mut contract = if marker && syntax.is_none() {
            editor::contract_errors(&source)
        } else {
            Vec::new()
        };
        if marker && syntax.is_none() && editor::metadata(&source).parent_script.is_none() {
            let base = editor::metadata(&source).base_type;
            let db = godot::classes::ClassDb::singleton();
            if !db.class_exists(base.as_str()) {
                contract.push((1, 1, format!("Unknown Godot base class: {base}")));
            } else if !db.is_parent_class(base.as_str(), "Node") {
                let c = editor::callback_methods(&source);
                if c.requires_node() {
                    contract.push((
                        1,
                        1,
                        "Node lifecycle callbacks require a Node-derived base.".into(),
                    ));
                }
            }
        }
        if marker && syntax.is_none() && editor::metadata(&source).parent_script.is_none() {
            let base = StringName::from(editor::metadata(&source).base_type.as_str());
            for message in class_callbacks::errors(&editor::callback_methods(&source), &base) {
                contract.push((1, 1, message));
            }
        }
        let inheritance_error =
            if marker && syntax.is_none() && path.to_string().starts_with("res://") {
                editor::script_ancestors(&path.to_string(), &source, |parent| {
                    let parent = GString::from(parent);
                    godot::classes::FileAccess::file_exists(&parent).then(|| {
                        godot::classes::FileAccess::get_file_as_string(&parent).to_string()
                    })
                })
                .err()
            } else {
                None
            };
        let analyzer_items = if path.to_string().starts_with("res://") {
            analyzer_root()
                .map(|root| {
                    analyzer::sync(&root, &path.to_string(), &source);
                    analyzer::diagnostics(&root, &path.to_string(), &source)
                })
                .unwrap_or_default()
        } else {
            Vec::new()
        };
        result.set(
            "valid",
            syntax.is_none()
                && contract.is_empty()
                && inheritance_error.is_none()
                && !analyzer_items.iter().any(|item| item.severity == 1),
        );
        if validate_functions {
            let mut names = PackedStringArray::new();
            for symbol in editor::symbols(&source)
                .into_iter()
                .filter(|symbol| symbol.kind == 1)
            {
                names.push(format!("{}:{}", symbol.name, symbol.line).as_str());
            }
            result.set("functions", &names);
        }
        if validate_errors {
            let mut errors = Array::<AnyDictionary>::new();
            if let Some((line, column, message)) = syntax {
                errors.push(validation_error(&path, line, column, &message));
            }
            for (line, column, message) in &contract {
                errors.push(validation_error(&path, *line, *column, message));
            }
            if let Some(message) = &inheritance_error {
                errors.push(validation_error(&path, 1, 1, message));
            }
            for item in &analyzer_items {
                if item.severity == 1 {
                    errors.push(validation_error(
                        &path,
                        item.line,
                        item.column,
                        &item.message,
                    ));
                }
            }
            result.set("errors", &errors);
        }
        if validate_warnings {
            let mut warnings = Array::<AnyDictionary>::new();
            for item in &analyzer_items {
                if item.severity == 2 {
                    warnings.push(validation_warning(item.line, &item.message));
                }
            }
            result.set("warnings", &warnings);
        }
        result.upcast_any_dictionary()
    }
    fn validate_path(&self, _path: GString) -> GString {
        // Godot expects an error message here; an empty string means the path is valid.
        GString::new()
    }
    fn supports_builtin_mode(&self) -> bool {
        true
    }
    fn supports_documentation(&self) -> bool {
        true
    }
    fn can_inherit_from_file(&self) -> bool {
        true
    }
    fn find_function(&self, function: GString, code: GString) -> i32 {
        editor::symbols(&code.to_string())
            .into_iter()
            .find(|symbol| symbol.kind == 1 && symbol.name == function.to_string())
            .map_or(-1, |symbol| symbol.line - 1)
    }
    fn make_function(
        &self,
        _class_name: GString,
        function_name: GString,
        function_args: PackedStringArray,
    ) -> GString {
        editor::make_handler(
            &function_name.to_string(),
            &function_args
                .as_slice()
                .iter()
                .map(ToString::to_string)
                .collect::<Vec<_>>(),
        )
        .unwrap_or_else(|error| {
            godot_error!("Rust handler: {}", error);
            String::new()
        })
        .as_str()
        .into()
    }
    fn can_make_function(&self) -> bool {
        if !Engine::singleton().is_editor_hint() {
            return false;
        }
        let interface = godot::classes::EditorInterface::singleton();
        let Some(editor) = interface
            .get_script_editor()
            .and_then(|se| se.get_current_editor())
            .and_then(|se| se.get_base_editor())
            .and_then(|e| e.try_cast::<godot::classes::CodeEdit>().ok())
        else {
            return false;
        };
        syn::parse_file(&editor.get_text().to_string())
            .ok()
            .is_some_and(|file| {
                file.items
                    .iter()
                    .any(|item| matches!(item,syn::Item::Impl(i) if editor::typed_script_impl(i)))
            })
    }
    fn open_in_external_editor(
        &mut self,
        _script: Option<Gd<Script>>,
        _line: i32,
        _column: i32,
    ) -> Error {
        Error::ERR_UNAVAILABLE
    }
    fn overrides_external_editor(&mut self) -> bool {
        false
    }
    fn complete_code(
        &self,
        code: GString,
        path: GString,
        _owner: Option<Gd<Object>>,
    ) -> AnyDictionary {
        let source = code.to_string();
        let prefix = editor::completion_prefix(&source);
        let mut options = Array::<AnyDictionary>::new();
        let mut call_hint = String::new();
        if let Some(root) = analyzer_root() {
            for item in analyzer::completion(&root, &path.to_string(), &source) {
                let display = if item.detail.is_empty() {
                    item.label.clone()
                } else {
                    format!("{} — {}", item.label, item.detail)
                };
                options.push(completion_option_text(&display, &item.insert, item.kind));
            }
            if source
                .split('\u{ffff}')
                .next()
                .unwrap_or(&source)
                .trim_end()
                .ends_with(['(', ','])
            {
                call_hint =
                    analyzer::signature_help(&root, &path.to_string(), &source).unwrap_or_default();
            }
        }
        if options.is_empty() && !prefix.is_empty() {
            let mut seen = std::collections::HashSet::new();
            for symbol in editor::symbols(&source.replace('\u{ffff}', "")) {
                if symbol.name.starts_with(&prefix)
                    && symbol.name != prefix
                    && seen.insert(symbol.name.clone())
                {
                    options.push(completion_option(&symbol.name, symbol.kind));
                }
            }
            for keyword in [
                "fn",
                "let",
                "mut",
                "pub",
                "struct",
                "impl",
                "use",
                "self",
                "Self",
                "if",
                "else",
                "match",
                "return",
                "Some",
                "None",
                "Variant",
                "Gd",
                "godot_print",
            ] {
                if keyword.starts_with(&prefix)
                    && keyword != prefix
                    && seen.insert(keyword.to_string())
                {
                    options.push(completion_option(keyword, 10));
                }
            }
        }
        let mut result = VarDictionary::new();
        result.set("result", Error::OK.ord());
        result.set("force", false);
        result.set("call_hint", call_hint.as_str());
        result.set("options", &options);
        result.upcast_any_dictionary()
    }
    fn lookup_code(
        &self,
        code: GString,
        symbol: GString,
        path: GString,
        _owner: Option<Gd<Object>>,
    ) -> AnyDictionary {
        let mut result = VarDictionary::new();
        if let Some(root) = analyzer_root() {
            if let Some(value) = analyzer::cached_action(
                &root,
                "definition",
                &path.to_string(),
                &code.to_string(),
                "",
            ) {
                if let Some(location) = value["locations"].as_array().and_then(|v| v.first()) {
                    result.set("result", Error::OK.ord());
                    result.set("type", 0);
                    result.set("script_path", location["path"].as_str().unwrap_or_default());
                    result.set(
                        "location",
                        location["line"].as_i64().map_or(-1, |line| line + 1),
                    );
                    return result.upcast_any_dictionary();
                }
            }
        }
        if let Some(found) = editor::symbols(&code.to_string().replace('\u{ffff}', ""))
            .into_iter()
            .find(|item| item.name == symbol.to_string())
        {
            result.set("result", Error::OK.ord());
            result.set("type", 0);
            result.set("script_path", &path);
            result.set("location", found.line);
        } else {
            result.set("result", Error::ERR_UNAVAILABLE.ord());
            result.set("type", 0);
        }
        result.upcast_any_dictionary()
    }
    fn auto_indent_code(&self, code: GString, from_line: i32, to_line: i32) -> GString {
        GString::from(&editor::indent(&code.to_string(), from_line, to_line))
    }
    fn add_global_constant(&mut self, name: StringName, value: Variant) {
        language_support::hit("_add_global_constant");
        language_support::add_constant(&name.to_string(), value);
    }
    fn add_named_global_constant(&mut self, name: StringName, value: Variant) {
        language_support::hit("_add_named_global_constant");
        language_support::add_constant(&name.to_string(), value);
    }
    fn remove_named_global_constant(&mut self, name: StringName) {
        language_support::hit("_remove_named_global_constant");
        language_support::remove_constant(&name.to_string());
    }
    fn thread_enter(&mut self) {
        language_support::thread_enter();
    }
    fn thread_exit(&mut self) {
        language_support::thread_exit();
    }
    fn debug_get_error(&self) -> GString {
        debug::error()
    }
    fn debug_get_stack_level_count(&self) -> i32 {
        debug::level_count()
    }
    fn debug_get_stack_level_line(&self, level: i32) -> i32 {
        debug::frame(level).map_or(0, |frame| frame.line)
    }
    fn debug_get_stack_level_function(&self, level: i32) -> GString {
        debug::frame(level).map_or_else(GString::new, |frame| GString::from(&frame.method))
    }
    fn debug_get_stack_level_source(&self, level: i32) -> GString {
        debug::frame(level).map_or_else(GString::new, |frame| GString::from(&frame.path))
    }
    fn debug_get_stack_level_locals(
        &mut self,
        level: i32,
        _max_subitems: i32,
        _max_depth: i32,
    ) -> AnyDictionary {
        debug::values(level, false)
    }
    fn debug_get_stack_level_members(
        &mut self,
        level: i32,
        _max_subitems: i32,
        _max_depth: i32,
    ) -> AnyDictionary {
        debug::values(level, true)
    }
    unsafe fn debug_get_stack_level_instance_rawptr(&mut self, level: i32) -> RawPtr<*mut c_void> {
        debug::instance(level)
    }
    fn debug_get_globals(&mut self, max_subitems: i32, _max_depth: i32) -> AnyDictionary {
        language_support::debug_globals(max_subitems)
    }
    fn debug_parse_stack_level_expression(
        &mut self,
        level: i32,
        expression: GString,
        _max_subitems: i32,
        _max_depth: i32,
    ) -> GString {
        debug::expression(level, expression.to_string().trim()).unwrap_or_default()
    }
    fn debug_get_current_stack_info(&mut self) -> Array<AnyDictionary> {
        debug::stack_info()
    }
    fn reload_all_scripts(&mut self) {
        for path in format::loaded_paths() {
            if let Some(resource) =
                godot::classes::ResourceLoader::singleton().get_cached_ref(&path)
            {
                if let Ok(script) = resource.try_cast::<script::RustScript>() {
                    script::RustScript::reload_from_disk(script);
                }
            }
        }
    }
    fn reload_scripts(&mut self, scripts: VarArray, _soft_reload: bool) {
        for value in scripts.iter_shared() {
            if let Ok(script) = value.try_to::<Gd<script::RustScript>>() {
                script::RustScript::reload_from_disk(script);
            }
        }
    }
    fn reload_tool_script(&mut self, script: Option<Gd<Script>>, _soft_reload: bool) {
        if let Some(Ok(script)) = script.map(|value| value.try_cast::<script::RustScript>()) {
            script::RustScript::reload_from_disk(script);
        }
    }
    fn get_recognized_extensions(&self) -> PackedStringArray {
        format::packed_rs()
    }
    fn get_public_functions(&self) -> Array<AnyDictionary> {
        language_support::public_functions()
    }
    fn get_public_constants(&self) -> AnyDictionary {
        language_support::public_constants()
    }
    fn get_public_annotations(&self) -> Array<AnyDictionary> {
        language_support::public_annotations()
    }
    fn profiling_start(&mut self) {
        profiling::start();
    }
    fn profiling_stop(&mut self) {
        profiling::stop();
    }
    fn profiling_set_save_native_calls(&mut self, enable: bool) {
        language_support::hit("_profiling_set_save_native_calls");
        profiling::set_save_native_calls(enable);
    }
    unsafe fn profiling_get_accumulated_data_rawptr(
        &mut self,
        info_array: RawPtr<*mut godot::classes::native::ScriptLanguageExtensionProfilingInfo>,
        info_max: i32,
    ) -> i32 {
        unsafe { profiling::copy_to(info_array.ptr(), info_max, false) }
    }
    unsafe fn profiling_get_frame_data_rawptr(
        &mut self,
        info_array: RawPtr<*mut godot::classes::native::ScriptLanguageExtensionProfilingInfo>,
        info_max: i32,
    ) -> i32 {
        unsafe { profiling::copy_to(info_array.ptr(), info_max, true) }
    }
    fn frame(&mut self) {
        // Reaping/logging can reenter language debugger methods through Godot.
        // Keep the language borrow inaccessible across those engine calls.
        let _base = self.base_mut();
        analyzer::reap_finished();
        debug::refresh_active();
        profiling::next_frame();
        tasks::reap_completed();
        async_scope::frame();
    }
    fn handles_global_class_type(&self, type_: GString) -> bool {
        type_ == "RustScript"
    }
    fn get_global_class_name(&self, path: GString) -> AnyDictionary {
        let mut result = VarDictionary::new();
        if path.to_string().ends_with(".rs") && godot::classes::FileAccess::file_exists(&path) {
            let source = godot::classes::FileAccess::get_file_as_string(&path);
            let metadata = editor::metadata(&source.to_string());
            if let Some(name) = metadata.global_name {
                let mut base = metadata.base_type;
                if let Some(parent) = metadata.parent_script {
                    let parent_path = GString::from(parent.as_str());
                    if godot::classes::FileAccess::file_exists(&parent_path) {
                        let parent_source =
                            godot::classes::FileAccess::get_file_as_string(&parent_path);
                        if let Some(parent_name) =
                            editor::metadata(&parent_source.to_string()).global_name
                        {
                            base = parent_name;
                        }
                    }
                } else if !godot::classes::ClassDb::singleton()
                    .class_exists(&StringName::from(base.as_str()))
                {
                    base = "Node".into();
                }
                result.set("name", name.as_str());
                result.set("base_type", base.as_str());
                // Global Rust classes should keep the icon of their native node type.
                result.set("icon_path", "");
                result.set("is_abstract", false);
                result.set("is_tool", false);
            }
        }
        result.upcast_any_dictionary()
    }
}

fn validation_error(path: &GString, line: i32, column: i32, message: &str) -> AnyDictionary {
    let mut error = VarDictionary::new();
    error.set("path", path);
    error.set("line", line);
    error.set("column", column);
    error.set("message", message);
    error.upcast_any_dictionary()
}

fn validation_warning(line: i32, message: &str) -> AnyDictionary {
    let mut warning = VarDictionary::new();
    warning.set("start_line", line);
    warning.set("end_line", line);
    warning.set("code", 0_i64);
    warning.set("string_code", "RUST_ANALYZER");
    warning.set("message", message);
    warning.upcast_any_dictionary()
}

fn completion_option(name: &str, kind: i32) -> AnyDictionary {
    completion_option_text(name, name, kind)
}

fn completion_option_text(name: &str, insert: &str, kind: i32) -> AnyDictionary {
    let mut option = VarDictionary::new();
    option.set("kind", kind);
    option.set("display", name);
    option.set("insert_text", insert);
    option.set("font_color", Color::WHITE);
    option.set("icon", &Variant::nil());
    option.set("default_value", &Variant::nil());
    option.set("location", 0);
    option.upcast_any_dictionary()
}

struct RustScripting;

#[gdextension]
unsafe impl ExtensionLibrary for RustScripting {
    fn on_stage_init(level: InitStage) {
        if level == InitStage::Scene {
            native_profile::sample();
            tasks::start();
            parallel::start();
            async_scope::start();
            let language = RustScriptLanguage::new_alloc();
            let result = Engine::singleton()
                .register_script_language(&language.clone().upcast::<ScriptLanguage>());
            godot_print!("Rust script language registration: {:?}", result);
            LANGUAGE_ID.store(language.instance_id().to_i64(), Ordering::Release);
            LANGUAGE.with(|slot| *slot.borrow_mut() = Some(language));
            let loader = format::RustSourceLoader::new_gd();
            let saver = format::RustSourceSaver::new_gd();
            godot::classes::ResourceLoader::singleton().add_resource_format_loader(&loader);
            godot::classes::ResourceSaver::singleton().add_resource_format_saver(&saver);
            LOADER.with(|slot| *slot.borrow_mut() = Some(loader));
            SAVER.with(|slot| *slot.borrow_mut() = Some(saver));
            resource_graph::start();
            native_movie::start();
        }
    }

    fn on_stage_deinit(level: InitStage) {
        if level == InitStage::Scene {
            native_movie::shutdown();
            resource_graph::shutdown();
            source_load::shutdown();
            async_scope::shutdown();
            parallel::shutdown();
            tasks::shutdown();
            debug::clear_error();
            analyzer::stop();
            LOADER.with(|slot| {
                if let Some(loader) = slot.borrow_mut().take() {
                    godot::classes::ResourceLoader::singleton()
                        .remove_resource_format_loader(&loader);
                }
            });
            SAVER.with(|slot| {
                if let Some(saver) = slot.borrow_mut().take() {
                    godot::classes::ResourceSaver::singleton().remove_resource_format_saver(&saver);
                }
            });
            LANGUAGE.with(|slot| {
                if let Some(language) = slot.borrow_mut().take() {
                    LANGUAGE_ID.store(0, Ordering::Release);
                    Engine::singleton()
                        .unregister_script_language(&language.clone().upcast::<ScriptLanguage>());
                    language.free();
                }
            });
        }
    }
}
