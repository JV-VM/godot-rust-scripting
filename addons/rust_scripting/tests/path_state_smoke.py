#!/usr/bin/env python3
"""File relocation during individual/batched callbacks preserves state and locations."""
import argparse,sys
from pathlib import Path
from qualification_common import Fixture,write_json
SOURCE='''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object,DirAccess};
use crate::bridge::{RustNodeScript,ScriptMethod};
#[derive(Default)]pub struct Script {ticks:i64}
impl RustNodeScript for Script {
 fn process(&mut self,owner:&mut Gd<Object>,_delta:f64){
  self.ticks+=1;
  if self.ticks==1 {
   assert_eq!(DirAccess::rename_absolute("res://origin.rs","res://destination.rs"),godot::global::Error::OK);
   assert_eq!(DirAccess::rename_absolute("res://origin.rs.uid","res://destination.rs.uid"),godot::global::Error::OK);
   let mut script=owner.get_script().unwrap();script.take_over_path("res://destination.rs");
   NOTIFY_METADATA
  }
 }
 fn methods(&self)->Vec<ScriptMethod>{["ticks","begin_profile","profile_destination"].into_iter().map(|name|ScriptMethod{name,arguments:&[]}).collect()}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{Some(match name {
  "ticks"=>self.ticks.to_variant(),
  "begin_profile"=>{crate::profiling::start();Variant::nil()},
  "profile_destination"=>{
   crate::profiling::stop();
   use godot::classes::native::ScriptLanguageExtensionProfilingInfo;
   let mut buffer=(0..32).map(|_|ScriptLanguageExtensionProfilingInfo{signature:StringName::default(),call_count:0,total_time:0,self_time:0}).collect::<Vec<_>>();
   // SAFETY: this is our own initialized typed buffer, alive for the entire copy.
   let count=unsafe{crate::profiling::copy_to(buffer.as_mut_ptr(),32,false)};
   buffer[..count as usize].iter().any(|sample|sample.signature.to_string()=="res://destination.rs::_process").to_variant()
  },_=>return None})}
}
'''
PROBE='''extends SceneTree
func _initialize():call_deferred("run")
func run():
 var actor=Node.new();actor.set_script(load("res://origin.rs"));root.add_child(actor)
 actor.call("begin_profile")
 for i in range(30):
  await process_frame
  if actor.call("ticks")>=4:break
 if actor.call("ticks")<4 or actor.get_script().resource_path!="res://destination.rs":push_error("Path change reset/stopped Rust behavior");quit(1);return
 if not actor.call("profile_destination"):push_error("Moved callback retained a stale source location");quit(1);return
 actor.free();print("PATH_STATE_PASS");quit(0)
'''
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--native-notification',action='store_true');a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False);reports={}
 for mode in ['individual','batch']:
  f=Fixture(a.output/mode);f.config+='[rust_scripting]\nbatch_callbacks='+('true' if mode=='batch' else 'false')+'\n';f.write('project.godot',f.config)
  f.write('origin.rs',SOURCE.replace('NOTIFY_METADATA','' if a.native_notification else 'script.set_path_cache("res://destination.rs");'));f.write('origin.rs.uid','uid://cabc123\n');f.write('probe.gd',PROBE);f.build()
  text=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])
  if 'PATH_STATE_PASS' not in text or '\nERROR:' in text or 'SCRIPT ERROR:' in text:raise RuntimeError(text[-5000:])
  reports[mode]={'status':'pass','provenance':f.provenance}
 write_json(a.output/'result.json',{'status':'pass','provenance':f.provenance,'checks':['individual-path-state','batch-path-state','individual-source-location','batch-source-location'],'modes':reports})
 print('Path-only callback relocation, behavior state and cold source-location refresh: PASS')
if __name__=='__main__':main()
