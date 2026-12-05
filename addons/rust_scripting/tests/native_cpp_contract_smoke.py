#!/usr/bin/env python3
"""Verify Rust overrides from the public Godot C++ method and validate opaque ScriptInstance ownership."""
import argparse
from difflib import unified_diff
import hashlib
import os
import json
from pathlib import Path
import sys
import tarfile

from native_language_editor_smoke import instrument

from qualification_common import Fixture, write_json

# Pinned official 4.7.2 engine executables whose C++ object layouts the client uses.
ENGINE_SHA256 = '8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e'
WINDOWS_ENGINE_SHA256 = 'ab1824f85bfd8e0e4128182c000c4003a3e042245b2967848d089b2a04b22424'  # Godot_v4.7.2-stable_win64.exe (MinGW GCC)
SOURCE_COMMIT = 'ed1daf0bf001b61586d9930840f2f1394092c079'
SOURCE_SHA256 = 'e607e9985e1c201bc9cdc1aec8a120f0c3f53b9603f1f828e2b748534a2471ef'
HOOKS = {
    'ScriptExtension._is_placeholder_fallback_enabled': ('script.rs', 'is_placeholder_fallback_enabled'),
    'ScriptExtension._placeholder_instance_create': ('script.rs', 'placeholder_instance_create_rawptr'),
    'ScriptLanguageExtension._open_in_external_editor': ('lib.rs', 'open_in_external_editor'),
}
HEADER_GENERATOR = """from pathlib import Path
import runpy
import sys
sdk = Path(sys.argv[1])
sys.path.insert(0, str(sdk))
for subdir, script, target, source in (
    ('core/object', 'make_virtuals.py', 'gdvirtual.gen.h', 'make_virtuals.py'),
    ('core/extension', 'make_wrappers.py', 'ext_wrappers.gen.h', 'make_wrappers.py'),
    ('core/extension', 'make_interface_header.py', 'gdextension_interface.gen.h', 'gdextension_interface.json'),
):
    path = sdk/subdir
    runpy.run_path(str(path/script))['run']([path/target], [path/source], {})
"""
SCRIPT_TEMPLATE = '''// godot-rust-script
// godot-rust-base: BASE
use godot::prelude::*;

#[derive(Default)]
pub struct Script {
    FIELDS
}

#[crate::rust_script(tool)]
impl Script {
    METHODS
}
'''

