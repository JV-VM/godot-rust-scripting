#!/usr/bin/env python3
"""Register typed Rust physics providers through the native startup manager."""
import argparse
from difflib import unified_diff
import hashlib
import json
import sys
from pathlib import Path

from qualification_common import Fixture, write_json, display_args
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from qualification_display import virtual_display


FACTORY = r'''use godot::classes::{ClassDb, Object, PhysicsServer2DManager, PhysicsServer3DManager, ResourceLoader, Script};
use godot::prelude::*;

pub fn register() {
    let Ok(dimension) = std::env::var("RUST_NATIVE_PHYSICS_STARTUP") else { return; };
    let class = StringName::from(&format!("PhysicsServer{dimension}DExtension"));
    let path = GString::from(&format!("res://startup_{dimension}d.rs"));
    let spawn = Callable::from_fn("RustNativePhysicsFactory", move |_| {
        let mut server = ClassDb::singleton().instantiate(&class).to::<Gd<Object>>();
        let script = ResourceLoader::singleton().load(&path).unwrap().cast::<Script>();
        server.set_script(&script);
        server.to_variant()
    });
    match dimension.as_str() {
        "2" => PhysicsServer2DManager::singleton().register_server("RustProof", &spawn),
        "3" => PhysicsServer3DManager::singleton().register_server("RustProof", &spawn),
        _ => unreachable!(),
    }
}
'''

SOURCE = r'''// godot-rust-script
// godot-rust-base: PhysicsServerDIMDExtension
use godot::classes::RenderingServer;
use godot::prelude::*;

#[derive(Default)]
pub struct Script {
    space: Option<Rid>,
    contacts: i64,
    area: Option<Rid>,
    body: Option<Rid>,
    area_pickable: bool,
    body_pickable: bool,
}

#[crate::rust_script]
impl Script {
    #[virtual_method]
    fn _init(&mut self) {
        godot_print!("PHYSICS_MANAGER_INIT DIM");
    }

    #[virtual_method]
    fn _finish(&mut self) {
        godot_print!("PHYSICS_MANAGER_FINISH DIM");
    }

    #[virtual_method]
    fn _set_active(&self, _active: bool) {}

    #[virtual_method]
    fn _sync(&self) {}

    #[virtual_method]
    fn _flush_queries(&self) {}

    #[virtual_method]
    fn _end_sync(&self) {}

    #[virtual_method]
    fn _step(&self, _delta: f64) {}

    #[virtual_method]
    fn _space_create(&mut self) -> Rid {
        let rid = RenderingServer::singleton().canvas_item_create();
        self.space = Some(rid);
        rid
    }

    #[virtual_method]
    fn _space_set_active(&self, _space: Rid, _active: bool) {}

    #[virtual_method]
    fn _space_set_debug_contacts(&mut self, space: Rid, capacity: i64) {
        if Some(space) == self.space && capacity > 1 {
            self.contacts = 1;
            godot_print!("PHYSICS_MANAGER_CONTACT_CAPACITY DIM {}", capacity);
        }
    }

    #[virtual_method]
    fn _space_get_contacts(&self, space: Rid) -> PackedVectorDArray {
        if Some(space) == self.space && self.contacts > 0 {
            return PackedVectorDArray::from(&[FIRST_POINT, SECOND_POINT][..]);
        }
        PackedVectorDArray::new()
    }

    #[virtual_method]
    fn _space_get_contact_count(&self, space: Rid) -> i64 {
        if Some(space) == self.space { self.contacts } else { 0 }
    }

    #[virtual_method]
    fn _is_flushing_queries(&self) -> bool {
        godot_print!("PHYSICS_MANAGER_FLUSH_QUERY DIM");
        false
    }

    #[virtual_method]
    fn _area_create(&mut self) -> Rid {
        let rid = RenderingServer::singleton().canvas_item_create();
        self.area = Some(rid);
        rid
    }

    #[virtual_method]
    fn _body_create(&mut self) -> Rid {
        let rid = RenderingServer::singleton().canvas_item_create();
        self.body = Some(rid);
        rid
    }

    #[virtual_method]
    fn _body_set_mode(&self, _body: Rid, _mode: i64) {}

    #[virtual_method]
    fn _free_rid(&self, rid: Rid) {
        if rid.is_valid() {
            RenderingServer::singleton().free_rid(rid);
        }
    }

    #[virtual_method]
    fn _area_set_param(&self, _area: Rid, _parameter: i64, _value: Variant) {}

    #[virtual_method]
    fn _area_attach_object_instance_id(&self, _area: Rid, _id: i64) {}

    #[virtual_method]
    fn _area_set_monitor_callback(&self, _area: Rid, _callback: Callable) {}

    #[virtual_method]
    fn _area_set_area_monitor_callback(&self, _area: Rid, _callback: Callable) {}

    #[virtual_method]
    fn _area_set_monitorable(&self, _area: Rid, _monitorable: bool) {}

    #[virtual_method]
    fn _area_set_transform(&self, _area: Rid, _transform: TransformDIMD) {}

    #[virtual_method]
    fn _area_set_space(&self, _area: Rid, _space: Rid) {}

    BACKEND_METHODS
}
'''

