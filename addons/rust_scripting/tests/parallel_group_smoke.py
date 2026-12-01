#!/usr/bin/env python3
"""Run independent synchronized backends in actual Godot SceneTree thread groups."""
import argparse
from pathlib import Path
from qualification_common import Fixture,write_json

SOURCE=r'''// godot-rust-script
// godot-rust-base: Node2D
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod};
use crate::parallel::{ParallelScript,Context,Scalar};
use std::sync::{Arc,Mutex,Condvar,OnceLock,atomic::{AtomicI64,AtomicBool,Ordering}};
use std::time::Duration;
static GATE:OnceLock<(Mutex<usize>,Condvar)>=OnceLock::new();
#[derive(Default)]struct Backend{ticks:AtomicI64,physics:AtomicI64,worker:AtomicBool,overlap:AtomicBool,first:AtomicBool,context:Mutex<Option<Context>>}
impl Drop for Backend{fn drop(&mut self){if self.ticks.load(Ordering::Relaxed)>0 {assert!(self.context.lock().unwrap().as_ref().unwrap().is_cancelled());eprintln!("PARALLEL_ENDPOINT_DROP");}}}
impl ParallelScript for Backend{
 fn process(&self,ctx:&Context,_delta:f64){
  if !self.first.swap(true,Ordering::Relaxed) && !godot::init::is_main_thread(){
   self.worker.store(true,Ordering::Relaxed);let(lock,wake)=GATE.get_or_init(||(Mutex::new(0),Condvar::new()));
   let mut count=lock.lock().unwrap();*count+=1;wake.notify_all();
   let(count,_)=wake.wait_timeout_while(count,Duration::from_secs(1),|count|*count<2).unwrap();
   self.overlap.store(*count>=2,Ordering::Relaxed);
  }
  *self.context.lock().unwrap()=Some(ctx.clone());
  let value=self.ticks.fetch_add(1,Ordering::Relaxed)+1;
  assert!(ctx.post_meta("parallel_result".into(),Scalar::Int(value)));
  assert!(ctx.post_call("set_position".into(),vec![Scalar::Vector2(Vector2::new(value as f32,2.0))]));
 }
 fn physics_process(&self,_ctx:&Context,_delta:f64){self.physics.fetch_add(1,Ordering::Relaxed);}
}
#[derive(Default)]pub struct Script{backend:Arc<Backend>}
impl RustObjectScript for Script{
 fn parallel_callbacks(&self)->Option<Arc<dyn ParallelScript>>{Some(self.backend.clone())}
 fn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){panic!("legacy process must be bypassed in parallel mode");}
 fn physics_process(&mut self,_owner:&mut Gd<Object>,_delta:f64){panic!("legacy physics must be bypassed in parallel mode");}
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"ping",arguments:&[]},ScriptMethod{name:"queue_old",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{match name{
  "ping"=>Some(true.to_variant()),"queue_old"=>Some(self.backend.context.lock().unwrap().as_ref().unwrap().post_meta("stale_generation".into(),Scalar::Int(91)).to_variant()),_=>None}}
 fn get_property(&self,name:&str)->Option<Variant>{match name{
  "ticks"=>Some(self.backend.ticks.load(Ordering::Relaxed).to_variant()),"physics"=>Some(self.backend.physics.load(Ordering::Relaxed).to_variant()),"worker"=>Some(self.backend.worker.load(Ordering::Relaxed).to_variant()),"overlap"=>Some(self.backend.overlap.load(Ordering::Relaxed).to_variant()),_=>None}}
}
'''