NETWORK = {
    'PacketPeerExtension': ('packet', '_get_max_packet_size', 1209),
    'MultiplayerPeerExtension': ('multi', '_get_max_packet_size', 1321),
    'WebRTCDataChannelExtension': ('webrtc', '_get_max_packet_size', 1427),
}
MESH = r'''#[virtual_method]
    fn _set_blend_shape_name(&mut self, index: i64, name: StringName) {
        self.index = index;
        self.name = name;
    }

    #[func]
    fn matches_rename(&self, index: i64, name: StringName) -> bool {
        (self.index, &self.name) == (index, &name)
    }
'''
IMPORT = r'''#[func]
    fn configure(&mut self, active: bool, allowed: bool) {
        self.active = active;
        self.allowed = allowed;
    }

    #[virtual_method]
    fn _is_active(&self) -> bool {
        self.active
    }

    #[virtual_method]
    fn _query(&self) -> bool {
        self.allowed
    }

    #[virtual_method]
    fn _get_file_extensions(&self) -> PackedStringArray {
        PackedStringArray::from(&[GString::from("rustfixture"), GString::from("otherfixture")][..])
    }
'''
OPENXR = r'''#[func]
    fn set_empty(&mut self) { self.empty = true; }

    #[virtual_method]
    fn _get_ip_modification(&self) -> PackedByteArray {
        if self.empty { return PackedByteArray::new(); }
        PackedByteArray::from(&[15_u8, 37, 0, 255, 19][..])
    }
'''
PHYSICS_FIELDS = 'shape: Option<Rid>, body: Option<Rid>, depth: f64,'
PHYSICS = r'''#[func]
    fn configure(&mut self, shape: Rid, body: Rid) {
        self.shape = Some(shape);
        self.body = Some(body);
    }

    #[virtual_method]
    fn _shape_get_custom_solver_bias(&self, shape: Rid) -> f64 {
        if Some(shape) == self.shape { 0.375 } else { 0.125 }
    }

    #[virtual_method]
    fn _body_get_contacts_reported_depth_threshold(&self, body: Rid) -> f64 {
        if Some(body) == self.body { self.depth } else { 0.125 }
    }

    #[virtual_method]
    fn _body_set_contacts_reported_depth_threshold(&mut self, body: Rid, depth: f64) {
        if Some(body) == self.body { self.depth = depth; }
    }
'''
PHYSICS_LIFECYCLE = r'''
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
'''
PHYSICS_3D = r'''
    #[virtual_method]
    fn _body_get_user_flags(&self, body: Rid) -> i64 {
        if Some(body) == self.body { self.flags } else { 7 }
    }

    #[virtual_method]
    fn _body_set_user_flags(&mut self, body: Rid, flags: i64) {
        if Some(body) == self.body { self.flags = flags; }
    }

    #[virtual_method]
    fn _joint_make_hinge_simple(&mut self, joint: Rid, body_a: Rid, pivot_a: Vector3, axis_a: Vector3,
        body_b: Rid, pivot_b: Vector3, axis_b: Vector3) {
        self.hinge = Some(joint) == self.shape && Some(body_a) == self.body && body_b != body_a
            && body_b.is_valid() && pivot_a == Vector3::new(1.0, 2.0, 3.0) && axis_a == Vector3::UP
            && pivot_b == Vector3::new(4.0, 5.0, 6.0) && axis_b == Vector3::BACK;
    }

    #[func]
    fn verified_hinge(&self) -> bool { self.hinge }
'''

SERVER_BUFFERS_2D = r'''// godot-rust-script
// godot-rust-base: RustPhysicsServer2D
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
use crate::native_physics_server::*;
use std::sync::{Arc, atomic::{AtomicI64, Ordering}};

#[derive(Default)]
struct Backend { calls: AtomicI64 }

impl ServerQueries2D for Backend {
    fn body_test_motion(&self, q: BodyMotion2D) -> MotionTest2D {
        self.calls.fetch_add(1, Ordering::Relaxed);
        assert!(q.context.is_body_excluded(q.body));
        assert_eq!(q.from.origin, Vector2::new(1.0, 2.0));
        assert_eq!(q.motion, Vector2::new(10.0, 0.0));
        assert_eq!(q.margin, 0.25);
        assert!(q.collide_separation_ray && !q.recovery_as_collision);
        MotionTest2D { travel: Vector2::new(4.0, 0.0), remainder: Vector2::new(6.0, 0.0), collision: Some(MotionCollision2D {
            point: Vector2::new(5.0, 2.0), normal: Vector2::new(0.0, -1.0), collider_velocity: Vector2::ZERO,
            depth: 0.5, safe_fraction: 0.375, unsafe_fraction: 0.5, local_shape: 1, collider_id: 77,
            collider: Rid::Invalid, collider_shape: 2 }) }
    }
    fn body_collide_shape(&self, q: BodyShapeQuery2D, capacity: usize) -> Vec<[Vector2; 2]> {
        self.calls.fetch_add(100, Ordering::Relaxed);
        assert_eq!((q.body_shape, q.shape_transform.origin, q.motion, capacity), (1, Vector2::new(4.0, 0.0), Vector2::new(3.0, 0.0), 2));
        // One more pair than the engine's capacity: the proxy must cut it.
        vec![[Vector2::new(1.0, 2.0), Vector2::new(3.0, 4.0)], [Vector2::new(5.0, 6.0), Vector2::new(7.0, 8.0)], [Vector2::ONE, Vector2::ONE]]
    }
    fn shape_collide(&self, q: ShapePairQuery2D, capacity: usize) -> Vec<[Vector2; 2]> {
        self.calls.fetch_add(10000, Ordering::Relaxed);
        assert_eq!((q.motion_a, q.transform_b.origin, q.motion_b, capacity), (Vector2::new(1.0, 0.0), Vector2::new(2.0, 0.0), Vector2::ZERO, 2));
        vec![[Vector2::new(9.0, 10.0), Vector2::new(11.0, 12.0)]]
    }
}

#[derive(Default)]
pub struct Script { backend: Arc<Backend> }
impl RustObjectScript for Script {
    fn native_physics_server_2d(&self) -> Option<Arc<dyn ServerQueries2D>> { Some(self.backend.clone()) }
    // Instantiating a server makes it the engine singleton, which then drives
    // the lifecycle; these are the only non-buffer virtuals this fixture needs.
    fn methods(&self) -> Vec<ScriptMethod> {
        vec![ScriptMethod { name: "_set_active", arguments: &["active"] }, ScriptMethod { name: "_sync", arguments: &[] },
             ScriptMethod { name: "_flush_queries", arguments: &[] }, ScriptMethod { name: "_end_sync", arguments: &[] },
             ScriptMethod { name: "_step", arguments: &["delta"] }]
    }
    fn call_method(&mut self, _owner: &mut Gd<Object>, name: &str, _args: &[&Variant]) -> Option<Variant> {
        matches!(name, "_set_active" | "_sync" | "_flush_queries" | "_end_sync" | "_step").then(Variant::nil)
    }
    fn get_property(&self, name: &str) -> Option<Variant> {
        (name == "calls").then(|| self.backend.calls.load(Ordering::Relaxed).to_variant())
    }
}
'''

