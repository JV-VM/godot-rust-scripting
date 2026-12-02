#!/usr/bin/env python3
"""Drive Material virtuals through the shader inspector and drawable texture."""
import argparse
import json
from pathlib import Path
import sys

from qualification_common import ADDON, Fixture, write_json

sys.path.insert(0, str(ADDON/'tools'))
from qualification_display import virtual_display


SOURCE = r'''// godot-rust-script
// godot-rust-base: Material
use godot::prelude::*;

#[derive(Default)]
pub struct Script { shader: Option<Rid>, material: Option<Rid>, mode: i64 }

#[crate::rust_script]
impl Script {
    #[func]
    fn configure(&mut self, shader: Rid, material: Rid, mode: i64) {
        self.shader = Some(shader);
        self.material = Some(material);
        self.mode = mode;
    }

    #[virtual_method]
    fn _get_shader_rid(&self) -> Rid {
        self.shader.unwrap_or(Rid::Invalid)
    }

    #[virtual_method]
    fn _get_rid(&self) -> Rid {
        self.material.unwrap_or(Rid::Invalid)
    }

    #[virtual_method]
    fn _get_shader_mode(&self) -> i64 {
        godot_print!("MATERIAL_NATIVE mode {}", self.mode);
        self.mode
    }
}
'''

PROBE = r'''extends SceneTree

class Receiver:
    extends Node
    var seen: RID
    func _inspect_shader(value: RID):
        seen = value

func _initialize():
    run.call_deferred()

func run():
    var receiver = Receiver.new()
    root.add_child(receiver)
    receiver.add_to_group("_native_shader_source_visualizer")
    var material = load("res://material.rs").instantiate([])
    if not material is Material:
        push_error("Native material could not be instantiated")
        quit(1)
        return
    var shader = Shader.new()
    shader.code = "shader_type canvas_item; void fragment() { COLOR = vec4(1.0); }"
    var shader_rid = shader.get_rid()
    var blit = BlitMaterial.new()
    var real_blit = blit.get_rid()
    material.configure(shader_rid, real_blit, Shader.MODE_TEXTURE_BLIT)
    material.inspect_native_shader_code()
    await process_frame
    var inspector_routes_rid = shader_rid.is_valid() and receiver.seen == shader_rid

    var image = Image.create_empty(8, 8, false, Image.FORMAT_RGBA8)
    image.fill(Color(0.75, 0.25, 0.5))
    var source = ImageTexture.create_from_image(image)
    var texture = DrawableTexture2D.new()
    texture.setup(8, 8, DrawableTexture2D.DRAWABLE_FORMAT_RGBA8, Color.BLACK)
    texture.blit_rect(Rect2i(0, 0, 8, 8), source, Color.WHITE, 0, material)
    await RenderingServer.frame_post_draw
    var pixel = texture.get_image().get_pixel(2, 2)
    material.configure(shader_rid, real_blit, Shader.MODE_CANVAS_ITEM)
    texture.blit_rect(Rect2i(0, 0, 8, 8), source, Color.WHITE, 0, material)
    print("MATERIAL_PROBE " + JSON.stringify({
        "native-inspector-forwards-shader-rid": inspector_routes_rid,
        "native-blit-receives-shader-mode": pixel.is_equal_approx(image.get_pixel(2, 2)),
    }))
    receiver.free()
    quit(0)
'''

CHECKS = {
    'Material._get_shader_rid': 'native-inspector-forwards-shader-rid',
    'Material._get_shader_mode': 'native-blit-receives-shader-mode',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--xvfb')
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    fixture.write('material.rs', SOURCE)
    fixture.write('probe.gd', PROBE)
    fixture.build()
    with virtual_display(fixture.root, arguments.xvfb) as display:
        env = {**fixture.env, 'DISPLAY':display, 'LIBGL_ALWAYS_SOFTWARE':'1'}
        output = fixture.run('material', [fixture.godot, '--display-driver','x11',
                                         '--rendering-method','gl_compatibility','--audio-driver','Dummy',
                                         '--path',str(fixture.project),'--script','res://probe.gd'],
                             env=env,timeout=40)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6500:])
    checks = json.loads(next(line.removeprefix('MATERIAL_PROBE ') for line in output.splitlines()
                             if line.startswith('MATERIAL_PROBE ')))
    checks['native-blit-receives-shader-mode'] &= (
        output.splitlines().count('MATERIAL_NATIVE mode 5') == 1
        and output.splitlines().count('MATERIAL_NATIVE mode 1') == 1
        and output.count('is not a texture_blit shader') == 1)
    if not all(checks.values()):
        raise RuntimeError(f'Unexpected native Material behavior: {checks}')
    write_json(fixture.root/'result.json', {'status':'pass','provenance':fixture.provenance,'checks':checks,
        'contract_assertions':[{'id':hook,'status':'pass','delivery':'engine','checks':[check]}
                               for hook, check in CHECKS.items()]})
    print('Native material inspection and drawable texture checks passed')


if __name__ == '__main__':
    main()
