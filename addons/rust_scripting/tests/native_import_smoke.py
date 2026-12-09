#!/usr/bin/env python3
"""Drive Rust EditorImportPlugin virtuals using the real editor import pipeline."""
import argparse
import json
from pathlib import Path

from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
// godot-rust-base: EditorImportPlugin
use godot::builtin::VarDictionary;
use godot::classes::{FileAccess, Gradient, ResourceSaver};
use godot::global::Error;
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] seen: PackedStringArray,
}

#[crate::rust_script(fields,tool)]
impl Script {
    #[virtual_method]
    fn _get_importer_name(&mut self) -> GString {
        self.seen.push("importer-name");
        "rust.contract-import".into()
    }

    #[virtual_method]
    fn _get_visible_name(&mut self) -> GString {
        self.seen.push("visible-name");
        "Rust Contract Gradient".into()
    }

    #[virtual_method]
    fn _get_preset_count(&self) -> i64 { 1 }

    #[virtual_method]
    fn _get_preset_name(&mut self, index: i64) -> GString {
        if index == 0 { self.seen.push("preset-index-zero"); }
        "Rust Gradient Preset".into()
    }

    #[virtual_method]
    fn _get_recognized_extensions(&mut self) -> PackedStringArray {
        self.seen.push("recognized-extension");
        PackedStringArray::from(&[GString::from("rustproofgradient")][..])
    }

    #[virtual_method]
    fn _get_import_options(&mut self, path: GString, preset: i64) -> Array<VarDictionary> {
        if path == "res://sample.rustproofgradient" && [0, -1].contains(&preset) {
            self.seen.push("import-options-path-and-index");
        }
        let mut option = VarDictionary::new();
        option.set("name", "blue");
        option.set("default_value", 0.25_f64);
        Array::from(&[option][..])
    }

    #[virtual_method]
    fn _get_save_extension(&mut self) -> GString {
        self.seen.push("save-extension");
        "res".into()
    }

    #[virtual_method]
    fn _get_resource_type(&mut self) -> GString {
        self.seen.push("resource-type");
        "Gradient".into()
    }

    #[virtual_method]
    fn _can_import_threaded(&self) -> bool { false }

