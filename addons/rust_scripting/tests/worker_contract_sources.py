"""Actual Godot WorkerThreadPool jobs; no scene-tree access occurs in workers."""
SOURCE='''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod};
use crate::tasks::{self,PoolTask,OwnerTask,ParallelMap,TaskError};
use std::sync::{Arc,atomic::{AtomicBool,Ordering}};
use std::cell::RefCell;
use std::time::{Duration,Instant};
thread_local! {static GATE:RefCell<Arc<AtomicBool>>=RefCell::new(Arc::new(AtomicBool::new(false)));}
#[derive(Default)]pub struct Script{
 job:Option<PoolTask<i64>>,bound:Option<OwnerTask<i64>>,map:Option<ParallelMap<i64>>,
 started:Arc<AtomicBool>,finished:Arc<AtomicBool>,
 bound_id:i64,result:i64,error:i64,process_ticks:i64,started_value:i64,finished_value:i64,second_poll:i64,
}
impl RustObjectScript for Script{
 crate::rust_script_properties!(result:i64,error:i64,process_ticks:i64,started_value:i64,finished_value:i64,second_poll:i64);
 fn methods(&self)->Vec<ScriptMethod>{["start","cancel","map","map_panic","panic","wrong_thread","wrong_poll","map_cancel","blocking","release_gate","bind","bind_ready","shutdown_task","pending"].iter().map(|name|ScriptMethod{name,arguments:if *name=="bind"||*name=="bind_ready"||*name=="shutdown_task"{&["argument"]}else{&[]}}).collect()}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,args:&[&Variant])->Option<Variant>{
  self.error=0;self.result=0;
  match name{
   "start"=>self.job=Some(tasks::spawn(||42).unwrap()),
   "cancel"=>{let task=tasks::spawn_cancellable(|cancel|{while !cancel.is_cancelled(){std::thread::sleep(Duration::from_millis(1));}0}).unwrap();task.cancel();self.job=Some(task);},
   "panic"=>self.job=Some(tasks::spawn(||->i64{panic!("expected worker panic")}).unwrap()),
   "map"=>self.map=Some(tasks::parallel_map((1_i64..=100).collect(),4,|value|value*value).unwrap()),
   "map_panic"=>self.map=Some(tasks::parallel_map((1_i64..=100).collect(),4,|value|{if value==2{panic!("expected map worker panic");}value}).unwrap()),
   "map_cancel"=>{let mut map=tasks::parallel_map((1_i64..=100).collect(),4,|value|value*value).unwrap();map.cancel();self.map=Some(map);},
   "wrong_poll"=>{let mut task=tasks::spawn(||5_i64).unwrap();self.job=Some(tasks::spawn(move||if matches!(task.try_take(),Err(TaskError::WrongThread)){1}else{0}).unwrap());},
   "wrong_thread"=>self.job=Some(tasks::spawn(||if matches!(tasks::spawn(||0),Err(TaskError::WrongThread)){1}else{0}).unwrap()),
   "blocking"=>{
    let started=self.started.clone();let finished=self.finished.clone();let gate=GATE.with(|gate|gate.borrow().clone());
    self.job=Some(tasks::spawn(move||{started.store(true,Ordering::Release);let deadline=Instant::now()+Duration::from_secs(2);while !gate.load(Ordering::Acquire)&&Instant::now()<deadline{std::thread::sleep(Duration::from_millis(1));}finished.store(true,Ordering::Release);1}).unwrap());
   },
   "release_gate"=>GATE.with(|gate|gate.borrow().store(true,Ordering::Release)),
   "bind"|"bind_ready"=>{
    let ready=name=="bind_ready";let target=args[0].to::<Gd<Object>>();self.bound_id=target.instance_id().to_i64();let started=self.started.clone();let finished=self.finished.clone();
    self.bound=Some(tasks::spawn_for(&target,move|cancel|{started.store(true,Ordering::Release);if ready{return 71;}let deadline=Instant::now()+Duration::from_secs(2);while !cancel.is_cancelled()&&Instant::now()<deadline{std::thread::sleep(Duration::from_millis(1));}finished.store(cancel.is_cancelled(),Ordering::Release);71}).unwrap());
   },
   "shutdown_task"=>{
    let path=args[0].to::<GString>().to_string();let started=self.started.clone();
    self.job=Some(tasks::spawn_cancellable(move|cancel|{started.store(true,Ordering::Release);let deadline=Instant::now()+Duration::from_secs(3);while !cancel.is_cancelled()&&Instant::now()<deadline{std::thread::sleep(Duration::from_millis(1));}std::fs::write(path,if cancel.is_cancelled(){"joined-cancelled"}else{"not-cancelled"}).unwrap();0}).unwrap());
   },
   "pending"=>return Some((tasks::pending_count().unwrap() as i64).to_variant()),
   _=>return None,
  }Some(Variant::nil())
 }
 fn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){
  self.process_ticks+=1;self.started_value=self.started.load(Ordering::Acquire) as i64;self.finished_value=self.finished.load(Ordering::Acquire) as i64;
  if let Some(job)=self.job.as_mut(){
   match job.try_take(){Ok(None)=>{},value=>{match value{Ok(Some(value))=>self.result=value,Err(TaskError::Cancelled)=>self.error=1,Err(TaskError::WorkerPanicked)=>self.error=2,_=>self.error=9};self.second_poll=matches!(job.try_take(),Err(TaskError::AlreadyTaken)) as i64;self.job=None;}}
  }
  if let Some(map)=self.map.as_mut(){
   match map.try_take(){Ok(None)=>{},Ok(Some(values))=>{self.result=if values.iter().enumerate().all(|(i,&value)|value==((i+1)*(i+1)) as i64){values.iter().sum()}else{-1};self.map=None;},Err(TaskError::Cancelled)=>{self.error=1;self.second_poll=matches!(map.try_take(),Err(TaskError::AlreadyTaken)) as i64;self.map=None;},Err(TaskError::WorkerPanicked)=>{self.error=2;self.second_poll=matches!(map.try_take(),Err(TaskError::AlreadyTaken)) as i64;self.map=None;},Err(_)=>{self.error=9;self.map=None;}}
  }
  if let Some(bound)=self.bound.as_mut(){
   match bound.try_take(){Ok(None)=>{},Err(TaskError::OwnerGone)=>{self.error=3;self.bound=None;},Ok(Some((mut owner,value)))=>{if owner.instance_id().to_i64()==self.bound_id {owner.set_meta("worker_result",&value.to_variant());self.result=value;}else{self.error=9;}self.bound=None;},Err(_)=>{self.error=9;self.bound=None;}}
  }
 }
}
'''
PROBE='''extends SceneTree
var shutdown_path=""
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func make_worker():
    var node=Node.new();node.set_script(load("res://worker.rs"));root.add_child(node);return node
func wait_value(node,field,value):
    var limit=Time.get_ticks_msec()+3000
    while node.get(field)!=value and Time.get_ticks_msec()<limit:await process_frame
    return check(node.get(field)==value,"Worker timeout/mismatch: "+field+" expected "+str(value)+" got "+str(node.get(field)))
func _initialize():
    shutdown_path=OS.get_cmdline_user_args()[0];call_deferred("run")
func run():
    var rejected=Node.new();rejected.set_script(load("res://worker.rs"));rejected.process_thread_group=Node.PROCESS_THREAD_GROUP_SUB_THREAD;root.add_child(rejected)
    for i in range(4):await process_frame
    if not check(rejected.get("process_ticks")==0,"Rust behavior ran on a scene sub-thread"):return
    rejected.process_thread_group=Node.PROCESS_THREAD_GROUP_MAIN_THREAD
    for i in range(4):await process_frame
    if not check(rejected.get("process_ticks")>0,"Main-thread callback did not recover after a rejected sub-thread configuration"):return
    rejected.queue_free()
    var worker=make_worker()
    worker.call("start")
    if not await wait_value(worker,"result",42):return
    if not check(worker.get("second_poll")==1,"Result consumed twice"):return
    worker.call("cancel")
    if not await wait_value(worker,"error",1):return
    worker.call("panic")
    if not await wait_value(worker,"error",2):return
    worker.call("map")
    if not await wait_value(worker,"result",338350):return
    worker.call("map_panic")
    if not await wait_value(worker,"error",2):return
    if not check(worker.get("second_poll")==1,"ParallelMap did not become terminal on failure"):return
    worker.call("map_cancel")
    if not await wait_value(worker,"error",1):return
    worker.call("wrong_poll")
    if not await wait_value(worker,"result",1):return
    worker.call("wrong_thread")
    if not await wait_value(worker,"result",1):return
    var blocking=make_worker();blocking.call("blocking")
    if not await wait_value(blocking,"started_value",1):return
    var before=Time.get_ticks_msec();blocking.queue_free();await process_frame;await process_frame
    var elapsed=Time.get_ticks_msec()-before;worker.call("release_gate")
    if not check(elapsed<500,"Deleting a node blocked the main thread waiting for a worker: "+str(elapsed)):return
    for resource_owner in [false,true]:
        var target
        if resource_owner:target=Resource.new();target.set_script(load("res://resource.rs"))
        else:target=Node.new();target.set_script(load("res://lifetime.rs"));root.add_child(target)
        worker.call("bind_ready",target)
        if not await wait_value(worker,"result",71):return
        if not check(target.get_meta("worker_result")==71,"Owner-bound result was not applied through the native main-thread owner"):return
        var id=target.get_instance_id()
        if resource_owner:target=null
        else:target.queue_free();target=null;await process_frame
        if not check(not is_instance_id_valid(id),"Completed OwnerTask retained its Node/Resource"):return
    # The requester disappears; the result handle deliberately lives in a different node.
    for mode in ["free","detach","revision","scene","resource"]:
        var controller=make_worker();var actor
        if mode=="resource":actor=Resource.new();actor.set_script(load("res://resource.rs"))
        else:actor=Node.new();actor.set_script(load("res://lifetime.rs"));root.add_child(actor)
        controller.call("bind",actor)
        if not await wait_value(controller,"started_value",1):return
        if mode=="resource":actor=null
        elif mode=="free":actor.queue_free()
        elif mode=="detach":actor.set_script(null)
        elif mode=="revision":
            var script=actor.get_script();script.source_code+="\\n";script.reload();actor.call("ping")
        else:
            var scene=Node.new();root.add_child(scene);current_scene=scene;root.remove_child(actor);scene.add_child(actor)
            change_scene_to_file("res://replacement.tscn")
        if not await wait_value(controller,"error",3):return
        if not await wait_value(controller,"finished_value",1):return
        if is_instance_valid(actor):actor.queue_free()
        controller.queue_free();await process_frame
    var end=Time.get_ticks_msec()+3000
    while worker.call("pending")!=0 and Time.get_ticks_msec()<end:await process_frame
    if not check(worker.call("pending")==0,"Completed/cancelled tasks were not joined by the pool reaper"):return
    var shutdown=make_worker();shutdown.call("shutdown_task",shutdown_path)
    if not await wait_value(shutdown,"started_value",1):return
    print("WORKER_CONTRACT_PASS");quit(0)
'''