METHODS_2D = r'''#[virtual_method]
    fn _area_attach_canvas_instance_id(&self, _area: Rid, _id: i64) {}

    #[virtual_method]
    fn _body_attach_object_instance_id(&self, _body: Rid, _id: i64) {}

    #[virtual_method]
    fn _body_attach_canvas_instance_id(&self, _body: Rid, _id: i64) {}

    #[virtual_method]
    fn _body_set_state(&self, _body: Rid, _state: i64, _value: Variant) {}

    #[virtual_method]
    fn _body_set_space(&self, _body: Rid, _space: Rid) {}

    #[virtual_method]
    fn _area_set_pickable(&mut self, area: Rid, enabled: bool) {
        if Some(area) == self.area { self.area_pickable = enabled; }
    }

    #[virtual_method]
    fn _body_set_pickable(&mut self, body: Rid, enabled: bool) {
        if Some(body) == self.body { self.body_pickable = enabled; }
    }

    #[func]
    fn pickability(&self) -> Vector2i {
        Vector2i::new(self.area_pickable.into(), self.body_pickable.into())
    }
'''

# Only this probe's servers answer picking with null; other probes reusing
# SOURCE provide their own direct space state.
NULL_DIRECT_STATE = r'''
    // A real pointer moving over the window drives physics picking; this server
    // has no direct space state, which Godot accepts as null.
    #[virtual_method]
    fn _space_get_direct_state(&mut self, _space: Rid) -> Option<Gd<godot::classes::PhysicsDirectSpaceStateDIMD>> {
        None
    }
'''

METHODS_3D = r'''#[virtual_method]
    fn _area_set_ray_pickable(&self, _area: Rid, _enabled: bool) {}

    #[virtual_method]
    fn _soft_body_create(&mut self) -> Rid {
        let rid = RenderingServer::singleton().canvas_item_create();
        self.soft_body = Some(rid);
        rid
    }

    #[virtual_method]
    fn _body_attach_object_instance_id(&mut self, body: Rid, id: i64) {
        if Some(body) == self.body { self.body_object = id; }
    }

    #[virtual_method]
    fn _body_get_object_instance_id(&self, body: Rid) -> i64 {
        if Some(body) == self.body { self.body_object } else { 0 }
    }

    #[virtual_method]
    fn _soft_body_get_collision_exceptions(&self, body: Rid) -> Array<Rid> {
        if Some(body) != self.soft_body { return Array::new(); }
        self.body.map(|rid| Array::from(&[rid][..])).unwrap_or_default()
    }
'''

LIFECYCLE = r'''extends MainLoop

func _initialize():
    var dim = OS.get_environment("RUST_NATIVE_PHYSICS_STARTUP")
    print("PHYSICS_MANAGER_LIVE ", Engine.get_singleton("PhysicsServer" + dim + "D").get_script().resource_path)

func _process(_delta):
    return true

func _finalize():
    print("PHYSICS_MANAGER_LOOP_FINISHED")
'''

SCENE = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func is_contact(image, point):
    var color = image.get_pixelv(point)
    return color.r > 0.65 and color.r > color.g * 2.0 and color.r > color.b * 2.0

