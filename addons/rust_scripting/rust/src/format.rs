use std::collections::BTreeSet;
use std::sync::Mutex;

use godot::classes::{
    Engine, FileAccess, IResourceFormatLoader, IResourceFormatSaver, IScriptExtension, Resource,
    ResourceFormatLoader, ResourceFormatSaver,
};
use godot::global::Error;
use godot::prelude::*;

use crate::{editor, script::RustScript};

// Godot can load source resources on a ResourceLoader worker. Record only
// paths here; reload still resolves and mutates the live script on main.
static LOADED_PATHS: Mutex<BTreeSet<String>> = Mutex::new(BTreeSet::new());

pub(crate) fn loaded_paths() -> Vec<String> {
    LOADED_PATHS
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
        .iter()
        .cloned()
        .collect()
}

pub(crate) fn resource_moved(old: &str, new: &str, marked: bool) {
    let mut paths = LOADED_PATHS
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    paths.remove(old);
    if marked {
        paths.insert(new.to_owned());
    }
}

#[derive(GodotClass)]
#[class(base = ResourceFormatLoader, tool, init)]
pub struct RustSourceLoader {
    base: Base<ResourceFormatLoader>,
}

#[godot_api]
impl IResourceFormatLoader for RustSourceLoader {
    fn get_recognized_extensions(&self) -> PackedStringArray {
        packed_rs()
    }
    fn handles_type(&self, type_: StringName) -> bool {
        type_ == "Script" || type_ == "RustScript"
    }
    fn recognize_path(&self, path: GString, _type: StringName) -> bool {
        is_rust_file(&path) && (Engine::singleton().is_editor_hint() || is_marked_script(&path))
    }
    fn get_resource_type(&self, path: GString) -> GString {
        if !is_rust_file(&path) {
            GString::new()
        } else if is_marked_script(&path) {
            "RustScript".into()
        } else {
            // Godot's FileSystem dock uses this pseudo-type for editable plain text.
            // recognize_path() still rejects this file as a Script resource.
            "TextFile".into()
        }
    }
    fn get_resource_uid(&self, path: GString) -> i64 {
        if is_marked_script(&path) {
            crate::source_identity::uid(&path)
        } else {
            -1
        }
    }
    fn load(
        &self,
        path: GString,
        _original_path: GString,
        _use_sub_threads: bool,
        _cache_mode: i32,
    ) -> Variant {
        // Native preview workers may create this source-only Script resource.
        // RustScript blocks behavior factories and instance creation off-main;
        // no Rc behavior, owner or user callback is materialized by this loader.
        if !is_rust_file(&path) {
            return Variant::nil();
        }
        let code = FileAccess::get_file_as_string(&path);
        let marked = has_marker(&code);
        if !marked && !Engine::singleton().is_editor_hint() {
            return Variant::nil();
        }
        // Godot routes every extension registered by a ScriptLanguage through
        // ScriptEditor::open_file. An unmarked .rs still needs an editor resource
        // to open there, but RustScript keeps it invalid and non-instantiable.
        let mut script = RustScript::with_source(code);
        script.set_path(&path);
        if marked {
            let loaded_path = path.to_string();
            LOADED_PATHS
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner)
                .insert(loaded_path);
        }
        script.to_variant()
    }
}

#[derive(GodotClass)]
#[class(base = ResourceFormatSaver, tool, init)]
pub struct RustSourceSaver {
    base: Base<ResourceFormatSaver>,
}

#[godot_api]
impl IResourceFormatSaver for RustSourceSaver {
    fn recognize(&self, resource: Option<Gd<Resource>>) -> bool {
        resource.is_some_and(|value| value.try_cast::<RustScript>().is_ok())
    }
    fn get_recognized_extensions(&self, resource: Option<Gd<Resource>>) -> PackedStringArray {
        if self.recognize(resource) {
            packed_rs()
        } else {
            PackedStringArray::new()
        }
    }
    fn set_uid(&mut self, path: GString, uid: i64) -> Error {
        if !is_marked_script(&path) {
            return Error::ERR_UNAVAILABLE;
        }
        crate::source_identity::set_uid(&path, uid)
    }
    fn recognize_path(&self, resource: Option<Gd<Resource>>, path: GString) -> bool {
        path.to_string().ends_with(".rs") && self.recognize(resource)
    }
    fn save(&mut self, resource: Option<Gd<Resource>>, path: GString, _flags: u32) -> Error {
        let Some(resource) = resource.and_then(|value| value.try_cast::<RustScript>().ok()) else {
            return Error::ERR_INVALID_PARAMETER;
        };
        let source = resource.bind().get_source_code();
        let result = crate::source_identity::save_source(&path, &source);
        if result != Error::OK {
            return result;
        }
        if has_marker(&source) {
            crate::source_identity::ensure_uid(&path)
        } else {
            Error::OK
        }
    }
}

pub(crate) fn packed_rs() -> PackedStringArray {
    let mut values = PackedStringArray::new();
    values.push("rs");
    values
}

fn is_marked_script(path: &GString) -> bool {
    is_rust_file(path) && has_marker(&FileAccess::get_file_as_string(path))
}

fn is_rust_file(path: &GString) -> bool {
    path.to_string().ends_with(".rs") && FileAccess::file_exists(path)
}

fn has_marker(source: &GString) -> bool {
    editor::has_script_marker(&source.to_string())
}
