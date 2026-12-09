use godot::classes::{InputEvent, Object};
use godot::prelude::*;

/// Downcast the callback owner to its Godot class when that class is known.
pub fn owner_as<T: Inherits<Object>>(owner: &Gd<Object>) -> Option<Gd<T>> {
    owner.clone().try_cast::<T>().ok()
}

/// Publish schema changes after a callback releases its exclusive behavior lease.
pub fn notify_properties_changed(owner: &mut Gd<Object>) -> bool {
    crate::ownership::notify_properties_changed(owner)
}

/// Declare Inspector fields directly from fields on `Script`.
/// Put this inside `impl RustNodeScript for Script`.
#[macro_export]
macro_rules! rust_script_properties {
    ($($field:ident : $ty:ty),* $(,)?) => {
        fn exported_properties(&self) -> Vec<$crate::bridge::ExportedProperty> {
            use godot::prelude::ToGodot;
            let defaults = Self::default();
            vec![$($crate::bridge::ExportedProperty {
                name: stringify!($field), default: defaults.$field.to_variant(),
            }),*]
        }
        fn get_property(&self, name: &str) -> Option<godot::prelude::Variant> {
            use godot::prelude::ToGodot;
            match name {
                $(stringify!($field) => Some(self.$field.to_variant()),)*
                _ => None,
            }
        }
        fn set_property(&mut self, name: &str, value: &godot::prelude::Variant) -> bool {
            match name {
                $(stringify!($field) => match value.try_to::<$ty>() {
                    Ok(parsed) => { self.$field = parsed; true }, Err(_) => false,
                },)*
                _ => false,
            }
        }
    };
}

/// Declare Godot-callable method and signal names. Implement `call_method` for behavior.
#[macro_export]
macro_rules! rust_script_declarations {
    (methods { $($method:literal => [$($argument:literal),* $(,)?]),* $(,)? }
     signals { $($signal:literal => [$($signal_arg:literal),* $(,)?]),* $(,)? }) => {
        fn methods(&self) -> Vec<$crate::bridge::ScriptMethod> {
            vec![$($crate::bridge::ScriptMethod { name: $method, arguments: &[$($argument),*] }),*]
        }
        fn signals(&self) -> Vec<$crate::bridge::ScriptSignal> {
            vec![$($crate::bridge::ScriptSignal { name: $signal, arguments: &[$($signal_arg),*] }),*]
        }
    };
}

/// Place this macro on a line where Godot's Rust script gutter may pause.
#[macro_export]
macro_rules! rust_breakpoint {
    () => {
        $crate::debug::checkpoint(line!() as i32)
    };
    ($script:expr $(; $($local:ident),+ $(,)?)?) => {{
        use godot::prelude::ToGodot;
        let locals = vec![$($( (stringify!($local).to_owned(), $local.to_variant()) ),+)?];
        $crate::debug::checkpoint_state(line!() as i32, $script, locals);
    }};
}

/// Keep the returned guard alive for a helper's stack frame; never captures self.
#[macro_export]
macro_rules! rust_debug_scope {
    ($path:expr, $name:expr $(; $($local:ident),+ $(,)?)?) => {{
        use godot::prelude::ToGodot;
        if $crate::debug::is_active_for_frame() {
            $crate::debug::scope_at($path,$name,line!() as i32,vec![$($( (stringify!($local).to_owned(), $local.to_variant()) ),+)?])
        } else {$crate::debug::FrameGuard::inactive()}
    }};
    ($name:expr $(; $($local:ident),+ $(,)?)?) => {{
        use godot::prelude::ToGodot;
        if $crate::debug::is_active_for_frame() {
            $crate::debug::scope($name,line!() as i32,vec![$($( (stringify!($local).to_owned(), $local.to_variant()) ),+)?])
        } else {$crate::debug::FrameGuard::inactive()}
    }};
}

/// Implemented by RustScriptProperties; metadata and storage derive from field types.
pub trait ScriptFields {
    fn field_properties(&self) -> Vec<godot::register::info::PropertyInfo>;
    fn field_get(&self, name: &str) -> Option<Variant>;
    fn field_set(&mut self, name: &str, value: &Variant) -> bool;
    fn field_default(name: &str) -> Option<Variant>;
    fn field_accepts(&self, _name: &str, _value: &Variant) -> Option<bool> {
        None
    }
}

