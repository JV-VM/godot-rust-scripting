use std::cell::RefCell;
use std::collections::BTreeSet;

use godot::classes::{
    Engine, FileAccess, IResourceFormatLoader, IResourceFormatSaver, IScriptExtension, Resource,
    ResourceFormatLoader, ResourceFormatSaver,
};
use godot::global::Error;
use godot::prelude::*;

use crate::{editor, script::RustScript};

thread_local! {
    static LOADED_PATHS: RefCell<BTreeSet<String>> = RefCell::new(BTreeSet::new());
}

pub(crate) fn loaded_paths() -> Vec<String> {
    LOADED_PATHS.with(|paths| paths.borrow().iter().cloned().collect())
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
        is_rust_file(&path)
            && (Engine::singleton().is_editor_hint() || is_marked_script(&path))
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
    fn load(
        &self,
        path: GString,
        _original_path: GString,
        _use_sub_threads: bool,
        _cache_mode: i32,
    ) -> Variant {
        if !is_rust_file(&path) {
            return Variant::nil();
        }
        let code = FileAccess::get_file_as_string(&path);
        if !has_marker(&code) && !Engine::singleton().is_editor_hint() {
            return Variant::nil();
        }
        // Godot routes every extension registered by a ScriptLanguage through
        // ScriptEditor::open_file. An unmarked .rs still needs an editor resource
        // to open there, but RustScript keeps it invalid and non-instantiable.
        let mut script = RustScript::with_source(code);
        script.set_path(&path);
        if is_marked_script(&path) {
            LOADED_PATHS.with(|paths| {
                paths.borrow_mut().insert(path.to_string());
            });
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
    fn save(&mut self, resource: Option<Gd<Resource>>, path: GString, _flags: u32) -> Error {
        let Some(resource) = resource.and_then(|value| value.try_cast::<RustScript>().ok()) else {
            return Error::ERR_INVALID_PARAMETER;
        };
        let Some(mut file) = FileAccess::open(&path, godot::classes::file_access::ModeFlags::WRITE)
        else {
            return FileAccess::get_open_error();
        };
        file.store_string(&resource.bind().get_source_code());
        Error::OK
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