PROBE=r'''extends SceneTree
func check(value:bool,message:String)->bool:
 if not value:push_error(message);quit(1)
 return value
func actor(script,group):
 var node=Node2D.new();node.set_script(script);node.process_thread_group=group;root.add_child(node);return node
func _initialize():run.call_deferred()
func run():
 ProjectSettings.set_setting("rust_scripting/batch_callbacks",OS.get_cmdline_user_args().has("batch"))
 var bare=actor(load("res://bare.rs"),Node.PROCESS_THREAD_GROUP_MAIN_THREAD)
 for i in range(4):await process_frame
 if not check(bare.get("ticks")>0,"Parallel endpoint required legacy callback stubs"):return
 bare.queue_free();await process_frame
 var script=load("res://actor.rs")
 var main=actor(script,Node.PROCESS_THREAD_GROUP_MAIN_THREAD)
 for i in range(4):await process_frame
 if not check(main.get("ticks")>0 and not main.get("worker"),"Main parallel endpoint path failed"):return
 main.queue_free();await process_frame
 var a=actor(script,Node.PROCESS_THREAD_GROUP_SUB_THREAD)
 var b=actor(script,Node.PROCESS_THREAD_GROUP_SUB_THREAD)
 for i in range(8):await process_frame
 if not check(a.get("worker") and b.get("worker") and a.get("overlap") and b.get("overlap"),"Distinct engine thread groups did not overlap"):return
 if not check(a.get("ticks")>1 and b.get("ticks")>1,"Parallel callback state was not updated"):return
 for i in range(4):await physics_frame
 if not check(a.get("physics")>0 and b.get("physics")>0,"Parallel physics callbacks missing"):return
 if not check(a.get_meta("parallel_result",0)>0 and b.get_meta("parallel_result",0)>0,"Value-only main handoff missing"):return
 if not check(a.position.x>0 and b.position.x>0 and a.position.y==2 and b.position.y==2,"SceneTree mutation did not occur through main handoff"):return
 if not check(not root.has_node("RustBatchRuntime"),"Parallel endpoints entered the experimental batch scheduler"):return
 a.call("queue_old");var weak=weakref(a);a.queue_free();await process_frame
 if not check(weak.get_ref()==null,"Parallel endpoint retained its owner"):return
 b.call("queue_old");script.source_code+="\n// parallel revision\n";b.call("ping")
 if not check(b.get("ticks")==0,"Parallel revision reused old backend"):return
 for i in range(4):await process_frame
 if not check(not b.has_meta("stale_generation") and b.get("ticks")>0,"Old generation command applied to replacement"):return
 b.set_script(null);var ticks=b.get_meta("parallel_result",0)
 for i in range(3):await process_frame
 if not check(b.get_meta("parallel_result",0)==ticks,"Detached backend continued delivery"):return
 b.free();print("PARALLEL_GROUP_PASS");quit(0)
'''

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    f=Fixture(p.parse_args().output)
    try:
        f.write('actor.rs',SOURCE)
        bare=SOURCE.replace(' fn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){panic!("legacy process must be bypassed in parallel mode");}\n','').replace(' fn physics_process(&mut self,_owner:&mut Gd<Object>,_delta:f64){panic!("legacy physics must be bypassed in parallel mode");}\n','')
        f.write('bare.rs',bare);f.write('probe.gd',PROBE);f.build()
        for mode in ['individual','batch']:
            output=f.run(mode,[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd','--',mode],timeout=30)
            if 'PARALLEL_GROUP_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-10000:])
            if output.count('PARALLEL_ENDPOINT_DROP')!=5:raise RuntimeError('Parallel state not released/cancelled exactly once')
        checks=['main-endpoint','endpoint-without-legacy-stubs','real-sub-thread-groups',
                'overlapping-engine-workers','physics-groups','value-only-main-handoff',
                'batch-fallback','queued-owner','replacement-generation','detach','cancelled-drop-balance']
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,
                   'contract_assertions':[{'id':'feature.thread-group-dispatch','status':'pass',
                                           'delivery':'workflow','checks':checks}]})
        print('Actual SceneTree parallel groups and generation-bound main handoff PASS')
    except Exception as e:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(e)});raise
if __name__=='__main__':main()