func run():
    var dim = OS.get_environment("RUST_NATIVE_PHYSICS_STARTUP")
    var server = Engine.get_singleton("PhysicsServer" + dim + "D")
    var checks = {}
    var area = ClassDB.instantiate("Area" + dim + "D")
    root.add_child(area)
    area.monitorable = false
    checks["native-monitorability-while-not-flushing"] = not area.monitorable
    area.monitorable = true
    checks["native-monitorability-while-not-flushing"] = checks["native-monitorability-while-not-flushing"] and area.monitorable
    var camera: Camera3D
    if dim == "2":
        var body = StaticBody2D.new()
        root.add_child(body)
        area.input_pickable = true
        body.input_pickable = false
        checks["native-area-pickability"] = server.pickability().x == 1
        checks["native-body-pickability"] = server.pickability().y == 0
        area.input_pickable = false
        body.input_pickable = true
        checks["native-area-pickability"] = checks["native-area-pickability"] and server.pickability().x == 0
        checks["native-body-pickability"] = checks["native-body-pickability"] and server.pickability().y == 1
        body.free()
    else:
        var body = StaticBody3D.new()
        var soft = SoftBody3D.new()
        checks["native-soft-body-resolves-collision-exception"] = soft.get_collision_exceptions() == [body]
        soft.free()
        body.free()
        camera = Camera3D.new()
        root.add_child(camera)
        camera.make_current()

    for tick in range(4):
        await physics_frame
    await RenderingServer.frame_post_draw
    var image = root.get_texture().get_image()
    var first = Vector2i(32, 40) if dim == "2" else Vector2i(camera.unproject_position(Vector3(-0.55, 0.0, -3.0)))
    var second = Vector2i(96, 40) if dim == "2" else Vector2i(camera.unproject_position(Vector3(0.55, 0.0, -3.0)))
    checks["native-viewport-renders-one-of-two-contacts"] = is_contact(image, first) and not is_contact(image, second)
    print("PHYSICS_MANAGER_SCENE ", JSON.stringify(checks))
    area.free()
    quit(0 if checks.values().all(func(check): return check) else 1)
'''


def proof(identifier, check):
    return {'id': identifier, 'status': 'pass', 'delivery': 'engine', 'checks': [check]}


def process_project(fixture, dimension):
    fixture.write('project.godot', fixture.config + f'''
[physics]
{dimension}d/physics_engine="RustProof"

[display]
window/size/viewport_width=128
window/size/viewport_height=128

