#!/usr/bin/env python3
"""Check Rust customization callbacks in Godot's pack exporter."""
import argparse
import json
from pathlib import Path

from qualification_common import HOST_EXPORT, Fixture, write_json


SOURCE = r'''// godot-rust-script
// godot-rust-base: EditorExportPlugin
use godot::classes::{EditorExportPlatform, Gradient, Node, Resource};
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _get_name(&self) -> GString {
        godot_print!("EXPORT_CUSTOMIZATION name RustContractCustomization");
        "RustContractCustomization".into()
    }

    #[virtual_method]
    fn _begin_customize_resources(&self, platform: Option<Gd<EditorExportPlatform>>,
                                  features: PackedStringArray) -> bool {
        platform.is_some() && features.as_slice().iter().any(|value| *value == "HOST_FEATURE")
    }

    #[virtual_method]
    fn _begin_customize_scenes(&self, platform: Option<Gd<EditorExportPlatform>>,
                               features: PackedStringArray) -> bool {
        self._begin_customize_resources(platform, features)
    }

    #[virtual_method]
    fn _get_customization_configuration_hash(&self) -> i64 {
        let hash = std::env::var("RUST_EXPORT_FIXTURE_HASH").unwrap().parse().unwrap();
        godot_print!("EXPORT_CUSTOMIZATION hash {hash}");
        hash
    }

    #[virtual_method]
    fn _customize_resource(&mut self, resource: Option<Gd<Resource>>, path: GString) -> Option<Gd<Resource>> {
        if path != "res://custom_gradient.tres" { return None; }
        let mut gradient = resource?.try_cast::<Gradient>().ok()?;
        let color = gradient.get_color(0);
        if color != Color::from_rgba(0.125, 0.25, 0.375, 1.0) { return None; }
        let green = if std::env::var("RUST_EXPORT_FIXTURE_HASH").unwrap() == "401" { 0.5 } else { 0.75 };
        gradient.set_color(0, Color::from_rgba(0.625, green, 0.875, 1.0));
        Some(gradient.upcast())
    }

    #[virtual_method]
    fn _customize_scene(&mut self, scene: Option<Gd<Node>>, path: GString) -> Option<Gd<Node>> {
        if path != "res://custom_scene.tscn" { return None; }
        let mut scene = scene?;
        if scene.get_name() != "BeforeRust" { return None; }
        scene.set_name("AfterRust");
        scene.set_meta("rust_customized", &73_i64.to_variant());
        Some(scene)
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin
var exporter
func _enter_tree():
    exporter = load("res://customizer.rs").instantiate([])
    if exporter == null:
        push_error("Rust export customizer could not be created")
        return
    add_export_plugin(exporter)
func _exit_tree():
    if exporter != null:
        remove_export_plugin(exporter)
'''

RUNTIME = r'''extends SceneTree
func _initialize():
    var gradient = load("res://custom_gradient.tres")
    var scene = load("res://custom_scene.tscn").instantiate()
    var expected_green = float(OS.get_environment("RUST_EXPORT_FIXTURE_GREEN"))
    if not gradient.get_color(0).is_equal_approx(Color(0.625, expected_green, 0.875)) or             scene.name != "AfterRust" or scene.get_meta("rust_customized", null) != 73:
        push_error("Native PCK did not contain the customized Gradient and node")
        scene.free()
        quit(1)
        return
    scene.free()
    print("CUSTOMIZED_PCK_PASS")
    quit(0)
'''

CHECKS = {
    'EditorExportPlugin._get_name': 'native-editor-requested-name',
    'EditorExportPlugin._customize_resource': 'exported-gradient-reflects-rust-resource',
    'EditorExportPlugin._customize_scene': 'exported-scene-reflects-rust-node',
    'EditorExportPlugin._get_customization_configuration_hash': 'changed-native-hash-regenerates-customized-pack',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    platform_name, _, _, feature = HOST_EXPORT
    fixture.write('customizer.rs', SOURCE.replace('HOST_FEATURE', feature))
    fixture.write('custom_gradient.tres', '[gd_resource type="Gradient" format=3]\n[resource]\n'
                  'colors = PackedColorArray(0.125, 0.25, 0.375, 1, 1, 1, 1, 1)\n')
    fixture.write('custom_scene.tscn', '[gd_scene format=3]\n[node name="BeforeRust" type="Node"]\n')
    fixture.write('verify.gd', RUNTIME)
    fixture.write('main.tscn', '[gd_scene format=3]\n[node name="Main" type="Node"]\n')
    fixture.config += 'run/main_scene="res://main.tscn"\n'
    fixture.write('project.godot', fixture.config)
    fixture.write('export_presets.cfg', '[preset.0]\nname="Desktop"\nplatform=' + json.dumps(platform_name) + '\nrunnable=true\n'
                  'export_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
                  '[preset.0.options]\nbinary_format/architecture="x86_64"\n')
    fixture.build()
    fixture.editor_probe(EDITOR)
    for revision, green in [('401', '0.5'), ('905', '0.75')]:
        package = fixture.root/f'customized-{revision}.pck'
        log = fixture.run(f'pack-{revision}', [fixture.godot, '--headless', '--path', str(fixture.project),
                                              '--export-pack', 'Desktop', str(package)],
                          env={**fixture.env, 'RUST_EXPORT_FIXTURE_HASH': revision}, timeout=90)
        if f'EXPORT_CUSTOMIZATION hash {revision}' not in log or (
                'EXPORT_CUSTOMIZATION name RustContractCustomization' not in log):
            raise RuntimeError(log[-6000:])
        if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in log.splitlines()):
            raise RuntimeError(log[-6000:])
        runtime = fixture.run(f'run-{revision}', [fixture.godot, '--headless', '--path', str(fixture.root),
                                                '--main-pack', str(package), '--script', 'res://verify.gd'],
                              env={**fixture.env, 'RUST_EXPORT_FIXTURE_GREEN': green}, timeout=30)
        if 'CUSTOMIZED_PCK_PASS' not in runtime:
            raise RuntimeError(runtime[-6000:])
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': list(CHECKS.values()),
        'contract_assertions': [{'id': contract, 'status': 'pass', 'delivery': 'engine', 'checks': [check]}
                                for contract, check in CHECKS.items()]})
    print('Native export customization contracts observed:', len(CHECKS))


if __name__ == '__main__':
    main()
