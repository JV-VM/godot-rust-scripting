#!/usr/bin/env python3
"""Trace Rust export platform callbacks through the native Project Export dialog."""
import argparse
import json
from pathlib import Path

from qualification_common import Fixture, write_json


SOURCE = r'''// godot-rust-script
// godot-rust-base: EditorExportPlatformExtension
use godot::classes::{EditorExportPreset, FileAccess, Texture2D, file_access::ModeFlags};
use godot::global::Error;
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] logo: Option<Gd<Texture2D>>,
    #[export] valid_project: bool,
    #[export] valid_export: bool,
}

#[crate::rust_script(fields,tool)]
impl Script {
    #[virtual_method]
    fn _get_name(&self) -> GString { "Rust Callback Platform".into() }

    #[virtual_method]
    fn _get_os_name(&self) -> GString { "RustProofOS".into() }

    #[virtual_method]
    fn _get_logo(&self) -> Option<Gd<Texture2D>> { self.logo.clone() }

    #[virtual_method]
    fn _get_platform_features(&self) -> PackedStringArray {
        PackedStringArray::from(&[GString::from("rust-proof-platform")][..])
    }

    #[virtual_method]
    fn _get_preset_features(&self, preset: Option<Gd<EditorExportPreset>>) -> PackedStringArray {
        let name = preset.map(|preset| preset.get_preset_name()).unwrap_or_default();
        if name == "RustCallbacks" {
            return PackedStringArray::from(&[GString::from("rust-proof-preset")][..]);
        }
        PackedStringArray::new()
    }

    #[virtual_method]
    fn _has_valid_export_configuration(&self, preset: Option<Gd<EditorExportPreset>>, _debug: bool) -> bool {
        self.valid_export && preset.is_some_and(|preset| preset.get_preset_name() == "RustCallbacks")
    }

    #[virtual_method]
    fn _has_valid_project_configuration(&self, preset: Option<Gd<EditorExportPreset>>) -> bool {
        self.valid_project && preset.is_some_and(|preset| preset.get_preset_name() == "RustCallbacks")
    }

    #[virtual_method]
    fn _get_binary_extensions(&self, preset: Option<Gd<EditorExportPreset>>) -> PackedStringArray {
        if preset.is_some_and(|preset| preset.get_preset_name() == "RustCallbacks") {
            return PackedStringArray::from(&[GString::from("rsproof")][..]);
        }
        PackedStringArray::new()
    }

    #[virtual_method]
    fn _export_project(&mut self, preset: Option<Gd<EditorExportPreset>>, debug: bool, path: GString, flags: i64) -> i64 {
        if !debug || flags != 0 || !preset.is_some_and(|preset| preset.get_preset_name() == "RustCallbacks") ||
            !path.to_string().ends_with("/output.rsproof") {
            return Error::ERR_INVALID_PARAMETER.ord().into();
        }
        let Some(mut file) = FileAccess::open(&path, ModeFlags::WRITE) else { return Error::ERR_CANT_OPEN.ord().into(); };
        file.store_string("preset=RustCallbacks\ndebug=true\nflags=0\n");
        Error::OK.ord().into()
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin
var platform
func _enter_tree():
    platform = load("res://callback_platform.rs").instantiate([])
    if platform == null:
        push_error("Rust export platform could not be created")
        get_tree().quit(1)
        return
    var image = Image.create_empty(7, 5, false, Image.FORMAT_RGBA8)
    image.fill(Color(0.25, 0.5, 0.75))
    platform.logo = ImageTexture.create_from_image(image)
    platform.valid_export = true
    platform.valid_project = true
    add_export_platform(platform)
    run.call_deferred()

func _exit_tree():
    if platform != null:
        remove_export_platform(platform)

func require(condition, reason):
    if condition:
        return true
    push_error(reason)
    get_tree().quit(1)
    return false

func nodes(node):
    var all = [node]
    for child in node.get_children(true):
        all.append_array(nodes(child))
    return all

func open_export_dialog():
    for node in nodes(get_tree().root):
        if node is PopupMenu:
            for index in node.item_count:
                if node.get_item_text(index) in ["Export...", "Export…"]:
                    node.id_pressed.emit(node.get_item_id(index))
                    return true
    return false

func run():
    for step in range(30):
        await get_tree().process_frame
    if not require(open_export_dialog(), "Could not open the native Project Export menu"):
        return
    await get_tree().process_frame
    var dialog
    for node in nodes(get_tree().root):
        if node.get_class() == "ProjectExportDialog":
            dialog = node
    if not require(dialog != null and dialog.visible, "Native Project Export dialog did not open"):
        return
    var presets: ItemList
    var selected = -1
    var export_button: Button
    var feature_list: RichTextLabel
    for node in nodes(dialog):
        if node is ItemList:
            for index in node.item_count:
                if node.get_item_text(index).begins_with("RustCallbacks"):
                    presets = node
                    selected = index
        elif node is Button and node.text in ["Export Project...", "Export Project…"]:
            export_button = node
        elif node is RichTextLabel and node.get_parsed_text().contains("rust-proof-platform"):
            feature_list = node
    if not require(selected >= 0 and export_button != null, "The named Rust platform did not load its preset"):
        return
    presets.select(selected)
    presets.item_selected.emit(selected)
    if feature_list == null:
        for node in nodes(dialog):
            if node is RichTextLabel and node.get_parsed_text().contains("rust-proof-platform"):
                feature_list = node
    var checks = {
        "platform-name-selects-preset": dialog.get_current_preset().get_preset_name() == "RustCallbacks",
        "logo-reaches-native-preset-list": presets.get_item_icon(selected) == platform.logo,
        "public-os-name-uses-native-virtual": platform.get_os_name() == "RustProofOS",
        "platform-feature-visible": feature_list != null and feature_list.get_parsed_text().contains("rust-proof-platform"),
        "preset-feature-visible": feature_list != null and feature_list.get_parsed_text().contains("rust-proof-preset"),
    }
    platform.valid_project = false
    presets.item_selected.emit(selected)
    checks["project-config-can-disable-export"] = export_button.disabled
    platform.valid_project = true
    platform.valid_export = false
    presets.item_selected.emit(selected)
    checks["export-config-can-disable-export"] = export_button.disabled
    platform.valid_export = true
    presets.item_selected.emit(selected)
    if not require(not export_button.disabled, "The platform could not enable export after corrections"):
        return
    export_button.pressed.emit()
    var file_dialog
    for node in nodes(dialog):
        if node is EditorFileDialog and node.visible:
            file_dialog = node
    if not require(file_dialog != null, "Native save dialog did not open"):
        return
    checks["extension-reaches-native-save-dialog"] = file_dialog.current_file.ends_with(".rsproof") and         Array(file_dialog.filters).any(func(value): return value.begins_with("*.rsproof"))
    file_dialog.hide()
    var path = OS.get_environment("RUST_PLATFORM_PROOF")
    file_dialog.file_selected.emit(path)
    checks["native-export-writes-exact-arguments"] = FileAccess.get_file_as_string(path) ==         "preset=RustCallbacks\ndebug=true\nflags=0\n"
    for node in nodes(dialog):
        if node is AcceptDialog and node.visible:
            node.hide()
    dialog.hide()
    remove_export_platform(platform)
    platform = null
    for step in range(10):
        await get_tree().process_frame
    print("EXPORT_PLATFORM_PROBE " + JSON.stringify(checks))
    get_tree().quit(0 if checks.values().all(func(value): return value) else 1)
'''

