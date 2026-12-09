#!/usr/bin/env python3
"""Measure spatial audio attenuation from a Rust physics direct-space endpoint."""
from pathlib import Path
import argparse

from qualification_common import Fixture, write_json
from native_physics_manager_smoke import METHODS_3D, SOURCE, install_factory, process_project

SPACE = r'''// godot-rust-script
// godot-rust-base: RustPhysicsSpace3D
use godot::classes::{Area3D, Object};
use godot::prelude::*;
use crate::native_spaces::MotionFractions;
use crate::native_spaces_3d::*;
use std::sync::{Arc, Mutex};

#[derive(Default)]
struct Backend {
    area: Mutex<Option<InstanceId>>,
    far: Mutex<bool>,
}

impl Space3D for Backend {
    fn intersect_ray(&self, _: RayQuery3D) -> Option<RayHit3D> { None }
    fn intersect_point(&self, query: PointQuery3D, capacity: usize) -> Vec<ShapeHit3D> {
        if !query.filter.collide_with_areas || query.filter.collide_with_bodies || capacity == 0 {
            return vec![];
        }
        let Some(area) = self.area.lock().unwrap().and_then(|id| Gd::<Area3D>::try_from_instance_id(id).ok())
        else { return vec![]; };
        let rid = area.get_rid();
        vec![ShapeHit3D { rid, collider: Some(area.upcast()), shape: 0 }]
    }
    fn intersect_shape(&self, _: ShapeQuery3D, _: usize) -> Vec<ShapeHit3D> { vec![] }
    fn cast_motion(&self, _: ShapeQuery3D) -> Option<(MotionFractions, Option<RestHit3D>)> { None }
    fn collide_shape(&self, _: ShapeQuery3D, _: usize) -> Vec<[Vector3; 2]> { vec![] }
    fn rest_info(&self, _: ShapeQuery3D) -> Option<RestHit3D> { None }
    fn closest_point_to_object_volume(&self, object: Rid, point: Vector3) -> Vector3 {
        let area = self.area.lock().unwrap().and_then(|id| Gd::<Area3D>::try_from_instance_id(id).ok());
        if !area.is_some_and(|area| area.get_rid() == object) || point != Vector3::new(0.25, 0.5, 0.0) {
            godot_error!("Spatial audio forwarded the wrong area RID or listener position");
            return point;
        }
        let far = *self.far.lock().unwrap();
        if far {
            godot_print!("AUDIO_CLOSEST_FAR");
            point + Vector3::RIGHT * 25.0
        } else {
            godot_print!("AUDIO_CLOSEST_NEAR");
            point
        }
    }
}

#[derive(Default)]
pub struct Script { backend: Arc<Backend> }

impl crate::bridge::RustObjectScript for Script {
    fn native_space_3d(&self) -> Option<Arc<dyn Space3D>> { Some(self.backend.clone()) }

    fn set_property(&mut self, name: &str, value: &Variant) -> bool {
        match name {
            "listener_area" => *self.backend.area.lock().unwrap() = Some(value.to::<Gd<Area3D>>().instance_id()),
            "outside_radius" => *self.backend.far.lock().unwrap() = value.to::<bool>(),
            _ => return false,
        }
        true
    }
}
'''
SERVER_METHODS = r'''#[virtual_method]
    fn _space_get_direct_state(&self, space: Rid) -> Option<Gd<godot::classes::PhysicsDirectSpaceState3D>> {
        if Some(space) == self.space { self.direct_space.clone() } else { None }
    }

    #[func]
    fn set_direct_space(&mut self, space: Gd<godot::classes::PhysicsDirectSpaceState3D>) {
        self.direct_space = Some(space);
    }
'''
PROBE = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func read_peak(capture):
    var peak = 0.0
    for frame in capture.get_buffer(capture.get_frames_available()):
        peak = maxf(peak, maxf(absf(frame.x), absf(frame.y)))
    return peak

