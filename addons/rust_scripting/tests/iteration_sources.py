CORE = '''#[derive(Debug)]
pub struct Actor { pub health: i64, pub mode: Mode }
#[derive(Debug)]
pub enum Mode { Idle, Moving { speed: i64 } }
#[inline(never)]
pub fn inspect(seed: i64) -> i64 {
    let actor = Actor { health: 40 + seed, mode: Mode::Moving { speed: seed } };
    let values = vec![seed, seed + 1, seed + 2];
    std::hint::black_box(&actor); // BREAK_CORE
    std::hint::black_box(&values);
    actor.health + values[1]
}
#[inline(never)]
pub fn panic_probe() { panic!("native debugger panic probe"); }
'''
ADAPTER = '''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustNodeScript;
#[derive(Default)] pub struct Script;
impl RustNodeScript for Script {
    fn ready(&mut self, _owner: &mut Gd<Object>) {
        let value = debug_core::inspect(1); // BREAK_ADAPTER
        godot_print!("NATIVE_CORE_VALUE:{}", value);
        let worker = std::thread::spawn(|| debug_core::inspect(2));
        godot_print!("NATIVE_WORKER_VALUE:{}", worker.join().unwrap());
        let _ = std::panic::catch_unwind(debug_core::panic_probe);
    }
}
'''
SCENE = '''[gd_scene load_steps=3 format=3]
[ext_resource type="Script" path="res://adapter.rs" id="1"]
[ext_resource type="Script" path="res://exit.gd" id="2"]
[node name="DebugAdapter" type="Node"]
script=ExtResource("1")
[node name="Exit" type="Node" parent="."]
script=ExtResource("2")
'''
RUNNER = '''extends SceneTree
func _initialize():
    call_deferred("run")
func run():
    var scene=load("res://main.tscn").instantiate()
    root.add_child(scene)
    print("NATIVE_DEBUG_DONE")
    quit()
'''