/// A value displayed and saved by Godot's Inspector.
pub struct ExportedProperty {
    pub name: &'static str,
    pub default: Variant,
}

/// A method callable through Godot's script API.
pub struct ScriptMethod {
    pub name: &'static str,
    pub arguments: &'static [&'static str],
}

/// A Godot signal declared by the Rust script.
pub struct ScriptSignal {
    pub name: &'static str,
    pub arguments: &'static [&'static str],
}

/// Implement this trait in each attached `.rs` file.
pub trait RustObjectScript {
    /// Recording-only factory for the script selected in project settings.
    fn movie_writer(&self) -> Option<(&'static str, Box<dyn crate::native_movie::Writer>)> {
        None
    }

    /// Opt-in processing endpoint with independent Send + Sync state. Declare
    /// process/physics_process hooks to select engine scheduling; their bodies
    /// are replaced by this endpoint, including on the main thread.
    fn parallel_callbacks(&self) -> Option<std::sync::Arc<dyn crate::parallel::ParallelScript>> {
        None
    }
    /// Install an independent typed native physics endpoint on RustPhysicsSpace2D.
    fn native_space_2d(&self) -> Option<std::sync::Arc<dyn crate::native_spaces::Space2D>> {
        None
    }
    fn native_space_3d(&self) -> Option<std::sync::Arc<dyn crate::native_spaces_3d::Space3D>> {
        None
    }
    /// Install typed buffer callbacks on RustPhysicsServer2D/3D.
    fn native_physics_server_2d(
        &self,
    ) -> Option<std::sync::Arc<dyn crate::native_physics_server::ServerQueries2D>> {
        None
    }
    fn native_physics_server_3d(
        &self,
    ) -> Option<std::sync::Arc<dyn crate::native_physics_server::ServerQueries3D>> {
        None
    }
    /// Metadata/conversion-only validation for inert editor storage; never a setter.
    fn validate_property_value(&self, _name: &str, _value: &Variant) -> Option<bool> {
        None
    }
    /// Declared native virtual overrides, validated on the cold instantiation path.
    fn method_argument_info(
        &self,
        _name: &str,
    ) -> Option<Vec<godot::register::info::PropertyInfo>> {
        None
    }
    fn method_return_info(&self, _name: &str) -> Option<godot::register::info::PropertyInfo> {
        None
    }
    fn signal_argument_info(
        &self,
        _name: &str,
    ) -> Option<Vec<godot::register::info::PropertyInfo>> {
        None
    }
    fn native_virtuals(&self) -> Vec<&'static str> {
        Vec::new()
    }

    fn constructor(&self) -> ScriptMethod {
        ScriptMethod {
            name: "_init",
            arguments: &[],
        }
    }
    fn initialize(&mut self, _owner: &mut Gd<Object>, _args: &[&Variant]) -> Result<(), GString> {
        Ok(())
    }
    fn static_methods(&self) -> Vec<ScriptMethod> {
        Vec::new()
    }
    fn call_static(&self, _name: &str, _args: &[&Variant]) -> Option<Variant> {
        None
    }

    /// Opt in to pre-callback snapshots for reentrant property reads/serialization.
    fn reentrant_property_snapshot(&self) -> bool {
        false
    }

    fn enter_tree(&mut self, _owner: &mut Gd<Object>) {}
    fn exit_tree(&mut self, _owner: &mut Gd<Object>) {}
    fn input(&mut self, _owner: &mut Gd<Object>, _event: Gd<InputEvent>) {}
    fn unhandled_input(&mut self, _owner: &mut Gd<Object>, _event: Gd<InputEvent>) {}
    fn unhandled_key_input(&mut self, _owner: &mut Gd<Object>, _event: Gd<InputEvent>) {}
    fn gui_input(&mut self, _owner: &mut Gd<Object>, _event: Gd<InputEvent>) {}
    fn notification(&mut self, _owner: &mut Gd<Object>, _what: i32, _reversed: bool) {}

    fn ready(&mut self, _owner: &mut Gd<Object>) {}
    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {}
    fn physics_process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {}

    fn draw(&mut self, _owner: &mut Gd<Object>) -> () {}
    fn get_minimum_size(&mut self, _owner: &mut Gd<Object>) -> Vector2 {
        Vector2::ZERO
    }
    fn has_point(&mut self, _owner: &mut Gd<Object>, _point: Vector2) -> bool {
        false
    }
    fn integrate_forces_2d(
        &mut self,
        _owner: &mut Gd<Object>,
        _state: &mut Gd<godot::classes::PhysicsDirectBodyState2D>,
    ) -> () {
    }
    fn integrate_forces_3d(
        &mut self,
        _owner: &mut Gd<Object>,
        _state: &mut Gd<godot::classes::PhysicsDirectBodyState3D>,
    ) -> () {
    }
    fn get_configuration_warnings(&mut self, _owner: &mut Gd<Object>) -> PackedStringArray {
        PackedStringArray::new()
    }
    fn setup_local_to_scene(&mut self, _owner: &mut Gd<Object>) -> () {}
    fn input_event_2d(
        &mut self,
        _owner: &mut Gd<Object>,
        _viewport: Gd<godot::classes::Viewport>,
        _event: Gd<godot::classes::InputEvent>,
        _shape: i32,
    ) -> () {
    }
    fn input_event_3d(
        &mut self,
        _owner: &mut Gd<Object>,
        _camera: Gd<godot::classes::Camera3D>,
        _event: Gd<godot::classes::InputEvent>,
        _position: Vector3,
        _normal: Vector3,
        _shape: i32,
    ) -> () {
    }

    fn exported_properties(&self) -> Vec<ExportedProperty> {
        Vec::new()
    }
    /// Runtime-shaped properties; names and metadata may be owned/allocated.
    fn dynamic_properties(&self) -> Vec<godot::register::info::PropertyInfo> {
        Vec::new()
    }
    /// Bump when a setter changes the visible schema. No polling on ordinary frame callbacks.
    fn property_list_revision(&self) -> u64 {
        0
    }
    fn property_revert(&self, name: &str) -> Option<Variant> {
        self.exported_properties()
            .into_iter()
            .find(|property| property.name == name)
            .map(|property| property.default)
    }
    /// Godot's native _validate_property hook; return true if metadata changed.
    fn validate_property(&self, _property: &mut godot::register::info::PropertyInfo) -> bool {
        false
    }
    /// Override complete Inspector metadata (hint, class, array element type and usage).
    fn property_info(&self, _name: &str) -> Option<godot::register::info::PropertyInfo> {
        None
    }
    fn method_return_type(&self, _name: &str) -> VariantType {
        VariantType::NIL
    }
    /// Defaults correspond to the trailing declared parameters.
    fn method_default_arguments(&self, _name: &str) -> Vec<Variant> {
        Vec::new()
    }
    fn signal_argument_types(&self, _name: &str) -> Vec<VariantType> {
        Vec::new()
    }
    fn constants(&self) -> godot::builtin::VarDictionary {
        godot::builtin::VarDictionary::new()
    }
    fn rpc_config(&self) -> godot::builtin::VarDictionary {
        godot::builtin::VarDictionary::new()
    }

    fn property_type(&self, _name: &str) -> Option<VariantType> {
        None
    }
    fn get_property(&self, _name: &str) -> Option<Variant> {
        None
    }
    fn set_property(&mut self, _name: &str, _value: &Variant) -> bool {
        false
    }
    fn methods(&self) -> Vec<ScriptMethod> {
        Vec::new()
    }
    fn method_argument_types(&self, _name: &str) -> Vec<VariantType> {
        Vec::new()
    }
    fn signals(&self) -> Vec<ScriptSignal> {
        Vec::new()
    }
    fn is_editor_tool(&self) -> bool {
        false
    }
    fn call_method(
        &mut self,
        _owner: &mut Gd<Object>,
        _name: &str,
        _args: &[&Variant],
    ) -> Option<Variant> {
        None
    }

    /// Snapshot state before a behavior replacement. Override to include private state.
    fn save_state(&self) -> Vec<(String, Variant)> {
        crate::properties::values(self, &crate::properties::list(self), true)
            .into_iter()
            .map(|(name, value)| (name.to_string(), value))
            .collect()
    }

    /// Return false to reject a candidate behavior and keep the old instance.
    fn restore_state(&mut self, state: &[(String, Variant)]) -> bool {
        state.iter().all(|(name, value)| {
            let name = name
                .rsplit_once('#')
                .map_or(name.as_str(), |(_, field)| field);
            self.get_property(name).is_none() || self.set_property(name, value)
        })
    }
}

