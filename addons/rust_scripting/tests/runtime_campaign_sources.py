"""Repeated lifetime, reentrancy and worker generation scenarios (no game code)."""
ACTOR = '''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object,Node};
use crate::bridge::{RustObjectScript,ScriptMethod,ScriptSignal};
use std::sync::atomic::{AtomicI64,Ordering};
static LIVE:AtomicI64=AtomicI64::new(0);
static FUTURES:AtomicI64=AtomicI64::new(0);
struct FutureGuard;impl Drop for FutureGuard{fn drop(&mut self){FUTURES.fetch_sub(1,Ordering::SeqCst);}}
static DROPPED:AtomicI64=AtomicI64::new(0);
pub struct Script {value:i64, armed:bool, scope:crate::async_scope::AsyncScope}
impl Default for Script {fn default()->Self{LIVE.fetch_add(1,Ordering::SeqCst);Self{value:7,armed:false,scope:Default::default()}}}
impl Drop for Script {fn drop(&mut self){LIVE.fetch_sub(1,Ordering::SeqCst);DROPPED.fetch_add(1,Ordering::SeqCst);}}
impl RustObjectScript for Script {
 crate::rust_script_properties!(value:i64);
 fn reentrant_property_snapshot(&self)->bool{true}
 fn signals(&self)->Vec<ScriptSignal>{vec![ScriptSignal{name:"during_callback",arguments:&[]}]}
 fn methods(&self)->Vec<ScriptMethod>{["reenter","arm_self","remove_peer","live","dropped","ping","spawn_future","future_live"].iter().map(|name|ScriptMethod{name,arguments:if *name=="remove_peer"{&["peer"]}else{&[]}}).collect()}
 fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,args:&[&Variant])->Option<Variant>{
  match name {
   "reenter"=>{self.value=9;owner.emit_signal("during_callback",&[]);self.value=11;},
   "arm_self"=>self.armed=true,
   "remove_peer"=>args[0].to::<Gd<Node>>().queue_free(),
   "live"=>return Some(LIVE.load(Ordering::SeqCst).to_variant()),
   "dropped"=>return Some(DROPPED.load(Ordering::SeqCst).to_variant()),
   "future_live"=>return Some(FUTURES.load(Ordering::SeqCst).to_variant()),
   "spawn_future"=>{FUTURES.fetch_add(1,Ordering::SeqCst);let guard=FutureGuard;self.scope.spawn(async move {let _guard=guard;std::future::pending::<()>().await;}).unwrap();},
   "ping"=>{},_=>return None,
  }Some(Variant::nil())
 }
 fn process(&mut self,owner:&mut Gd<Object>,_delta:f64){if self.armed{self.armed=false;owner.clone().cast::<Node>().queue_free();}}
}
'''
RESOURCE = '''// godot-rust-script
// godot-rust-base: Resource
use godot::prelude::*;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script{value:i64}
impl RustObjectScript for Script{crate::rust_script_properties!(value:i64);}
'''
PROBE = '''extends SceneTree
var iterations=128
var seed_value=6060801
var trace:Array[int]=[]
var rng=RandomNumberGenerator.new()
var batch=false
var monitor
var observed=-1
var shutdown_path=""
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func node(path):
    var actor=Node.new();actor.set_script(load(path));return actor
func wait_value(actor,field,value):
    var end=Time.get_ticks_msec()+4000
    while actor.get(field)!=value and Time.get_ticks_msec()<end:await process_frame
    return check(actor.get(field)==value,"timeout "+field+" expected "+str(value))
func _initialize():
    var args=OS.get_cmdline_user_args()
    iterations=int(args[0]);batch=args[1]=="batch";shutdown_path=args[2]
    if args.size()>3:seed_value=int(args[3])
    rng.seed=seed_value
    call_deferred("run")
func receive(actor):
    observed=actor.get("value");actor.set("value",23)
func run():
    ProjectSettings.set_setting("rust_scripting/batch_callbacks",batch)
    monitor=node("res://actor.rs");root.add_child(monitor)
    var drops=monitor.call("dropped")
    for i in range(iterations):
        var scene=Node.new();root.add_child(scene);current_scene=scene
        var actor=node("res://actor.rs");scene.add_child(actor)
        var controller=node("res://worker.rs");root.add_child(controller)
        actor.connect("during_callback",receive.bind(actor));actor.call("reenter")
        if not check(observed==7 and actor.get("value")==23,"reentrant snapshot/write lost at "+str(i)):return
        var peer=node("res://actor.rs");scene.add_child(peer)
        var peer_id=peer.get_instance_id();actor.call("remove_peer",peer);peer=null
        await process_frame;await process_frame
        if not check(not is_instance_id_valid(peer_id),"peer callback survived queued destruction"):return
        actor.call("spawn_future")
        controller.call("bind",actor)
        if not await wait_value(controller,"started_value",1):return
        var actor_id=actor.get_instance_id()
        var branch=rng.randi_range(0,3)
        trace.append(branch)
        match branch:
            0: actor.call("arm_self")
            1: actor.set_script(null)
            2:
                var script=actor.get_script();script.source_code+="\\n";script.reload();actor.call("ping")
            3: change_scene_to_file("res://replacement.tscn")
        if not await wait_value(controller,"error",3):return
        if not await wait_value(controller,"finished_value",1):return
        if is_instance_valid(actor):actor.queue_free()
        if i%8==0:
            controller.call("panic")
            if not await wait_value(controller,"error",2):return
            controller.call("start")
            if not await wait_value(controller,"result",42):return
            var setter=node("res://setter.rs");root.add_child(setter)
            setter.set("counter",3);setter.set("counter",99);setter.set("counter",4)
            if not check(setter.get("counter")==4,"setter did not recover after panic"):return
            setter.queue_free()
        actor=null;controller.queue_free()
        await process_frame;await process_frame
        if not check(not is_instance_id_valid(actor_id),"actor retained after owner invalidation"):return
        if is_instance_valid(current_scene):current_scene.queue_free()
        current_scene=null
        await process_frame;await process_frame
        var resource=Resource.new();resource.set_script(load("res://resource.rs"))
        resource.set("value",i);var resource_id=resource.get_instance_id();resource=null
        if not check(not is_instance_id_valid(resource_id),"Resource retained at "+str(i)):return
        if not check(monitor.call("future_live")==0,"future retained after behavior destruction"):return
        if not check(monitor.call("live")==1,"behavior leak at iteration "+str(i)):return
    if not check(monitor.call("dropped")-drops>=iterations*2,"destruction counters did not advance"):return
    var worker=node("res://worker.rs");root.add_child(worker)
    var end=Time.get_ticks_msec()+4000
    while worker.call("pending")!=0 and Time.get_ticks_msec()<end:await process_frame
    if not check(worker.call("pending")==0,"pool retained completed/cancelled tasks"):return
    worker.call("shutdown_task",shutdown_path)
    if not await wait_value(worker,"started_value",1):return
    print("RUNTIME_CAMPAIGN_JSON:",JSON.stringify({"seed":seed_value,"trace":trace,"iterations":iterations,"batch":batch,"live_baseline":1,"drops":monitor.call("dropped")-drops,"pool_drained":true,"futures_drained":true}))
    quit(0)
'''