SERVER_BUFFERS_3D = r'''// godot-rust-script
// godot-rust-base: RustPhysicsServer3D
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
use crate::native_physics_server::*;
use std::sync::{Arc, atomic::{AtomicI64, Ordering}};

#[derive(Default)]
struct Backend { calls: AtomicI64 }

impl ServerQueries3D for Backend {
    fn body_test_motion(&self, q: BodyMotion3D) -> MotionTest3D {
        self.calls.fetch_add(1, Ordering::Relaxed);
        assert!(q.context.is_body_excluded(q.body));
        assert_eq!((q.from.origin, q.motion, q.margin, q.max_collisions), (Vector3::new(1.0, 2.0, 3.0), Vector3::new(0.0, -5.0, 0.0), 0.125, 3));
        assert!(q.recovery_as_collision && !q.collide_separation_ray);
        let hit = |x: f32, id: u64, shape: i32| MotionCollision3D {
            position: Vector3::new(x, 0.0, 0.0), normal: Vector3::UP, collider_velocity: Vector3::ZERO,
            collider_angular_velocity: Vector3::ZERO, depth: x / 8.0, local_shape: 0, collider_id: id,
            collider: Rid::Invalid, collider_shape: shape };
        MotionTest3D { travel: Vector3::new(0.0, -2.0, 0.0), remainder: Vector3::new(0.0, -3.0, 0.0), depth: 0.25,
            safe_fraction: 0.375, unsafe_fraction: 0.5, collisions: vec![hit(1.0, 0, 4), hit(2.0, 88, 5), hit(3.0, 0, 6)] }
    }
}

#[derive(Default)]
pub struct Script { backend: Arc<Backend> }
impl RustObjectScript for Script {
    fn native_physics_server_3d(&self) -> Option<Arc<dyn ServerQueries3D>> { Some(self.backend.clone()) }
    // Instantiating a server makes it the engine singleton, which then drives
    // the lifecycle; these are the only non-buffer virtuals this fixture needs.
    fn methods(&self) -> Vec<ScriptMethod> {
        vec![ScriptMethod { name: "_set_active", arguments: &["active"] }, ScriptMethod { name: "_sync", arguments: &[] },
             ScriptMethod { name: "_flush_queries", arguments: &[] }, ScriptMethod { name: "_end_sync", arguments: &[] },
             ScriptMethod { name: "_step", arguments: &["delta"] }]
    }
    fn call_method(&mut self, _owner: &mut Gd<Object>, name: &str, _args: &[&Variant]) -> Option<Variant> {
        matches!(name, "_set_active" | "_sync" | "_flush_queries" | "_end_sync" | "_step").then(Variant::nil)
    }
    fn get_property(&self, name: &str) -> Option<Variant> {
        (name == "calls").then(|| self.backend.calls.load(Ordering::Relaxed).to_variant())
    }
}
'''

