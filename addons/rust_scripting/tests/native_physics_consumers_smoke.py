#!/usr/bin/env python3
"""Observe Rust physics virtuals through stock resources and the engine tick."""
import argparse
import json
from pathlib import Path

from qualification_common import Fixture, write_json

RUST = r'''// godot-rust-script
// godot-rust-base: PhysicsServerDIMDExtension
use godot::prelude::*;

#[derive(Default)]
pub struct Script {
    shape: Option<Rid>,
    collider: Option<Rid>,
    actor: Option<Rid>,
    actor_id: i64,
    collider_id: i64,
    body_count: usize,
    delivered: bool,
    lifecycle: PackedStringArray,
    deltas: PackedFloat64Array,
}

#[crate::rust_script]
impl Script {
    #[func]
    fn supply_handles(&mut self, shape: Rid, actor: Rid, collider: Rid) {
        self.shape = Some(shape);
        self.actor = Some(actor);
        self.collider = Some(collider);
    }

    #[func]
    fn verified_solver_bias(&self) -> bool { self.delivered }

    #[func]
    fn lifecycle_events(&self) -> PackedStringArray { self.lifecycle.clone() }

    #[func]
    fn lifecycle_deltas(&self) -> PackedFloat64Array { self.deltas.clone() }

    #[virtual_method]
    fn _sync(&mut self) { self.lifecycle.push("sync"); }

    #[virtual_method]
    fn _flush_queries(&mut self) { self.lifecycle.push("flush"); }

    #[virtual_method]
    fn _end_sync(&mut self) { self.lifecycle.push("end-sync"); }

    #[virtual_method]
    fn _step(&mut self, delta: f64) {
        self.lifecycle.push("step");
        self.deltas.push(delta);
    }

    #[virtual_method]
    fn _SHAPE_shape_create(&self) -> Rid { self.shape.unwrap_or(Rid::Invalid) }

    #[virtual_method]
    fn _shape_set_data(&self, _shape: Rid, _value: Variant) {}

    #[virtual_method]
    fn _shape_set_custom_solver_bias(&mut self, shape: Rid, value: f64) {
        self.delivered = Some(shape) == self.shape && value == 0.375;
    }

    #[virtual_method]
    fn _body_create(&mut self) -> Rid {
        self.body_count += 1;
        if self.body_count == 1 { self.actor } else { self.collider }.unwrap_or(Rid::Invalid)
    }

    #[virtual_method]
    fn _body_attach_object_instance_id(&mut self, body: Rid, id: i64) {
        if self.actor == Some(body) {
            self.actor_id = id;
        } else if self.collider == Some(body) {
            self.collider_id = id;
        }
    }

    #[virtual_method]
    fn _body_get_object_instance_id(&self, body: Rid) -> i64 {
        if self.actor == Some(body) { return self.actor_id; }
        if self.collider == Some(body) { return self.collider_id; }
        0
    }

    #[virtual_method]
    fn _body_get_collision_exceptions(&self, body: Rid) -> Array<Rid> {
        if self.actor != Some(body) { return Array::new(); }
        Array::from(&[self.collider.unwrap()][..])
    }

    #[virtual_method]
    fn _body_set_mode(&self, _body: Rid, _mode: i64) {}

    #[virtual_method]
    fn _free_rid(&self, _rid: Rid) {}
}
'''

