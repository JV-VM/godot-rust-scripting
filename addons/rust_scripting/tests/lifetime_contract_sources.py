"""Engine-owned lifetime and reentrant property fixtures."""
SOURCES={'lifetime.rs':'''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod,ScriptSignal};
#[derive(Default)]pub struct Script{value:i64}
impl RustObjectScript for Script{
 crate::rust_script_properties!(value:i64);
 fn reentrant_property_snapshot(&self)->bool{true}
 fn signals(&self)->Vec<ScriptSignal>{vec![ScriptSignal{name:"sync_event",arguments:&[]}]}
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"mutate",arguments:&[]},ScriptMethod{name:"invalid_write",arguments:&[]},ScriptMethod{name:"ping",arguments:&[]}]}
 fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{
  match name{
   "mutate"=>{self.value=9;owner.emit_signal("sync_event",&[]);self.value=11;},
   "invalid_write"=>owner.set("value",&"bad".to_variant()),"ping"=>{},_=>return None,
  }Some(Variant::nil())
 }
}
''','setter.rs':'''// godot-rust-script
use godot::prelude::*;
use crate::bridge::{RustObjectScript,ExportedProperty};
#[derive(Default)]pub struct Script{counter:i64}
impl RustObjectScript for Script{
 fn exported_properties(&self)->Vec<ExportedProperty>{vec![ExportedProperty{name:"counter",default:0_i64.to_variant()}]}
 fn get_property(&self,name:&str)->Option<Variant>{(name=="counter").then(||self.counter.to_variant())}
 fn set_property(&mut self,name:&str,value:&Variant)->bool{
  if name!="counter"{return false;}let Ok(value)=value.try_to::<i64>() else{return false;};
  if value==99{panic!("expected setter panic");}self.counter=value;true
 }
}
'''}
PROBE='''extends SceneTree
var actor
var observed=-1
var declared=false
var properties_visible=false
var methods_visible=false
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func receive():
    observed=actor.get("value")
    declared=actor.has_method("mutate")
    for p in actor.get_property_list():
        if p.name=="value":properties_visible=true
    for m in actor.get_method_list():
        if m.name=="mutate":methods_visible=true
    actor.set("value",23)
func _initialize():call_deferred("run")
func run():
    actor=Node.new();actor.set_script(load("res://lifetime.rs"));root.add_child(actor);actor.set("value",7)
    actor.connect("sync_event",receive)
    actor.call("mutate")
    if not check(observed==7 and actor.get("value")==23,"Snapshot or deferred reentrant setter ordering failed"):return
    if not check(declared and properties_visible and methods_visible,"Metadata vanished during signal reentrancy"):return
    actor.call("invalid_write")
    if not check(actor.get("value")==23,"Invalid queued property type changed state"):return
    var setter=Node.new();setter.set_script(load("res://setter.rs"));root.add_child(setter)
    setter.set("counter",3);setter.set("counter",99)
    if not check(setter.get("counter")==3,"Setter panic lost the behavior"):return
    setter.set("counter",4)
    if not check(setter.get("counter")==4,"Setter did not recover after panic"):return
    var weak=weakref(actor);actor.queue_free();setter.queue_free();await process_frame
    if not check(weak.get_ref()==null,"Script state retained its owner"):return
    print("LIFETIME_CONTRACT_PASS");quit(0)
'''