PROBE = r'''@tool
extends EditorPlugin

func _enter_tree():
    run.call_deferred()

func attach(base, file):
    var owner = ClassDB.instantiate(base)
    owner.set_script(load("res://" + file + ".rs"))
    return owner

func run():
    for step in range(12):
        await get_tree().process_frame
    var client = RustNativeContractClient.new()
    var result = {}
    var packet = attach("PacketPeerExtension", "packet")
    var multi = attach("MultiplayerPeerExtension", "multi")
    var rtc = attach("WebRTCDataChannelExtension", "webrtc")
    result["PacketPeerExtension._get_max_packet_size"] = client.packet(packet) == 1209
    result["MultiplayerPeerExtension._get_max_packet_size"] = client.multiplayer_size(multi) == 1321
    var non_server = not client.multiplayer_server(multi)
    multi.select_server(true)
    result["MultiplayerPeerExtension._is_server"] = non_server and client.multiplayer_server(multi)
    result["WebRTCDataChannelExtension._get_max_packet_size"] = client.webrtc(rtc) == 1427

    var mesh = attach("Mesh", "mesh")
    client.rename_mesh(mesh, 4, &"Rust face α")
    result["Mesh._set_blend_shape_name"] = mesh.matches_rename(4, &"Rust face α")

    var imports = attach("EditorFileSystemImportFormatSupportQuery", "formats")
    var inactive = not client.import_active(imports)
    var denied = not client.import_query(imports)
    imports.configure(true, true)
    result["EditorFileSystemImportFormatSupportQuery._is_active"] = inactive and client.import_active(imports)
    result["EditorFileSystemImportFormatSupportQuery._query"] = denied and client.import_query(imports)
    result["EditorFileSystemImportFormatSupportQuery._get_file_extensions"] = client.import_extensions(imports) == PackedStringArray(["rustfixture", "otherfixture"])

    var modifier = attach("OpenXRIPBindingModifier", "modifier")
    var populated = client.openxr_bytes(modifier) == PackedByteArray([15, 37, 0, 255, 19])
    modifier.set_empty()
    result["OpenXRBindingModifier._get_ip_modification"] = populated and client.openxr_bytes(modifier).is_empty()

    var file = FileAccess.open("res://just_authored.rs", FileAccess.WRITE)
    file.store_string("// godot-rust-script\n// godot-rust-base: Node\n#[derive(Default)]\npub struct Script;\nimpl crate::bridge::RustNodeScript for Script {}\n")
    file.close()
    var authored = load("res://just_authored.rs")
    var owner = Node.new()
    var unbound = client.instance_kind(owner) == 0 and not authored.can_instantiate()
    owner.set_script(authored)
    var attached = owner.get_script() == authored
    var placeholder = client.instance_kind(owner) == 2 and not owner.has_method(&"run_pending_script")
    owner.set_script(null)
    var detached = client.instance_kind(owner) == 0
    result["ScriptExtension._placeholder_instance_create"] = attached and placeholder and detached
    result["ScriptInstanceInfo3.is_placeholder_func"] = unbound and attached and placeholder and detached and client.instance_kind(mesh) == 1
    result["ScriptExtension._is_placeholder_fallback_enabled"] = not client.permits_fallback(authored)
    for i in Engine.get_script_language_count():
        var lang = Engine.get_script_language(i)
        if lang.has_method("native_profile"):
            result["ScriptLanguageExtension._open_in_external_editor"] = client.external_editor(lang, authored, 3, 5) == ERR_UNAVAILABLE
    owner.free()
    print("NATIVE_CPP_PROBE ", JSON.stringify(result))
    get_tree().quit(0 if result.values().all(func(check): return check) else 1)
'''


