#!/usr/bin/env python3
"""Qualify Rust scene import and thumbnail generation in the rendered editor."""
import argparse
import json
from pathlib import Path
import sys

from qualification_common import ADDON, Fixture, write_json, display_args

sys.path.insert(0, str(ADDON/'tools'))
from qualification_display import virtual_display


IMPORTER = r'''// godot-rust-script
// godot-rust-base: EditorSceneFormatImporter
use godot::builtin::VarDictionary;
use godot::classes::{BoxMesh, FileAccess, MeshInstance3D, Node3D, Object};
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _get_extensions(&self) -> PackedStringArray {
        godot_print!("SCENE_NATIVE extensions");
        PackedStringArray::from(&[GString::from("rustsceneproof")][..])
    }

    #[virtual_method]
    fn _import_scene(&mut self, path: GString, flags: i64, options: VarDictionary) -> Option<Gd<Object>> {
        if path != "res://sample.rustsceneproof" || flags == 0 || options.is_empty() ||
            FileAccess::get_file_as_string(&path) != "native scene source" {
            return None;
        }
        let mut root = Node3D::new_alloc();
        root.set_name("RustImported");
        let mut child = MeshInstance3D::new_alloc();
        child.set_mesh(&BoxMesh::new_gd());
        child.set_name("ImportedChild");
        child.set_position(Vector3::new(2.0, 3.0, 4.0));
        root.add_child(&child);
        child.set_owner(&root);
        godot_print!("SCENE_NATIVE import");
        Some(root.upcast())
    }
}
'''

PREVIEW = r'''// godot-rust-script
// godot-rust-base: EditorResourcePreviewGenerator
use godot::builtin::VarDictionary;
use godot::classes::{Image, ImageTexture, Resource, Texture2D, image::Format};
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _handles(&self, name: GString) -> bool {
        if name != "Resource" { return false; }
        godot_print!("SCENE_NATIVE handles");
        true
    }

    #[virtual_method]
    fn _generate(&self, resource: Option<Gd<Resource>>, size: Vector2i, mut metadata: VarDictionary)
        -> Option<Gd<Texture2D>> {
        let resource = resource?;
        if resource.get_meta("rust_thumb").try_to::<i64>().ok()? != 73 || size.x < 8 || size.y < 8 {
            return None;
        }
        let mut image = Image::create_empty(7, 5, false, Format::RGBA8)?;
        image.fill(Color::from_rgba(0.25, 0.5, 0.75, 1.0));
        metadata.set("rust_thumbnail", 73_i64);
        godot_print!("SCENE_NATIVE preview");
        Some(ImageTexture::create_from_image(&image)?.upcast())
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin

var importer
var generator
var result = {}

func _enter_tree():
    run.call_deferred()

func _exit_tree():
    if importer != null:
        remove_scene_format_importer_plugin(importer)
    if generator != null:
        EditorInterface.get_resource_previewer().remove_preview_generator(generator)

func preview_ready(path, preview, thumbnail, userdata):
    result = {"path": path, "image": preview.get_image() if preview != null else null, "token": userdata}

func run():
    var fs = EditorInterface.get_resource_filesystem()
    for step in range(20):
        await get_tree().process_frame
    while fs.is_scanning():
        await get_tree().process_frame
    importer = load("res://scene_importer.rs").instantiate([])
    generator = load("res://preview_generator.rs").instantiate([])
    if importer == null or generator == null:
        push_error("Rust editor resource callbacks could not be instantiated")
        get_tree().quit(1)
        return
    add_scene_format_importer_plugin(importer, true)
    var path = "res://sample.rustsceneproof"
    FileAccess.open(path, FileAccess.WRITE).store_string("native scene source")
    fs.update_file(path)
    fs.reimport_files(PackedStringArray([path]))
    var config = ConfigFile.new()
    var scene_ok = config.load(path + ".import") == OK and config.get_value("remap", "type", "") == "PackedScene"
    var imported_node_ok = false
    if scene_ok:
        var imported = load(path).instantiate()
        var child = imported.get_node_or_null("ImportedChild")
        imported_node_ok = imported.name == "RustImported" and child is Node3D and child.position == Vector3(2, 3, 4)
        imported.free()
    remove_scene_format_importer_plugin(importer)
    importer = null

    var previews = EditorInterface.get_resource_previewer()
    previews.add_preview_generator(generator)
    var resource = Resource.new()
    resource.set_meta("rust_thumb", 73)
    previews.queue_edited_resource_preview(resource, self, "preview_ready", "fixture-token")
    var deadline = Time.get_ticks_msec() + 2000
    while result.is_empty() and Time.get_ticks_msec() < deadline:
        await get_tree().process_frame
    var preview_ok = false
    if not result.is_empty():
        var image = result.image
        preview_ok = result.token == "fixture-token" and image != null and image.get_size() == Vector2i(7, 5) and             image.get_pixel(3, 2).is_equal_approx(Color8(63, 127, 191, 255))
    print("SCENE_EDITOR_PROBE " + JSON.stringify({
        "native-importer-selects-custom-file": scene_ok,
        "native-packed-scene-keeps-rust-node": imported_node_ok,
        "native-preview-publishes-rust-image": preview_ok,
    }))
    previews.remove_preview_generator(generator)
    generator = null
    get_tree().quit(0)
'''

HOOKS = {
    'EditorSceneFormatImporter._get_extensions': ('extensions', 'native-importer-selects-custom-file'),
    'EditorSceneFormatImporter._import_scene': ('import', 'native-packed-scene-keeps-rust-node'),
    'EditorResourcePreviewGenerator._handles': ('handles', 'native-preview-publishes-rust-image'),
    'EditorResourcePreviewGenerator._generate': ('preview', 'native-preview-publishes-rust-image'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--xvfb')
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    fixture.config += '\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
    fixture.write('project.godot', fixture.config)
    fixture.write('scene_importer.rs', IMPORTER)
    fixture.write('preview_generator.rs', PREVIEW)
    fixture.build()
    fixture.editor_probe(EDITOR)
    with virtual_display(fixture.root, arguments.xvfb) as display:
        env = {**fixture.env, 'DISPLAY':display, 'LIBGL_ALWAYS_SOFTWARE':'1'}
        output = fixture.run('editor', [fixture.godot, *display_args(), '--rendering-method',
                                       'gl_compatibility', '--audio-driver', 'Dummy', '--editor',
                                       '--path', str(fixture.project)], timeout=85, env=env)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    checks = json.loads(next(line.removeprefix('SCENE_EDITOR_PROBE ') for line in output.splitlines()
                               if line.startswith('SCENE_EDITOR_PROBE ')))
    assertions = []
    for contract, (observation, check) in HOOKS.items():
        count = output.splitlines().count('SCENE_NATIVE ' + observation)
        if count and checks.get(check):
            assertions.append({'id': contract, 'status': 'pass', 'delivery': 'engine',
                               'checks': [check], 'observed_calls': count})
        else:
            raise RuntimeError(f'Native scene editor proof missing {contract}: {checks}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': checks,
                                           'contract_assertions': assertions})
    print('Native scene import and preview contracts observed:', len(assertions), checks)


if __name__ == '__main__':
    main()
