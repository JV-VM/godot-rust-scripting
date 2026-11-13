#!/usr/bin/env python3
"""Native debugger owner pointer, real TCP consumption and stale-origin rejection."""
from pathlib import Path
import argparse, os, sys
from qualification_common import Fixture, write_json
import remote_debug_probe as remote
from debugger_contract_sources import CHILD

SOURCE=r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
use std::cell::RefCell;
thread_local! {static SAVED:RefCell<Option<crate::debug::Origin>>=const {RefCell::new(None)};}
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script {
    fn methods(&self)->Vec<ScriptMethod> {
        ["capture","current","stale"].into_iter().map(|name|ScriptMethod{name,arguments:&[]}).collect()
    }
    fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{
        let _scope=crate::rust_debug_scope!("instance lifetime");
        Some(match name {
            "capture"=>{
                assert!(!crate::debug::instance(0).ptr().is_null());
                assert!(crate::debug::instance(-1).ptr().is_null());
                assert!(crate::debug::instance(i32::MAX).ptr().is_null());
                // Origin is plain owned data, not an Rc, Gd, pointer, or frame guard.
                fn send_sync<T:Send+Sync>(){} send_sync::<crate::debug::Origin>();
                let origin=crate::debug::Origin::capture().unwrap();
                let worker_origin=origin.clone();
                assert!(std::thread::spawn(move || {
                    let _guard=worker_origin.enter("worker query");
                    crate::debug::instance(0).ptr().is_null() && crate::debug::frame(0).is_none()
                }).join().unwrap());
                assert!(!crate::debug::instance(0).ptr().is_null());
                SAVED.with(|saved|*saved.borrow_mut()=Some(origin));true.to_variant()
            },
            "current"=>{
                let origin=SAVED.with(|saved|saved.borrow().clone()).unwrap();
                let _frame=origin.enter("live owner");
                (!crate::debug::instance(0).ptr().is_null()).to_variant()
            },
            "stale"=>{
                let origin=SAVED.with(|saved|saved.borrow().clone()).unwrap();
                let _frame=origin.enter("stale owner");
                crate::debug::instance(0).ptr().is_null().to_variant()
            },
            _=>return None,
        })
    }
}
'''
PROBE=r'''extends SceneTree
func check(value:bool,message:String):
    if not value:push_error(message);quit(1)
    return value
func actor():
    var node=Node.new();node.set_script(load("res://instance.rs"));return node
func _initialize():call_deferred("run")
func run():
    var verifier=actor()
    var node=actor()
    if not check(node.call("capture") and verifier.call("current"),"Live owner pointer missing"):return
    node.set_script(null)
    if not check(verifier.call("stale"),"Detached instance exposed"):return
    node.set_script(load("res://instance.rs"))
    if not check(verifier.call("stale"),"New script on old object matched stale identity"):return
    if not check(node.call("capture") and verifier.call("current"),"Reattached owner missing"):return
    var script=node.get_script();script.source_code+="\n// revision\n"
    node.call("current") # Refresh the behavior generation through the regular call path.
    if not check(verifier.call("stale"),"Old behavior generation exposed after refresh"):return
    if not check(node.call("capture") and verifier.call("current"),"Refreshed owner missing"):return
    node.free()
    if not check(verifier.call("stale"),"Freed instance exposed"):return
    var queued=actor();root.add_child(queued);queued.set_process(false)
    if not check(queued.call("capture"),"Queued fixture capture failed"):return
    queued.queue_free()
    if not check(verifier.call("stale"),"Queued-for-deletion instance exposed"):return
    await process_frame
    if not check(verifier.call("stale"),"Deleted instance exposed"):return
    verifier.free()
    var checker=Resource.new();checker.set_script(load("res://resource-instance.rs"))
    var resource=Resource.new();resource.set_script(load("res://resource-instance.rs"))
    if not check(resource.call("capture") and checker.call("current"),"RefCounted owner missing"):return
    resource.set_script(null)
    if not check(checker.call("stale"),"Detached RefCounted instance exposed"):return
    resource.set_script(load("res://resource-instance.rs"))
    if not check(checker.call("stale"),"Replacement RefCounted matched old identity"):return
    if not check(resource.call("capture"),"RefCounted recapture failed"):return
    var weak=weakref(resource);resource=null
    if not check(weak.get_ref()==null and checker.call("stale"),"Freed Resource retained or exposed"):return
    checker=null
    print("DEBUG_INSTANCE_LIFETIME_PASS");quit(0)
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);args=parser.parse_args()
    f=Fixture(args.output or Path(os.environ['RUST_DEBUG_INSTANCE_DIR']))
    f.write('instance.rs',SOURCE);f.write('resource-instance.rs',SOURCE.replace('godot-rust-base: Node','godot-rust-base: Resource'));f.write('instance.gd',PROBE)
    remote.write_sources(f.project,CHILD)
    f.build()
    output=f.run('lifetime',[f.godot,'--headless','--debug','--path',str(f.project),'--script','res://instance.gd'],timeout=30)
    if 'DEBUG_INSTANCE_LIFETIME_PASS' not in output or 'SCRIPT ERROR' in output or '\nERROR:' in output:raise RuntimeError(output)
    remote.validate(f.root,f.project,f.env)
    import json
    calls=sum(packet[0]=='stack_frame_var' and packet[2][0]=='self' for packet in json.loads((f.root/'remote-transcript.json').read_text()))
    if calls<1:raise RuntimeError('No native debugger owner query observed')
    checks=['native-self-through-tcp','live-instance','invalid-stack-level','detached-instance','replacement-instance','revision-generation','freed-owner','queued-owner','send-sync-origin','worker-query-rejected','refcounted-owner']
    write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'contract_assertions':[
        {'id':'ScriptLanguageExtension._debug_get_stack_level_instance','status':'pass','delivery':'engine','checks':checks,'observed_calls':calls}]})
    print('Native script instance identity, lifetime and real debugger consumption: PASS',flush=True)
if __name__=='__main__':main()