PHYSICS_PROBE = r'''extends MainLoop
var servers = []

func attach(base, file):
    var owner = ClassDB.instantiate(base)
    owner.set_script(load("res://" + file + ".rs"))
    return owner

func _initialize():
    var result = {}
    var client = RustNativeContractClient.new()
    var shape = RenderingServer.canvas_item_create()
    var body = RenderingServer.canvas_item_create()
    var other = RenderingServer.canvas_item_create()
    var server_2d = attach("PhysicsServer2DExtension", "server_2d")
    server_2d.configure(shape, body)
    result["PhysicsServer2DExtension._shape_get_custom_solver_bias"] = client.bias_2d(server_2d, shape) == 0.375 and client.bias_2d(server_2d, other) == 0.125
    client.set_depth_2d(server_2d, body, 0.625)
    client.set_depth_2d(server_2d, other, 0.375)
    result["PhysicsServer2DExtension._body_get_contacts_reported_depth_threshold"] = client.depth_2d(server_2d, other) == 0.125
    result["PhysicsServer2DExtension._body_set_contacts_reported_depth_threshold"] = client.depth_2d(server_2d, body) == 0.625
    var server_3d = attach("PhysicsServer3DExtension", "server_3d")
    server_3d.configure(shape, body)
    result["PhysicsServer3DExtension._shape_get_custom_solver_bias"] = client.bias_3d(server_3d, shape) == 0.375 and client.bias_3d(server_3d, other) == 0.125
    client.set_depth_3d(server_3d, body, 0.75)
    client.set_depth_3d(server_3d, other, 0.375)
    result["PhysicsServer3DExtension._body_get_contacts_reported_depth_threshold"] = client.depth_3d(server_3d, other) == 0.125
    result["PhysicsServer3DExtension._body_set_contacts_reported_depth_threshold"] = client.depth_3d(server_3d, body) == 0.75
    client.set_flags_3d(server_3d, body, 0x81234567)
    client.set_flags_3d(server_3d, other, 12)
    result["PhysicsServer3DExtension._body_get_user_flags"] = client.flags_3d(server_3d, other) == 7
    result["PhysicsServer3DExtension._body_set_user_flags"] = client.flags_3d(server_3d, body) == 0x81234567
    client.hinge_3d(server_3d, shape, body, other)
    result["PhysicsServer3DExtension._joint_make_hinge_simple"] = server_3d.verified_hinge()
    var buffers_2d = attach("RustPhysicsServer2D", "server_buffers_2d")
    # body_test_motion goes through the public bound server API: Godot builds the
    # native MotionParameters (with exclusions) and lends the MotionResult buffer.
    var params_2d = PhysicsTestMotionParameters2D.new()
    params_2d.from = Transform2D(0, Vector2(1, 2))
    params_2d.motion = Vector2(10, 0)
    params_2d.margin = 0.25
    params_2d.collide_separation_ray = true
    params_2d.exclude_bodies = [body]
    var without_result = buffers_2d.body_test_motion(body, params_2d)
    var res_2d = PhysicsTestMotionResult2D.new()
    var hit_2d = buffers_2d.body_test_motion(body, params_2d, res_2d)
    result["PhysicsServer2DExtension._body_test_motion"] = without_result and hit_2d \
        and res_2d.get_travel() == Vector2(4, 0) and res_2d.get_remainder() == Vector2(6, 0) \
        and res_2d.get_collision_point() == Vector2(5, 2) and res_2d.get_collision_normal() == Vector2(0, -1) \
        and is_equal_approx(res_2d.get_collision_depth(), 0.5) and is_equal_approx(res_2d.get_collision_safe_fraction(), 0.375) \
        and is_equal_approx(res_2d.get_collision_unsafe_fraction(), 0.5) and res_2d.get_collision_local_shape() == 1 \
        and res_2d.get_collider_id() == 77 and res_2d.get_collider_shape() == 2
    var c = client.body_collide_shape_2d(buffers_2d, body, shape)
    result["PhysicsServer2DExtension._body_collide_shape"] = Array(c) == [2.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    var p = client.shape_collide_2d(buffers_2d, shape, other)
    result["PhysicsServer2DExtension._shape_collide"] = p.size() == 9 and Array(p.slice(0, 5)) == [1.0, 9.0, 10.0, 11.0, 12.0]
    result["RustPhysicsServer2D native endpoint calls"] = buffers_2d.get("calls") == 10102
    var buffers_3d = attach("RustPhysicsServer3D", "server_buffers_3d")
    var params_3d = PhysicsTestMotionParameters3D.new()
    params_3d.from = Transform3D(Basis(), Vector3(1, 2, 3))
    params_3d.motion = Vector3(0, -5, 0)
    params_3d.margin = 0.125
    params_3d.max_collisions = 3
    params_3d.recovery_as_collision = true
    params_3d.exclude_bodies = [body]
    var res_3d = PhysicsTestMotionResult3D.new()
    var hit_3d = buffers_3d.body_test_motion(body, params_3d, res_3d)
    result["PhysicsServer3DExtension._body_test_motion"] = hit_3d and buffers_3d.get("calls") == 1 \
        and res_3d.get_collision_count() == 3 and res_3d.get_travel() == Vector3(0, -2, 0) \
        and res_3d.get_remainder() == Vector3(0, -3, 0) and is_equal_approx(res_3d.get_collision_safe_fraction(), 0.375) \
        and is_equal_approx(res_3d.get_collision_unsafe_fraction(), 0.5) and res_3d.get_collision_point(0).x == 1.0 \
        and res_3d.get_collision_normal(1) == Vector3.UP and is_equal_approx(res_3d.get_collision_depth(2), 0.375) \
        and res_3d.get_collider_shape(2) == 6 and res_3d.get_collider_id(1) == 88
    for handle in [shape, body, other]:
        RenderingServer.free_rid(handle)

    servers = [server_2d, server_3d, buffers_2d, buffers_3d]
    print("NATIVE_CPP_PROBE ", JSON.stringify(result))

func _process(_delta):
    return true

func _finalize():
    for server in servers:
        server.free()
    servers.clear()
'''