/// Backward-compatible name for node adapters. Frame callbacks apply only to Nodes.
pub use RustObjectScript as RustNodeScript;

pub struct CompositeScript {
    paths: Vec<String>,
    layers: Vec<Box<dyn RustNodeScript>>,
    class_caps: Vec<crate::editor::CallbackMethods>,
    lines: Vec<std::collections::HashMap<String, i32>>,
}

impl CompositeScript {
    pub fn new(paths: Vec<String>, layers: Vec<Box<dyn RustNodeScript>>) -> Self {
        debug_assert_eq!(paths.len(), layers.len());
        let class_caps = paths
            .iter()
            .map(|path| {
                crate::editor::callback_methods(
                    &godot::classes::FileAccess::get_file_as_string(&GString::from(path.as_str()))
                        .to_string(),
                )
            })
            .collect();
        let lines = paths
            .iter()
            .map(|path| {
                crate::editor::symbols(
                    &godot::classes::FileAccess::get_file_as_string(&GString::from(path.as_str()))
                        .to_string(),
                )
                .into_iter()
                .map(|symbol| (symbol.name, symbol.line))
                .collect()
            })
            .collect();
        Self {
            paths,
            layers,
            class_caps,
            lines,
        }
    }
}

impl RustNodeScript for CompositeScript {
    fn parallel_callbacks(&self) -> Option<std::sync::Arc<dyn crate::parallel::ParallelScript>> {
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.parallel_callbacks())
    }
    fn native_space_3d(&self) -> Option<std::sync::Arc<dyn crate::native_spaces_3d::Space3D>> {
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.native_space_3d())
    }
    fn native_space_2d(&self) -> Option<std::sync::Arc<dyn crate::native_spaces::Space2D>> {
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.native_space_2d())
    }
    fn native_physics_server_2d(
        &self,
    ) -> Option<std::sync::Arc<dyn crate::native_physics_server::ServerQueries2D>> {
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.native_physics_server_2d())
    }
    fn native_physics_server_3d(
        &self,
    ) -> Option<std::sync::Arc<dyn crate::native_physics_server::ServerQueries3D>> {
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.native_physics_server_3d())
    }
    fn reentrant_property_snapshot(&self) -> bool {
        self.layers
            .iter()
            .any(|layer| layer.reentrant_property_snapshot())
    }
    fn constructor(&self) -> ScriptMethod {
        self.layers
            .last()
            .map(|layer| layer.constructor())
            .unwrap_or(ScriptMethod {
                name: "_init",
                arguments: &[],
            })
    }
    fn initialize(&mut self, owner: &mut Gd<Object>, args: &[&Variant]) -> Result<(), GString> {
        let last = self.layers.len().saturating_sub(1);
        for (index, layer) in self.layers.iter_mut().enumerate() {
            if index == last {
                layer.initialize(owner, args)?;
            } else {
                let values =
                    crate::script_api::arguments(layer.as_ref(), &layer.constructor(), &[])?;
                let refs = values.iter().collect::<Vec<_>>();
                layer.initialize(owner, &refs)?;
            }
        }
        Ok(())
    }
    fn static_methods(&self) -> Vec<ScriptMethod> {
        let mut methods: Vec<ScriptMethod> = Vec::new();
        for layer in &self.layers {
            for method in layer.static_methods() {
                if let Some(index) = methods.iter().position(|old| old.name == method.name) {
                    methods[index] = method;
                } else {
                    methods.push(method);
                }
            }
        }
        methods
    }
    fn call_static(&self, name: &str, args: &[&Variant]) -> Option<Variant> {
        self.layers
            .iter()
            .rev()
            .find(|layer| layer.static_methods().iter().any(|item| item.name == name))
            .and_then(|layer| layer.call_static(name, args))
    }
    fn enter_tree(&mut self, owner: &mut Gd<Object>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "enter_tree",
                self.lines[index].get("enter_tree").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.enter_tree(owner);
        }
    }
    fn exit_tree(&mut self, owner: &mut Gd<Object>) {
        for (index, layer) in self.layers.iter_mut().enumerate().rev() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "exit_tree",
                self.lines[index].get("exit_tree").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.exit_tree(owner);
        }
    }
    fn input(&mut self, owner: &mut Gd<Object>, event: Gd<InputEvent>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "input",
                self.lines[index].get("input").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.input(owner, event.clone());
        }
    }
    fn unhandled_input(&mut self, owner: &mut Gd<Object>, event: Gd<InputEvent>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "unhandled_input",
                self.lines[index]
                    .get("unhandled_input")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.unhandled_input(owner, event.clone());
        }
    }
    fn unhandled_key_input(&mut self, owner: &mut Gd<Object>, event: Gd<InputEvent>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "unhandled_key_input",
                self.lines[index]
                    .get("unhandled_key_input")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.unhandled_key_input(owner, event.clone());
        }
    }
    fn gui_input(&mut self, owner: &mut Gd<Object>, event: Gd<InputEvent>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "gui_input",
                self.lines[index].get("gui_input").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.gui_input(owner, event.clone());
        }
    }
    fn notification(&mut self, owner: &mut Gd<Object>, what: i32, reversed: bool) {
        if reversed {
            for (index, layer) in self.layers.iter_mut().enumerate().rev() {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    "notification",
                    self.lines[index].get("notification").copied().unwrap_or(0),
                    layer.as_ref(),
                );
                layer.notification(owner, what, reversed);
            }
        } else {
            for (index, layer) in self.layers.iter_mut().enumerate() {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    "notification",
                    self.lines[index].get("notification").copied().unwrap_or(0),
                    layer.as_ref(),
                );
                layer.notification(owner, what, reversed);
            }
        }
    }

    fn ready(&mut self, owner: &mut Gd<Object>) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "ready",
                self.lines[index].get("ready").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.ready(owner);
        }
    }
    fn process(&mut self, owner: &mut Gd<Object>, delta: f64) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "process",
                self.lines[index].get("process").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.process(owner, delta);
        }
    }
    fn physics_process(&mut self, owner: &mut Gd<Object>, delta: f64) {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "physics_process",
                self.lines[index]
                    .get("physics_process")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.physics_process(owner, delta);
        }
    }
    fn draw(&mut self, owner: &mut Gd<Object>) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "draw",
                self.lines[index].get("draw").copied().unwrap_or(0),
                layer.as_ref(),
            );
            layer.draw(owner);
        }
    }
    fn get_minimum_size(&mut self, owner: &mut Gd<Object>) -> Vector2 {
        self.layers
            .iter_mut()
            .zip(&self.class_caps)
            .enumerate()
            .rev()
            .find(|(_, (_, caps))| caps.get_minimum_size)
            .map(|(index, (layer, _))| {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    "get_minimum_size",
                    self.lines[index]
                        .get("get_minimum_size")
                        .copied()
                        .unwrap_or(0),
                    layer.as_ref(),
                );
                layer.get_minimum_size(owner)
            })
            .unwrap_or_default()
    }
    fn has_point(&mut self, owner: &mut Gd<Object>, point: Vector2) -> bool {
        self.layers
            .iter_mut()
            .zip(&self.class_caps)
            .enumerate()
            .rev()
            .find(|(_, (_, caps))| caps.has_point)
            .map(|(index, (layer, _))| {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    "has_point",
                    self.lines[index].get("has_point").copied().unwrap_or(0),
                    layer.as_ref(),
                );
                layer.has_point(owner, point)
            })
            .unwrap_or_default()
    }
    fn integrate_forces_2d(
        &mut self,
        owner: &mut Gd<Object>,
        state: &mut Gd<godot::classes::PhysicsDirectBodyState2D>,
    ) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "integrate_forces_2d",
                self.lines[index]
                    .get("integrate_forces_2d")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.integrate_forces_2d(owner, state);
        }
    }
    fn integrate_forces_3d(
        &mut self,
        owner: &mut Gd<Object>,
        state: &mut Gd<godot::classes::PhysicsDirectBodyState3D>,
    ) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "integrate_forces_3d",
                self.lines[index]
                    .get("integrate_forces_3d")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.integrate_forces_3d(owner, state);
        }
    }
    fn get_configuration_warnings(&mut self, owner: &mut Gd<Object>) -> PackedStringArray {
        self.layers
            .iter_mut()
            .zip(&self.class_caps)
            .enumerate()
            .rev()
            .find(|(_, (_, caps))| caps.get_configuration_warnings)
            .map(|(index, (layer, _))| {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    "get_configuration_warnings",
                    self.lines[index]
                        .get("get_configuration_warnings")
                        .copied()
                        .unwrap_or(0),
                    layer.as_ref(),
                );
                layer.get_configuration_warnings(owner)
            })
            .unwrap_or_default()
    }
    fn setup_local_to_scene(&mut self, owner: &mut Gd<Object>) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "setup_local_to_scene",
                self.lines[index]
                    .get("setup_local_to_scene")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.setup_local_to_scene(owner);
        }
    }
    fn input_event_2d(
        &mut self,
        owner: &mut Gd<Object>,
        viewport: Gd<godot::classes::Viewport>,
        event: Gd<godot::classes::InputEvent>,
        shape: i32,
    ) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "input_event_2d",
                self.lines[index]
                    .get("input_event_2d")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.input_event_2d(owner, viewport.clone(), event.clone(), shape);
        }
    }
    fn input_event_3d(
        &mut self,
        owner: &mut Gd<Object>,
        camera: Gd<godot::classes::Camera3D>,
        event: Gd<godot::classes::InputEvent>,
        position: Vector3,
        normal: Vector3,
        shape: i32,
    ) -> () {
        for (index, layer) in self.layers.iter_mut().enumerate() {
            let _frame = crate::debug::layer(
                &self.paths[index],
                "input_event_3d",
                self.lines[index]
                    .get("input_event_3d")
                    .copied()
                    .unwrap_or(0),
                layer.as_ref(),
            );
            layer.input_event_3d(
                owner,
                camera.clone(),
                event.clone(),
                position,
                normal,
                shape,
            );
        }
    }
    fn exported_properties(&self) -> Vec<ExportedProperty> {
        let mut result = Vec::new();
        for layer in &self.layers {
            for property in layer.exported_properties() {
                if let Some(position) = result
                    .iter()
                    .position(|item: &ExportedProperty| item.name == property.name)
                {
                    result[position] = property;
                } else {
                    result.push(property);
                }
            }
        }
        result
    }
    fn dynamic_properties(&self) -> Vec<godot::register::info::PropertyInfo> {
        let mut values: Vec<godot::register::info::PropertyInfo> = Vec::new();
        for layer in &self.layers {
            for info in crate::properties::list(layer.as_ref()) {
                if let Some(index) = values
                    .iter()
                    .position(|old| old.property_name == info.property_name)
                {
                    values[index] = info;
                } else {
                    values.push(info);
                }
            }
        }
        values
    }
    fn property_list_revision(&self) -> u64 {
        self.layers.iter().fold(0_u64, |hash, layer| {
            hash.wrapping_mul(31)
                .wrapping_add(layer.property_list_revision())
        })
    }
    fn property_revert(&self, name: &str) -> Option<Variant> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                crate::properties::list(layer.as_ref())
                    .iter()
                    .any(|info| info.property_name.to_string() == name)
            })
            .and_then(|layer| layer.property_revert(name))
    }
    fn validate_property(&self, property: &mut godot::register::info::PropertyInfo) -> bool {
        let mut changed = false;
        for layer in &self.layers {
            changed |= layer.validate_property(property);
        }
        changed
    }
    fn property_info(&self, name: &str) -> Option<godot::register::info::PropertyInfo> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer
                    .exported_properties()
                    .iter()
                    .any(|field| field.name == name)
            })
            .and_then(|layer| layer.property_info(name))
    }
    fn validate_property_value(&self, name: &str, value: &Variant) -> Option<bool> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                crate::properties::list(layer.as_ref())
                    .iter()
                    .any(|p| p.property_name == name)
            })
            .and_then(|layer| layer.validate_property_value(name, value))
    }
    fn method_argument_info(&self, name: &str) -> Option<Vec<godot::register::info::PropertyInfo>> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer
                    .methods()
                    .iter()
                    .chain(layer.static_methods().iter())
                    .any(|m| m.name == name)
                    || (name == "_init" && layer.constructor().name == name)
            })
            .and_then(|layer| layer.method_argument_info(name))
    }
    fn method_return_info(&self, name: &str) -> Option<godot::register::info::PropertyInfo> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer
                    .methods()
                    .iter()
                    .chain(layer.static_methods().iter())
                    .any(|m| m.name == name)
                    || (name == "_init" && layer.constructor().name == name)
            })
            .and_then(|layer| layer.method_return_info(name))
    }
    fn signal_argument_info(&self, name: &str) -> Option<Vec<godot::register::info::PropertyInfo>> {
        self.layers
            .iter()
            .rev()
            .find(|layer| layer.signals().iter().any(|m| m.name == name))
            .and_then(|layer| layer.signal_argument_info(name))
    }
    fn native_virtuals(&self) -> Vec<&'static str> {
        self.layers
            .iter()
            .flat_map(|layer| layer.native_virtuals())
            .collect()
    }
    fn method_return_type(&self, name: &str) -> VariantType {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer.methods().iter().any(|item| item.name == name)
                    || layer.static_methods().iter().any(|item| item.name == name)
                    || (name == "_init" && layer.constructor().name == name)
            })
            .map(|layer| layer.method_return_type(name))
            .unwrap_or_else(|| VariantType::NIL)
    }
    fn method_default_arguments(&self, name: &str) -> Vec<Variant> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer.methods().iter().any(|item| item.name == name)
                    || layer.static_methods().iter().any(|item| item.name == name)
                    || (name == "_init" && layer.constructor().name == name)
            })
            .map(|layer| layer.method_default_arguments(name))
            .unwrap_or_else(|| Vec::new())
    }
    fn signal_argument_types(&self, name: &str) -> Vec<VariantType> {
        self.layers
            .iter()
            .rev()
            .find(|layer| layer.signals().iter().any(|item| item.name == name))
            .map(|layer| layer.signal_argument_types(name))
            .unwrap_or_else(|| Vec::new())
    }
    fn constants(&self) -> godot::builtin::VarDictionary {
        let mut result = godot::builtin::VarDictionary::new();
        for layer in &self.layers {
            for (key, value) in layer.constants().iter_shared() {
                result.set(&key, &value);
            }
        }
        result
    }
    fn rpc_config(&self) -> godot::builtin::VarDictionary {
        let mut result = godot::builtin::VarDictionary::new();
        for layer in &self.layers {
            for (key, value) in layer.rpc_config().iter_shared() {
                result.set(&key, &value);
            }
        }
        result
    }
    fn property_type(&self, name: &str) -> Option<VariantType> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                crate::properties::list(layer.as_ref())
                    .iter()
                    .any(|info| info.property_name.to_string() == name)
            })
            .and_then(|layer| layer.property_type(name))
    }
    fn get_property(&self, name: &str) -> Option<Variant> {
        if let Some(layer) = self.layers.iter().rev().find(|layer| {
            crate::properties::list(layer.as_ref())
                .iter()
                .any(|info| info.property_name.to_string() == name)
        }) {
            return layer.get_property(name);
        }
        self.layers
            .iter()
            .rev()
            .find_map(|layer| layer.get_property(name))
    }
    fn set_property(&mut self, name: &str, value: &Variant) -> bool {
        if let Some(index) = self.layers.iter().rposition(|layer| {
            crate::properties::list(layer.as_ref())
                .iter()
                .any(|info| info.property_name.to_string() == name)
        }) {
            return self.layers[index].set_property(name, value);
        }
        self.layers
            .iter_mut()
            .rev()
            .any(|layer| layer.set_property(name, value))
    }
    fn methods(&self) -> Vec<ScriptMethod> {
        let mut result = Vec::new();
        for layer in &self.layers {
            for method in layer.methods() {
                if let Some(position) = result
                    .iter()
                    .position(|item: &ScriptMethod| item.name == method.name)
                {
                    result[position] = method;
                } else {
                    result.push(method);
                }
            }
        }
        result
    }
    fn method_argument_types(&self, name: &str) -> Vec<VariantType> {
        self.layers
            .iter()
            .rev()
            .find(|layer| {
                layer.methods().iter().any(|item| item.name == name)
                    || layer.static_methods().iter().any(|item| item.name == name)
                    || (name == "_init" && layer.constructor().name == name)
            })
            .map(|layer| layer.method_argument_types(name))
            .unwrap_or_default()
    }
    fn signals(&self) -> Vec<ScriptSignal> {
        let mut result = Vec::new();
        for layer in &self.layers {
            for signal in layer.signals() {
                if let Some(position) = result
                    .iter()
                    .position(|item: &ScriptSignal| item.name == signal.name)
                {
                    result[position] = signal;
                } else {
                    result.push(signal);
                }
            }
        }
        result
    }
    fn is_editor_tool(&self) -> bool {
        self.layers.iter().any(|layer| layer.is_editor_tool())
    }
    fn call_method(
        &mut self,
        owner: &mut Gd<Object>,
        name: &str,
        args: &[&Variant],
    ) -> Option<Variant> {
        self.layers
            .iter_mut()
            .enumerate()
            .rev()
            .find(|(_, layer)| layer.methods().iter().any(|item| item.name == name))
            .and_then(|(index, layer)| {
                let _frame = crate::debug::layer(
                    &self.paths[index],
                    name,
                    self.lines[index]
                        .get(name)
                        .or_else(|| self.lines[index].get("call_method"))
                        .copied()
                        .unwrap_or(0),
                    layer.as_ref(),
                );
                layer.call_method(owner, name, args)
            })
    }
    fn save_state(&self) -> Vec<(String, Variant)> {
        let mut result = Vec::new();
        for (path, layer) in self.paths.iter().zip(&self.layers) {
            for (name, value) in layer.save_state() {
                result.push((format!("{path}#{name}"), value));
            }
        }
        result
    }
    fn restore_state(&mut self, state: &[(String, Variant)]) -> bool {
        let last_path = self.paths.last().cloned();
        self.paths
            .iter()
            .zip(&mut self.layers)
            .all(|(path, layer)| {
                let prefix = format!("{path}#");
                let values = state
                    .iter()
                    .filter_map(|(name, value)| {
                        name.strip_prefix(&prefix)
                            .or_else(|| {
                                (last_path.as_deref() == Some(path.as_str()) && !name.contains('#'))
                                    .then_some(name.as_str())
                            })
                            .map(|name| (name.to_owned(), value.clone()))
                    })
                    .collect::<Vec<_>>();
                layer.restore_state(&values)
            })
    }
}