[rendering]
renderer/rendering_method="gl_compatibility"
environment/defaults/default_clear_color=Color(0.04, 0.04, 0.04, 1)
''')


def install_factory(fixture):
    fixture.write('addons/rust_scripting/rust/src/physics_fixture.rs', FACTORY)
    lib = fixture.addon/'rust/src/lib.rs'
    original = lib.read_text(encoding='utf-8')
    startup = '            native_movie::start();'
    if original.count(startup) != 1:
        raise RuntimeError('Expected exactly one scene-level registration site')
    modified = original.replace(startup, startup + '\n            physics_fixture::register();') + '\nmod physics_fixture;\n'
    lib.write_text(modified, encoding='utf-8')
    patch = ''.join(unified_diff(original.splitlines(True), modified.splitlines(True), 'lib.rs', 'lib.rs'))
    (fixture.root/'manager-registration.patch').write_text(patch, encoding='utf-8')
    (fixture.root/'manager-factory.rs').write_text(FACTORY, encoding='utf-8')
    return patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--xvfb')
    args = parser.parse_args()
    fixture = Fixture(args.output)
    patch = install_factory(fixture)
    for dimension, first, second in (
        ('2', 'Vector2::new(32.0, 40.0)', 'Vector2::new(96.0, 40.0)'),
        ('3', 'Vector3::new(-0.55, 0.0, -3.0)', 'Vector3::new(0.55, 0.0, -3.0)'),
    ):
        source = SOURCE.replace('DIM', dimension).replace('VectorD', f'Vector{dimension}')
        source = source.replace('FIRST_POINT', first).replace('SECOND_POINT', second)
        source = source.replace('BACKEND_METHODS', (METHODS_2D if dimension == '2' else METHODS_3D)
                                + NULL_DIRECT_STATE.replace('DIM', dimension))
        if dimension == '3':
            source = source.replace('    area_pickable: bool,\n    body_pickable: bool,\n',
                                    '    soft_body: Option<Rid>,\n    body_object: i64,\n')
        fixture.write(f'startup_{dimension}d.rs', source)
    fixture.write('lifecycle.gd', LIFECYCLE)
    fixture.write('scene.gd', SCENE)
    fixture.build()
    assertions = []
    for dimension in ('2', '3'):
        process_project(fixture, dimension)
        env = {**fixture.env, 'RUST_NATIVE_PHYSICS_STARTUP': dimension}
        arguments = [fixture.godot, '--path', str(fixture.project), '--fixed-fps', '60']
        output = fixture.run(f'lifecycle-{dimension}d', [*arguments, '--headless', '--script',
                             'res://lifecycle.gd'], env=env, timeout=30)
        bad = [line for line in output.splitlines() if line.startswith(('ERROR:', 'SCRIPT ERROR:'))]
        markers = [line for line in output.splitlines() if line.startswith('PHYSICS_MANAGER')]
        expected = [f'PHYSICS_MANAGER_INIT {dimension}',
                    f'PHYSICS_MANAGER_LIVE res://startup_{dimension}d.rs', 'PHYSICS_MANAGER_LOOP_FINISHED',
                    f'PHYSICS_MANAGER_FINISH {dimension}']
        if markers != expected or bad:
            raise RuntimeError(f'Native {dimension}D manager lifecycle mismatch: {markers}, {bad}')
        base = f'PhysicsServer{dimension}DExtension'
        assertions.extend([proof(base+'._init', 'native-engine-initializes-selected-rust-provider'),
                           proof(base+'._finish', 'native-engine-finishes-selected-rust-provider')])
    with virtual_display(fixture.root, args.xvfb) as display:
        for dimension in ('2', '3'):
            process_project(fixture, dimension)
            env = {**fixture.env, 'RUST_NATIVE_PHYSICS_STARTUP': dimension,
                   'DISPLAY': display, 'LIBGL_ALWAYS_SOFTWARE': '1', '__GLX_VENDOR_LIBRARY_NAME': 'mesa'}
            output = fixture.run(f'scene-{dimension}d', [fixture.godot, '--path', str(fixture.project),
                *display_args(), '--rendering-method', 'gl_compatibility', '--audio-driver', 'Dummy', '--debug-collisions',
                '--fixed-fps', '60', '--script', 'res://scene.gd'], env=env, timeout=30)
            lines = output.splitlines()
            checks = json.loads(next(line.removeprefix('PHYSICS_MANAGER_SCENE ') for line in lines
                                     if line.startswith('PHYSICS_MANAGER_SCENE ')))
            if not all(checks.values()) or any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in lines):
                raise RuntimeError(output[-7500:])
            base = f'PhysicsServer{dimension}DExtension'
            capacity = f'PHYSICS_MANAGER_CONTACT_CAPACITY {dimension} '
            if not any(line.startswith(capacity) and int(line.removeprefix(capacity)) > 1 for line in lines):
                raise RuntimeError('Viewport did not set the native contact capacity')
            if lines.count(f'PHYSICS_MANAGER_FLUSH_QUERY {dimension}') < 2:
                raise RuntimeError('Native Area did not check both monitorability transitions')
            assertions.extend(proof(base+'._'+hook, 'native-viewport-renders-one-of-two-contacts')
                              for hook in ('space_set_debug_contacts', 'space_get_contacts', 'space_get_contact_count'))
            assertions.append(proof(base+'._is_flushing_queries', 'native-monitorability-while-not-flushing'))
            if dimension == '2':
                assertions.extend([proof(base+'._area_set_pickable', 'native-area-pickability'),
                                   proof(base+'._body_set_pickable', 'native-body-pickability')])
            else:
                assertions.append(proof(base+'._soft_body_get_collision_exceptions',
                                        'native-soft-body-resolves-collision-exception'))
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
               'registration_patch_sha256': hashlib.sha256(patch.encode()).hexdigest(),
               'factory_sha256': hashlib.sha256(FACTORY.encode()).hexdigest(),
               'checks': sorted({check for item in assertions for check in item['checks']}),
               'contract_assertions': assertions})
    print(f'Native physics manager contracts verified: {len(assertions)}')


if __name__ == '__main__':
    main()