CHECKS = {
    '_get_name': 'platform-name-selects-preset',
    '_get_os_name': 'public-os-name-uses-native-virtual',
    '_get_logo': 'logo-reaches-native-preset-list',
    '_get_platform_features': 'platform-feature-visible',
    '_get_preset_features': 'preset-feature-visible',
    '_has_valid_export_configuration': 'export-config-can-disable-export',
    '_has_valid_project_configuration': 'project-config-can-disable-export',
    '_get_binary_extensions': 'extension-reaches-native-save-dialog',
    '_export_project': 'native-export-writes-exact-arguments',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    fixture.write('callback_platform.rs', SOURCE)
    fixture.write('main.tscn', '[gd_scene format=3]\n[node name="Main" type="Node"]\n')
    fixture.config += 'run/main_scene="res://main.tscn"\n'
    fixture.write('project.godot', fixture.config)
    fixture.write('export_presets.cfg', '[preset.0]\nname="RustCallbacks"\nplatform="Rust Callback Platform"\n'
                  'runnable=false\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
                  '[preset.0.options]\nfixture=true\n')
    fixture.build()
    fixture.editor_probe(EDITOR)
    project = fixture.project/"project.godot"
    project.write_text(project.read_text(encoding='utf-8').replace('"res://addons/rust_scripting/plugin.cfg", ', ''), encoding='utf-8')
    output = fixture.run('export-platform', [fixture.godot, '--headless', '--language', 'en', '--editor',
                                            '--path', str(fixture.project)], timeout=90,
                         env={**fixture.env, 'RUST_PLATFORM_PROOF': str(fixture.root/'output.rsproof')})
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    observed = json.loads(next(line.removeprefix('EXPORT_PLATFORM_PROBE ') for line in output.splitlines()
                               if line.startswith('EXPORT_PLATFORM_PROBE ')))
    if not all(observed.get(check) for check in CHECKS.values()):
        raise RuntimeError(f'Native export platform check failed: {observed}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': observed,
        'contract_assertions': [{'id': 'EditorExportPlatformExtension.' + hook, 'status': 'pass',
                                 'delivery': 'engine', 'checks': [check]} for hook, check in CHECKS.items()]})
    print('Native export platform contracts observed:', len(CHECKS))


if __name__ == '__main__':
    main()