# body_test_motion is proven through the bound server API; the rest through C++.
PUBLIC_API = {'PhysicsServer2DExtension._body_test_motion', 'PhysicsServer3DExtension._body_test_motion'}


def check_name(key):
    return ('public-api:' if key in PUBLIC_API else 'public-cpp:') + key


def rust_script(base, fields, methods):
    return SCRIPT_TEMPLATE.replace('BASE', base).replace('FIELDS', fields).replace('METHODS', methods)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--godot-source-archive', type=Path, required=True)
    args = parser.parse_args()
    fixture = Fixture(args.output)
    receipt = build_client(fixture, args.godot_source_archive)
    fixture.env['RUST_CPP_PROBE_LIB_DIR'] = str(fixture.root)
    rust = Path(__file__).with_name('native_cpp_contract_client.rs')
    fixture.write('addons/rust_scripting/rust/src/native_contract_client.rs', rust.read_text(encoding='utf-8'))
    build = fixture.addon/'rust/build.rs'
    add_fixture_source(fixture, build, build.read_text(encoding='utf-8').replace('fn main() {', '''fn main() {
    println!("cargo:rerun-if-env-changed=RUST_CPP_PROBE_LIB_DIR");
    println!("cargo:rustc-link-search=native={}", env::var("RUST_CPP_PROBE_LIB_DIR").unwrap());
    println!("cargo:rustc-link-lib=static=godot_cpp_probe");
''', 1))
    lib = fixture.addon/'rust/src/lib.rs'
    add_fixture_source(fixture, lib, lib.read_text(encoding='utf-8')+'\nmod native_contract_client;\n')
    receipt['editor_observation_patches'] = {
        'script.rs': instrument(fixture, 'script.rs', 'impl IScriptExtension for RustScript {',
                                ('is_placeholder_fallback_enabled', 'placeholder_instance_create_rawptr')),
        'lib.rs': instrument(fixture, 'lib.rs', 'impl IScriptLanguageExtension for RustScriptLanguage {',
                             ('open_in_external_editor',)),
    }
    for base, (file, callback, count) in NETWORK.items():
        methods = f'#[virtual_method]\n    fn {callback}(&self) -> i64 {{ {count} }}'
        fields = ''
        if file == 'multi':
            fields = 'server: bool,'
            methods += '''
    #[virtual_method]
    fn _is_server(&self) -> bool { self.server }
    #[func]
    fn select_server(&mut self, server: bool) { self.server = server; }
'''
        fixture.write(file+'.rs', rust_script(base, fields, methods))
    fixture.write('mesh.rs', rust_script('Mesh', 'index: i64, name: StringName,', MESH))
    fixture.write('formats.rs', rust_script('EditorFileSystemImportFormatSupportQuery', 'active: bool, allowed: bool,', IMPORT))
    fixture.write('modifier.rs', rust_script('OpenXRIPBindingModifier', 'empty: bool,', OPENXR))
    fixture.write('server_2d.rs', rust_script('PhysicsServer2DExtension', PHYSICS_FIELDS, PHYSICS+PHYSICS_LIFECYCLE))
    fixture.write('server_3d.rs', rust_script('PhysicsServer3DExtension', PHYSICS_FIELDS+' flags: i64, hinge: bool,', PHYSICS+PHYSICS_3D+PHYSICS_LIFECYCLE))
    fixture.write('server_buffers_2d.rs', SERVER_BUFFERS_2D)
    fixture.write('server_buffers_3d.rs', SERVER_BUFFERS_3D)
    fixture.build()
    fixture.write('physics.gd', PHYSICS_PROBE)
    output = fixture.run('cpp-physics', [fixture.godot, '--headless', '--path', str(fixture.project),
                         '--script', 'res://physics.gd'], timeout=30)
    physics = observations(output)
    fixture.editor_probe(PROBE)
    output = fixture.run('cpp-native', [fixture.godot, '--headless', '--editor', '--path', str(fixture.project)], timeout=45)
    checked = {**physics, **observations(output)}
    # The endpoint-call tally is a fixture self-check, not a contract.
    if not checked.pop('RustPhysicsServer2D native endpoint calls', False):
        raise RuntimeError(f'RustPhysicsServer2D endpoint call tally mismatch: {checked}')
    if len(checked) != 26 or not all(checked.values()):
        raise RuntimeError(f'Native C++ observations incomplete: {checked}')
    assertions = []
    for key in sorted(checked):
        proof = {'id': key, 'status': 'pass', 'delivery': 'engine', 'checks': [check_name(key)]}
        if key in HOOKS:
            file, hook = HOOKS[key]
            calls = output.splitlines().count(f'EDITOR_NATIVE {file} {hook}')
            if calls == 0:
                raise RuntimeError(f'Native ScriptExtension entry not observed: {key}')
            proof['observed_calls'] = calls
        assertions.append(proof)
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
               'cpp_fixture': receipt, 'checks': [check_name(key) for key in sorted(checked)],
               'contract_assertions': assertions})
    print('Contracts observed through the official engine C++ API:', len(assertions))