#[derive(Default)]
pub struct UncompiledScript;

impl RustNodeScript for UncompiledScript {}

mod generated;

pub fn create(path: &str) -> Option<Box<dyn RustNodeScript>> {
    generated::create(&crate::source_identity::compiled_path(path))
}
pub(crate) fn create_embedded(source: &str) -> Option<Box<dyn RustNodeScript>> {
    generated::create_embedded(source)
}
pub(crate) fn compiled_uid_path(uid: &str) -> Option<&'static str> {
    generated::compiled_uid_path(uid)
}

#[cfg(test)]
mod declaration_tests {
    use super::*;

    #[derive(Default)]
    #[allow(dead_code)]
    struct Example {
        count: i64,
    }

    impl RustNodeScript for Example {
        crate::rust_script_properties!(count: i64);
        crate::rust_script_declarations! {
            methods { "double" => ["value"] }
            signals { "changed" => ["count"] }
        }
    }
}

#[cfg(test)]
mod typed_authoring_compile {
    use godot::prelude::*;
    #[derive(Default, crate::RustScriptProperties)]
    struct Example {
        #[export(range = "0,100,1", group = "Movement", category = "Actor")]
        count: i64,
        #[export]
        target: Option<Gd<godot::classes::Node>>,
        #[export]
        items: Array<Gd<godot::classes::Resource>>,
    }
    #[crate::rust_script(fields, tool)]
    impl Example {
        #[func]
        fn add(&mut self, value: i64, #[default(2)] amount: i64) -> i64 {
            self.count += value * amount;
            self.count
        }
        #[func]
        fn describe(value: i64) -> GString {
            format!("{value}").as_str().into()
        }
        #[func]
        fn clear(&mut self) {
            self.count = 0;
        }
        #[func]
        fn owner_name(&self, #[owner] owner: &mut Gd<godot::classes::Node>) -> StringName {
            owner.get_name()
        }
        #[signal]
        fn changed(value: i64) {}
        #[constant]
        const LIMIT: i64 = 100;
        #[constructor]
        fn initialize(&mut self, value: i64) -> Result<(), GString> {
            self.count = value;
            Ok(())
        }
        #[callback]
        fn ready(&mut self, _owner: &mut Gd<godot::classes::Object>) {
            self.count += 1;
        }
    }
}