# MainLoop gives the real physics tick without creating SceneTree worlds tied
# to the default servers. Free all nodes while their test servers are live.
PROBE = r'''extends MainLoop

var checks = {}
var lifecycle = {}
var servers = []
var frame = 0
func check_2d():
    var engine = Engine.get_singleton("PhysicsServer2D")
    var shape_rid = engine.circle_shape_create()
    var actor_rid = engine.body_create()
    var collider_rid = engine.body_create()
    var script = load("res://physical_consumer_2d.rs")
    var server = ClassDB.instantiate("PhysicsServer2DExtension")
    server.set_script(script)
    server.supply_handles(shape_rid, actor_rid, collider_rid)
    var shape = CircleShape2D.new()
    shape.custom_solver_bias = 0.375
    checks["2d-solver-bias-carries-rid-and-value"] = server.verified_solver_bias()
    var actor = StaticBody2D.new()
    var collider = StaticBody2D.new()
    checks["2d-collision-exceptions-resolve-native-body"] = actor.get_collision_exceptions() == [collider] and collider.get_collision_exceptions().is_empty()
    collider.free()
    actor.free()
    shape = null
    for rid in [shape_rid, actor_rid, collider_rid]:
        engine.free_rid(rid)
    servers.append(server)

func check_3d():
    var engine = Engine.get_singleton("PhysicsServer3D")
    var shape_rid = engine.sphere_shape_create()
    var actor_rid = engine.body_create()
    var collider_rid = engine.body_create()
    var script = load("res://physical_consumer_3d.rs")
    var server = ClassDB.instantiate("PhysicsServer3DExtension")
    server.set_script(script)
    server.supply_handles(shape_rid, actor_rid, collider_rid)
    var shape = SphereShape3D.new()
    shape.custom_solver_bias = 0.375
    checks["3d-solver-bias-carries-rid-and-value"] = server.verified_solver_bias()
    var actor = StaticBody3D.new()
    var collider = StaticBody3D.new()
    checks["3d-collision-exceptions-resolve-native-body"] = actor.get_collision_exceptions() == [collider] and collider.get_collision_exceptions().is_empty()
    collider.free()
    actor.free()
    shape = null
    for rid in [shape_rid, actor_rid, collider_rid]:
        engine.free_rid(rid)
    servers.append(server)

func _initialize():
    Engine.physics_ticks_per_second = 120
    check_2d()
    check_3d()

func _process(_delta):
    frame += 1
    if frame < 4:
        return false
    for index in servers.size():
        var server = servers[index]
        var events = server.lifecycle_events()
        var deltas = server.lifecycle_deltas()
        var expected = PackedStringArray()
        for delta in deltas:
            expected.append_array(PackedStringArray(["sync", "flush", "end-sync", "step"]))
        var proof = deltas.size() >= 4 and events == expected and             Array(deltas).all(func(delta): return is_equal_approx(delta, 1.0 / 120.0))
        var dim = str(index + 2) + "d"
        lifecycle[dim] = {"events": Array(events), "deltas": Array(deltas)}
        checks[dim + "-engine-tick-order-and-delta"] = proof
    print("PHYSICS_PROBE " + JSON.stringify({"checks": checks, "lifecycle": lifecycle}))
    return true

func _finalize():
    for server in servers:
        server.free()
    servers.clear()
'''


HOOKS = {
    '_shape_set_custom_solver_bias': 'solver-bias-carries-rid-and-value',
    '_body_get_collision_exceptions': 'collision-exceptions-resolve-native-body',
    '_sync': 'engine-tick-order-and-delta',
    '_flush_queries': 'engine-tick-order-and-delta',
    '_end_sync': 'engine-tick-order-and-delta',
    '_step': 'engine-tick-order-and-delta',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    for dimension, shape in [('2', 'circle'), ('3', 'sphere')]:
        filename = f'physical_consumer_{dimension}d.rs'
        fixture.write(filename, RUST.replace('DIM', dimension).replace('SHAPE', shape))
    fixture.write('physics.gd', PROBE)
    fixture.build()
    output = fixture.run('physics', [fixture.godot, '--headless', '--fixed-fps', '60',
                                     '--path', str(fixture.project), '--script', 'res://physics.gd'], timeout=30)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    observations = json.loads(next(line.removeprefix('PHYSICS_PROBE ') for line in output.splitlines()
                                   if line.startswith('PHYSICS_PROBE ')))
    checks = observations['checks']
    assertions = []
    for dimension in [2, 3]:
        for hook, name in HOOKS.items():
            check = f'{dimension}d-{name}'
            if not checks.get(check):
                raise RuntimeError(f'Native physics consumer returned an unexpected result: {check}')
            assertions.append({'id': f'PhysicsServer{dimension}DExtension.{hook}', 'status': 'pass',
                               'delivery': 'engine', 'checks': [check]})
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': checks, 'contract_assertions': assertions, 'lifecycle': observations['lifecycle']})
    print('Native physics lifecycle and resource contracts observed:', len(assertions))


if __name__ == '__main__':
    main()