    #[virtual_method]
    fn _import(&mut self, source_file: GString, save_path: GString, options: VarDictionary,
               _platform_variants: Array<GString>, _gen_files: Array<GString>) -> i64 {
        if source_file != "res://sample.rustproofgradient" || !save_path.to_string().starts_with("res://.godot/imported/") {
            return Error::ERR_INVALID_PARAMETER.ord().into();
        }
        let value = FileAccess::get_file_as_string(&source_file).to_string();
        let Some(blue) = options.get("blue").and_then(|v| v.try_to::<f64>().ok()) else {
            return Error::ERR_INVALID_DATA.ord().into();
        };
        if value.trim() != "native rust fixture" {
            return Error::ERR_INVALID_DATA.ord().into();
        }
        self.seen.push("import-arrived-with-path-and-options");
        let mut gradient = Gradient::new_gd();
        gradient.set_color(0, Color::from_rgba(0.75, 0.5, blue as f32, 1.0));
        ResourceSaver::singleton().save_ex(&gradient)
            .path(&GString::from(&format!("{save_path}.res"))).done().ord().into()
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin

var importer

func _enter_tree():
    run.call_deferred()

func run():
    var fs = EditorInterface.get_resource_filesystem()
    for step in range(12):
        await get_tree().process_frame
    while fs.is_scanning():
        await get_tree().process_frame
    var script = load("res://fixture_importer.rs")
    importer = script.instantiate([])
    if importer == null:
        push_error("Could not create native Rust importer: " + str(script.native_contract_errors()))
        get_tree().quit(1)
        return
    add_import_plugin(importer, true)
    var file = FileAccess.open("res://sample.rustproofgradient", FileAccess.WRITE)
    file.store_string("native rust fixture")
    file.close()
    fs.update_file("res://sample.rustproofgradient")
    fs.reimport_files(PackedStringArray(["res://sample.rustproofgradient"]))
    var config = ConfigFile.new()
    if config.load("res://sample.rustproofgradient.import") != OK:
        push_error("The native editor did not import the fixture")
        get_tree().quit(1)
        return
    var gradient = load("res://sample.rustproofgradient")
    var artifact = config.get_value("remap", "path", "")
    if not gradient is Gradient or not gradient.get_color(0).is_equal_approx(Color(0.75, 0.5, 0.25)):
        push_error("Native imported Gradient did not have the authored value")
        get_tree().quit(1)
        return
    var semantic = {
        "selected-rust-importer": config.get_value("remap", "importer", "") == "rust.contract-import",
        "advertised-resource-type": config.get_value("remap", "type", "") == "Gradient",
        "saved-native-res": artifact.ends_with(".res") and FileAccess.file_exists(artifact),
        "imported-option-default": is_equal_approx(float(config.get_value("params", "blue", -1.0)), 0.25),
        "renderable-gradient-values": true,
    }
    EditorInterface.get_file_system_dock().navigate_to_path("res://sample.rustproofgradient")
    for step in range(24):
        await get_tree().process_frame
    var menu_labels: Array[String] = []
    for item in get_tree().root.find_children("*", "OptionButton", true, false):
        for index in item.item_count:
            menu_labels.append(item.get_item_text(index))
    for item in get_tree().root.find_children("*", "MenuButton", true, false):
        var menu = item.get_popup()
        for index in menu.item_count:
            menu_labels.append(menu.get_item_text(index))
    semantic["visible-native-importer"] = menu_labels.has("Rust Contract Gradient")
    semantic["visible-native-preset"] = menu_labels.has("Rust Gradient Preset")
    print("IMPORT_PROBE " + JSON.stringify({"hooks": Array(importer.get("seen")), "outputs": semantic}))
    remove_import_plugin(importer)
    importer = null
    for step in range(3):
        await get_tree().process_frame
    while fs.is_scanning():
        await get_tree().process_frame
    get_tree().quit(0)
'''


HOOKS = {
    '_get_importer_name': ('importer-name', 'selected-rust-importer'),
    '_get_visible_name': ('visible-name', 'visible-native-importer'),
    '_get_preset_name': ('preset-index-zero', 'visible-native-preset'),
    '_get_recognized_extensions': ('recognized-extension', 'selected-rust-importer'),
    '_get_import_options': ('import-options-path-and-index', 'imported-option-default'),
    '_get_save_extension': ('save-extension', 'saved-native-res'),
    '_get_resource_type': ('resource-type', 'advertised-resource-type'),
    '_import': ('import-arrived-with-path-and-options', 'renderable-gradient-values'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    fixture.write('fixture_importer.rs', SOURCE)
    fixture.build()
    fixture.editor_probe(EDITOR)
    log = fixture.run('editor', [fixture.godot, '--headless', '--editor', '--path', str(fixture.project)],
                      timeout=100)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in log.splitlines()):
        raise RuntimeError(log[-7000:])
    observations = json.loads(next(line.removeprefix('IMPORT_PROBE ') for line in log.splitlines()
                                   if line.startswith('IMPORT_PROBE ')))
    checks = [f'import:{label}' for label, okay in observations['outputs'].items() if okay]
    assertions = []
    for virtual, (observed, output) in HOOKS.items():
        count = observations['hooks'].count(observed)
        if not count or not observations['outputs'].get(output):
            raise RuntimeError(f'Native editor did not verify {virtual}: {observations}')
        assertions.append({'id': 'EditorImportPlugin.' + virtual, 'status': 'pass', 'delivery': 'engine',
                           'checks': [f'import:{output}'], 'observed_calls': count})
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
                                           'checks': checks, 'contract_assertions': assertions,
                                           'observations': observations})
    print(len(assertions), 'native import contracts observed')


if __name__ == '__main__':
    main()