func run():
    root.audio_listener_enable_3d = true
    var listener = Camera3D.new()
    listener.position = Vector3(0.25, 0.5, 0)
    root.add_child(listener)
    listener.make_current()
    AudioServer.add_bus()
    AudioServer.set_bus_name(1, &"Probe")
    var capture = AudioEffectCapture.new()
    capture.buffer_length = 0.5
    AudioServer.add_bus_effect(1, capture)
    var area = Area3D.new()
    area.reverb_bus_enabled = true
    area.reverb_bus_uniformity = 0.8
    area.reverb_bus_amount = 1.0
    area.reverb_bus_name = &"Probe"
    root.add_child(area)
    var backend = load("res://direct.rs").instantiate([])
    backend.set("listener_area", area)
    Engine.get_singleton("PhysicsServer3D").set_direct_space(backend)
    var stream = AudioStreamWAV.new()
    stream.format = AudioStreamWAV.FORMAT_8_BITS
    stream.mix_rate = 22050
    var bytes = PackedByteArray()
    bytes.resize(4096)
    for index in bytes.size():
        bytes[index] = int(sin(index * 0.13) * 64.0) & 255
    stream.data = bytes
    stream.loop_mode = AudioStreamWAV.LOOP_FORWARD
    stream.loop_end = bytes.size()
    var player = AudioStreamPlayer3D.new()
    player.stream = stream
    player.position = Vector3(0.25, 0.5, -1)
    player.max_distance = 10.0
    player.area_mask = 1
    player.bus = &"Probe"
    root.add_child(player)
    player.play()
    await create_timer(0.15).timeout
    capture.clear_buffer()
    await create_timer(0.15).timeout
    var near = read_peak(capture)
    backend.set("outside_radius", true)
    await create_timer(0.30).timeout
    capture.clear_buffer()
    await create_timer(0.15).timeout
    var far = read_peak(capture)
    backend.set("outside_radius", false)
    await create_timer(0.30).timeout
    capture.clear_buffer()
    await create_timer(0.15).timeout
    var restored = read_peak(capture)
    var ok = near > 0.08 and far < 0.001 and restored > 0.08
    print("AUDIO_CLOSEST_RESPONSE ", near, " ", far, " ", restored)
    player.stop()
    await create_timer(0.15).timeout
    player.free()
    area.free()
    listener.free()
    backend.free()
    quit(0 if ok else 1)
'''

CHECK = 'native-audio-attenuation-follows-rust-closest-point'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    install_factory(fixture)
    server = SOURCE.replace('DIM', '3').replace('VectorD', 'Vector3')
    server = server.replace('FIRST_POINT', 'Vector3::ONE').replace('SECOND_POINT', 'Vector3::ZERO')
    server = server.replace('BACKEND_METHODS', METHODS_3D + SERVER_METHODS)
    server = server.replace('    area_pickable: bool,\n    body_pickable: bool,\n',
        '    soft_body: Option<Rid>,\n    body_object: i64,\n'
        '    direct_space: Option<Gd<godot::classes::PhysicsDirectSpaceState3D>>,\n')
    fixture.write('startup_3d.rs', server)
    fixture.write('direct.rs', SPACE)
    fixture.write('probe.gd', PROBE)
    fixture.build()
    process_project(fixture, '3')
    output = fixture.run('spatial-audio', [fixture.godot, '--headless', '--audio-driver', 'Dummy',
        '--path', str(fixture.project), '--script', 'res://probe.gd'],
        env={**fixture.env, 'RUST_NATIVE_PHYSICS_STARTUP': '3'}, timeout=30)
    lines = output.splitlines()
    calls = lines.count('AUDIO_CLOSEST_NEAR') + lines.count('AUDIO_CLOSEST_FAR')
    if not all(marker in output for marker in ('AUDIO_CLOSEST_RESPONSE', 'AUDIO_CLOSEST_NEAR', 'AUDIO_CLOSEST_FAR')):
        raise RuntimeError(output[-4000:])
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) or 'were leaked at exit' in line for line in lines):
        raise RuntimeError(output[-4000:])
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': [CHECK],
        'contract_assertions': [{'id': 'PhysicsDirectSpaceState3DExtension._get_closest_point_to_object_volume',
            'status': 'pass', 'delivery': 'engine', 'checks': [CHECK], 'observed_calls': calls}]})
    print('Native 3D audio attenuation followed Rust closest points')


if __name__ == '__main__':
    main()
