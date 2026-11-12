//! Synchronize editor documentation before short headless editor sessions exit.
//! Godot 4.7.2 can otherwise dispatch extension-doc work after DocTools cleanup.
use godot::classes::{DisplayServer, EditorInterface, EditorPlugin, IEditorPlugin};
use godot::prelude::*;

#[derive(GodotClass)]
#[class(tool, init, base=EditorPlugin)]
struct RustEditorStartup {
    base: Base<EditorPlugin>,
}

#[godot_api]
impl IEditorPlugin for RustEditorStartup {
    fn enter_tree(&mut self) {
        if DisplayServer::singleton().get_name() != "headless" {
            return;
        }
        // goto_help uses EditorHelp's documented editor API, joining its doc
        // worker before returning. No UI state is touched in interactive runs.
        EditorInterface::singleton()
            .get_script_editor()
            .expect("editor script workspace")
            .goto_help("class_name:RustScript");
        godot_print!("Rust headless documentation barrier: ready");
    }
}
