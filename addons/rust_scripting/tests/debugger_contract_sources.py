"""Debugger context fixtures. Explicit snapshots, never arbitrary native stack evaluation."""
BASE=r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod};
#[derive(Default)]pub struct Script {value:i64}
fn helper(owner:&mut Gd<Object>,panic_now:bool) {
    let local=42_i64;
    let _scope=crate::rust_debug_scope!("helper";local);
    let frame=crate::debug::frame(0).unwrap();
    assert_eq!(frame.path,"res://debug_base.rs");
    assert_eq!(frame.method,"helper");
    assert_eq!(crate::debug::expression(0,"local").unwrap(),GString::from("42"));
    assert!(crate::debug::level_count()>=2);
    owner.set_meta("helper_ok",&true.to_variant());
    if panic_now {panic!("debug inheritance panic");}
}
impl RustObjectScript for Script {
    crate::rust_script_properties!(value:i64);
    fn process(&mut self,owner:&mut Gd<Object>,delta:f64) {
        self.value+=1;
        let frame=crate::debug::frame(0).unwrap();
        assert_eq!(frame.path,"res://debug_base.rs");
        assert!(frame.line>0);
        assert_eq!(crate::debug::expression(0,"delta").unwrap(),GString::from("0.25"));
        helper(owner,false);
    }
    fn notification(&mut self,owner:&mut Gd<Object>,what:i32,_reversed:bool){if what==9001 {helper(owner,true);}}
    fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"fail",arguments:&[]}]}
    fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{if name=="fail" {helper(owner,true);}Some(Variant::nil())}
}
'''
CHILD=r'''// godot-rust-script
// godot-rust-extends: res://debug_base.rs
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script {}
'''
CONTROL=r'''// godot-rust-script
// godot-rust-base: Control
use godot::prelude::*;use godot::classes::Object;use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script {value:i64}
impl RustObjectScript for Script {
    crate::rust_script_properties!(value:i64);
    fn has_point(&mut self,owner:&mut Gd<Object>,point:Vector2)->bool {
        assert_eq!(crate::debug::level_count(),1);
        let frame=crate::debug::frame(0).unwrap();
        assert_eq!(frame.path,"res://debug_control.rs");
        assert!(frame.locals.iter().any(|(name,value)|name=="point" && value.to::<Vector2>()==point));
        assert!(frame.members.iter().any(|(name,_)|name=="value"));
        owner.set_meta("typed_frame_ok",&true.to_variant());true
    }
}
'''
CHECK=r'''// godot-rust-script
use godot::prelude::*;use godot::classes::{Object,IScriptLanguageExtension};use crate::bridge::{RustObjectScript,ScriptMethod};
#[derive(Default)]pub struct Script {job:Option<crate::tasks::PoolTask<i64>>,scope:crate::async_scope::AsyncScope}
impl RustObjectScript for Script {
    fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"verify_error",arguments:&[]},ScriptMethod{name:"worker",arguments:&[]},ScriptMethod{name:"future",arguments:&[]},ScriptMethod{name:"verify_worker",arguments:&[]},ScriptMethod{name:"verify_future",arguments:&[]},ScriptMethod{name:"poll",arguments:&[]}]}
    fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{Some(match name {
        "verify_error"=>{
            let language=crate::language().unwrap();let error=language.bind().debug_get_error();
            assert_eq!(error,GString::from("debug inheritance panic"));
            let stack=crate::debug::stack_info();
            // Active frames take precedence. Saved failure inspection is explicit.
            assert!(!stack.is_empty());
            let failure=crate::debug::last_failure_stack();
            assert!(failure.iter().any(|f|f.path=="res://debug_base.rs" && f.method=="helper"));
            true.to_variant()
        },
        "worker"=>{self.job=Some(crate::tasks::spawn(||->i64{panic!("worker debug panic")}).unwrap());Variant::nil()},
        "poll"=>{match self.job.as_mut().unwrap().try_take(){Err(crate::tasks::TaskError::WorkerPanicked)=>true.to_variant(),Ok(None)=>false.to_variant(),other=>panic!("unexpected worker result {other:?}")}},
        "verify_worker"=>{let message=self.job.as_ref().unwrap().diagnostic().unwrap();assert!(message.contains("res://debug_check.rs") && message.contains("worker debug panic"));assert!(crate::debug::error().to_string().contains("worker debug panic"));true.to_variant()},
        "future"=>{self.scope.spawn(async {
            let _scope=crate::rust_debug_scope!("suspended helper");
            let mut first=true;
            std::future::poll_fn(move|cx| {if first {first=false;cx.waker().wake_by_ref();std::task::Poll::Pending}else{std::task::Poll::Ready(())}}).await;
            panic!("future debug panic")
        }).unwrap();Variant::nil()},
        "verify_future"=>{assert!(crate::debug::error().to_string().contains("future debug panic"));assert!(crate::debug::last_failure_stack().iter().any(|f|f.path=="res://debug_check.rs" && f.method.contains("future")));true.to_variant()},
        _=>Variant::nil()
    })}
}
'''
PAYLOAD=r'''// godot-rust-script
use godot::prelude::*;use godot::classes::Object;use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script {payload:Variant}
impl RustObjectScript for Script {
    crate::rust_script_properties!(payload:Variant);
    fn notification(&mut self,_owner:&mut Gd<Object>,what:i32,_reversed:bool) {
        if what==9003 {crate::rust_breakpoint!(self);panic!("payload snapshot panic");}
    }
}
'''
SOURCES={'debug_base.rs':BASE,'debug_child.rs':CHILD,'debug_control.rs':CONTROL,'debug_check.rs':CHECK,'debug_payload.rs':PAYLOAD}
PROBE=r'''extends SceneTree
func check(ok:bool,message:String)->bool:
    if ok:return true
    push_error(message);quit(1);return false
func _initialize():call_deferred("run")
func run():
    var node=Node.new();node.set_script(load("res://debug_child.rs"))
    node.call("_process",0.25)
    if not check(node.get_meta("helper_ok",false) and node.get("value")==1,"Inherited process/helper frame failed"):return
    node.notification(9001)
    var inspector=Node.new();inspector.set_script(load("res://debug_check.rs"));root.add_child(inspector)
    if not check(inspector.call("verify_error"),"Panic stack/error lost"):return
    node.call("_process",0.25)
    if not check(node.get("value")==2,"Panic lost behavior"):return
    var control=Control.new();control.set_script(load("res://debug_control.rs"))
    control.call("_has_point",Vector2(3,4))
    if not check(control.get_meta("typed_frame_ok",false),"Typed callback frame missing"):return
    inspector.call("worker")
    var done=false
    for i in range(1000):
        if inspector.call("poll"):done=true;break
        await process_frame
    if not check(done and inspector.call("verify_worker"),"Worker failure context lost"):return
    inspector.call("future")
    await process_frame;await process_frame;await process_frame;await process_frame
    if not check(inspector.call("verify_future"),"Future failure context lost"):return
    control.call("_has_point",Vector2(3,4))
    var payload=Resource.new();var weak_payload=weakref(payload)
    var holder=Node.new();holder.set_script(load("res://debug_payload.rs"));holder.set("payload",payload)
    holder.notification(9003);holder.free();payload=null
    if not check(weak_payload.get_ref()==null,"Retained error snapshot kept an engine Resource alive"):return
    control.free();node.free();inspector.free()
    print("DEBUGGER_CONTRACT_PASS");quit(0)
'''