def observations(output):
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    return json.loads(next(line.removeprefix('NATIVE_CPP_PROBE ') for line in output.splitlines()
                           if line.startswith('NATIVE_CPP_PROBE ')))


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def add_fixture_source(fixture, file, content):
    original = file.read_text(encoding='utf-8')
    if content == original:
        raise RuntimeError(f'Expected a fixture-only change to {file}')
    patch = ''.join(unified_diff(original.splitlines(True), content.splitlines(True), file.name, file.name))
    (fixture.root/f'cpp-fixture-{file.name}.patch').write_text(patch, encoding='utf-8')
    file.write_text(content, encoding='utf-8')


def engine_executable(godot):
    """The executable holding the engine code (Windows' *_console.exe only launches it)."""
    path = Path(godot)
    gui = path.with_name(path.name.replace('_console', ''))
    return gui if '_console' in path.name and gui.is_file() else path


def build_client(fixture, archive):
    # Internal C++ object layouts are pinned to this exact release executable.
    # The client does not link any Godot implementation or alter the executable.
    windows = os.name == 'nt'
    engine = engine_executable(fixture.godot)
    expected_engine = WINDOWS_ENGINE_SHA256 if windows else ENGINE_SHA256
    if digest(engine) != expected_engine or digest(archive) != SOURCE_SHA256:
        raise RuntimeError('C++ contract probe needs the pinned Godot executable and upstream source archive')
    headers = fixture.root/'upstream'
    with tarfile.open(archive) as source:
        # Only headers and generators are used: skipping the C# module and test
        # data keeps every path within Windows' MAX_PATH.
        members = [member for member in source.getmembers()
                   if '/modules/mono/' not in member.name and '/tests/' not in member.name]
        source.extractall(headers, members=members, filter='data')
    sdk = headers/f'godot-{SOURCE_COMMIT}'
    fixture.run('generate-upstream-headers', [sys.executable, '-B', '-c', HEADER_GENERATOR, str(sdk)], timeout=30)
    cpp = Path(__file__).with_name('native_cpp_contract_client.cpp')
    output = fixture.root/'native_client.o'
    # The client must use the engine's own C++ ABI: GCC on Linux, MinGW GCC on
    # Windows (the official Windows editor is a MinGW build, not MSVC).
    tool = lambda name: os.environ.get('GODOT_CONTRACT_' + {'g++': 'CXX', 'nm': 'NM', 'ar': 'AR'}[name], name)
    flags = ['-std=c++17', '-O2', '-fno-rtti', '-fno-exceptions', '-DNDEBUG', '-DTOOLS_ENABLED', '-DDEBUG_ENABLED']
    if windows:
        # GCC emits unwind tables as associative COMDATs that MSVC's link.exe
        # rejects (LNK1143); the client neither throws nor unwinds.
        flags += ['-DWINDOWS_ENABLED', '-mno-stack-arg-probe', '-fno-asynchronous-unwind-tables', '-fno-unwind-tables']
        platform_dir = sdk/'platform/windows'
    else:
        flags += ['-fPIC', '-fvisibility=hidden', '-DUNIX_ENABLED', '-DLINUXBSD_ENABLED']
        platform_dir = sdk/'platform/linuxbsd'
    fixture.run('build-cpp-client', [tool('g++'), *flags, '-I', str(sdk), '-I', str(platform_dir),
                                    '-c', str(cpp), '-o', str(output)], timeout=180)
    if fixture.run('inspect-cpp-client', [tool('nm'), '-u', str(output)]).strip():
        raise RuntimeError('C++ fixture has unresolved engine symbols')
    # Cargo links a static library by its platform name (.lib for the MSVC target).
    library = fixture.root/('godot_cpp_probe.lib' if windows else 'libgodot_cpp_probe.a')
    fixture.run('archive-cpp-client', [tool('ar'), 'rcs', str(library), str(output)])
    return {'engine_sha256': expected_engine, 'engine_executable': engine.name, 'headers_commit': SOURCE_COMMIT,
            'header_archive_sha256': SOURCE_SHA256, 'compiler': fixture.run('cpp-compiler-version', [tool('g++'), '--version']).splitlines()[0],
            'client_source_sha256': digest(cpp), 'object_sha256': digest(output), 'library_sha256': digest(library)}


if __name__ == '__main__':
    main()
