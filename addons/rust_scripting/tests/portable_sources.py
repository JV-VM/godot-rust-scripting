"""Fixtures for independently installed Rust add-on projects."""
SAFETY = '''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object, Node};
use crate::bridge::{RustObjectScript, ScriptMethod};
#[derive(Default)] pub struct Script { mark:i64, exits:i64, enters:i64, observed:i64, cycles:i64, pending_panic:bool }
impl RustObjectScript for Script {
    crate::rust_script_properties!(mark:i64, exits:i64, enters:i64, observed:i64, cycles:i64);
    fn process(&mut self,owner:&mut Gd<Object>,_delta:f64) { if self.pending_panic {self.pending_panic=false;self.mark=33;owner.call("notification",&[9001_i64.to_variant()]);panic!("expected portable callback panic");} }
    fn enter_tree(&mut self,_owner:&mut Gd<Object>) { self.enters+=1; }
    fn exit_tree(&mut self,_owner:&mut Gd<Object>) { self.exits+=1; self.observed=self.mark; }
    fn notification(&mut self,owner:&mut Gd<Object>,what:i32,_reversed:bool) { if what==9001 {self.observed=self.mark;} if what==9002 {self.cycles+=1;owner.call("notification",&[9002_i64.to_variant()]);} }
    fn methods(&self)->Vec<ScriptMethod> { vec![ScriptMethod {name:"detach",arguments:&[]},ScriptMethod {name:"notify",arguments:&[]},ScriptMethod {name:"bounce",arguments:&[]},ScriptMethod {name:"dispose",arguments:&[]},ScriptMethod {name:"replace",arguments:&[]},ScriptMethod {name:"panic_once",arguments:&[]},ScriptMethod {name:"cycle",arguments:&[]}] }
    fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant> {
        match name {
            "detach"=> {let node=owner.clone().cast::<Node>();let mut parent=node.get_parent().unwrap();parent.remove_child(&node);self.mark=11;},
            "notify"=> {owner.call("notification",&[9001_i64.to_variant()]);self.mark=22;},
            "bounce"=> {self.mark+=1;assert!(owner.try_call("bounce",&[]).is_err());},
            "panic_once"=> {self.pending_panic=true;},
            "cycle"=> {owner.call("notification",&[9002_i64.to_variant()]);},
            "dispose"=> owner.clone().cast::<Node>().queue_free(),
            "replace"=> {let mut tree=owner.clone().cast::<Node>().get_tree();tree.change_scene_to_file("res://replacement.tscn");},
            _=>return None,
        }
        Some(Variant::nil())
    }
}
'''
FACTORY = '''// godot-rust-script
// godot-rust-base: BASE
use godot::prelude::*;
use godot::classes::{Object, Engine};
use crate::bridge::{RustObjectScript,ScriptMethod};
fn owner_id(owner:&Gd<Object>)->Variant {owner.instance_id().to_i64().to_variant()}
#[derive(Default)] pub struct Script { value:i64, label:GString }
impl RustObjectScript for Script {
    crate::rust_script_properties!(value:i64,label:GString);
    fn constructor(&self)->ScriptMethod { ScriptMethod { name:"_init",arguments:&["value","label"] } }
    fn method_argument_types(&self,name:&str)->Vec<VariantType> {if name=="_init" {vec![VariantType::INT,VariantType::STRING]}else{vec![VariantType::INT,VariantType::INT]} }
    fn method_default_arguments(&self,name:&str)->Vec<Variant> {if name=="_init" {vec!["default".to_variant()]} else{vec![2_i64.to_variant()]} }
    fn method_return_type(&self,_name:&str)->VariantType {VariantType::INT}
    fn initialize(&mut self,_owner:&mut Gd<Object>,args:&[&Variant])->Result<(),GString> {
        self.value=args[0].to();self.label=args[1].to();
        if self.value<0 {Engine::singleton().set_meta("rust_failed_owner", &owner_id(_owner));return Err("negative value rejected".into());} Ok(())
    }
    fn static_methods(&self)->Vec<ScriptMethod> {vec![ScriptMethod { name:"multiply",arguments:&["a","b"] }]}
    fn call_static(&self,name:&str,args:&[&Variant])->Option<Variant> {(name=="multiply").then(||(args[0].to::<i64>()*args[1].to::<i64>()).to_variant())}
}
'''
NETWORK = '''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object,Node};
use crate::bridge::{RustObjectScript,ScriptMethod};
#[derive(Default)] pub struct Script { sum:i64, acks:i64, authority_calls:i64, sender:i64, text:GString }
impl RustObjectScript for Script {
    crate::rust_script_properties!(sum:i64,acks:i64,authority_calls:i64,sender:i64,text:GString);
    fn methods(&self)->Vec<ScriptMethod> {vec![ScriptMethod{name:"submit",arguments:&["value","text"]},ScriptMethod{name:"ack",arguments:&["sum","authority_calls"]},ScriptMethod{name:"authority_only",arguments:&[]},ScriptMethod{name:"query",arguments:&[]}]}
    fn method_argument_types(&self,name:&str)->Vec<VariantType> {match name {"submit"=>vec![VariantType::INT,VariantType::STRING],"ack"=>vec![VariantType::INT,VariantType::INT],_=>vec![]} }
    fn rpc_config(&self)->godot::builtin::VarDictionary {
        let mut result=godot::builtin::VarDictionary::new();
        for name in ["submit","ack","authority_only","query"] {
            let mut cfg=godot::builtin::VarDictionary::new();
            cfg.set("rpc_mode",if name=="ack" || name=="authority_only" {2}else{1});
            cfg.set("call_local",name=="authority_only");cfg.set("transfer_mode",2);cfg.set("channel",0);
            result.set(name,&cfg);
        }
        result
    }
    fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,args:&[&Variant])->Option<Variant> {
        let node=owner.clone().cast::<Node>();
        match name {
            "submit"=> {self.sum+=args[0].to::<i64>();self.text=args[1].to();self.sender=node.get_multiplayer()?.get_remote_sender_id() as i64;},
            "authority_only"=>self.authority_calls+=1,
            "ack"=> {self.sum=args[0].to();self.authority_calls=args[1].to();self.acks+=1;},
            "query"=> {self.sender=node.get_multiplayer()?.get_remote_sender_id() as i64;},
            _=>return None,
        }
        if name=="submit" || name=="query" {
            owner.call("rpc_id",&[self.sender.to_variant(),"ack".to_variant(),self.sum.to_variant(),self.authority_calls.to_variant()]);
        }
        Some(Variant::nil())
    }
}
'''
SAFETY_PROBE='''extends SceneTree
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func _initialize():call_deferred("run")
func run():
    var node=Node.new();node.set_script(load("res://safety.rs"));root.add_child(node)
    node.call("detach")
    if not check(node.get("exits")==1 and node.get("observed")==11,"Nested exit event was lost or ran before the outer callback ended"):return
    root.add_child(node)
    if not check(node.get("enters")==2,"Reentry was lost"):return
    node.call("notify")
    if not check(node.get("observed")==22,"Nested notification was lost"):return
    node.call("bounce")
    if not check(node.get("mark")==23,"Recursive synchronous call was executed"):return
    node.call("panic_once");await process_frame;await process_frame
    if not check(node.get("mark")==33 and node.get("observed")==22,"Panic lost state or delivered abandoned events"):return
    node.call("cycle")
    if not check(node.get("cycles")==128,"Recursive notifications escaped delivery bound"):return
    node.call("notify")
    if not check(node.get("observed")==22,"Behavior did not recover after panic/recursion"):return
    var weak=weakref(node);node.call("dispose");await process_frame
    if not check(weak.get_ref()==null,"queue_free leaked node"):return
    var scene=Node.new();root.add_child(scene);current_scene=scene
    var changing=Node.new();changing.set_script(load("res://safety.rs"));scene.add_child(changing)
    var old=weakref(changing);changing.call("replace")
    await process_frame;await process_frame
    if not check(old.get_ref()==null and current_scene.name=="Replacement","Scene transition leaked the old script"):return
    print("PORTABLE_SAFETY_PASS");quit()
'''
FACTORY_PROBE='''extends SceneTree
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func _initialize():call_deferred("run")
func run():
    for name in ["resource","reference","node"]:
        var script=load("res://factory_"+name+".rs")
        var a=script.instantiate([41]);var b=script.instantiate([7,"other"])
        if not check(a!=null and b!=null,"Factory failed "+name):return
        if not check(a.get("value")==41 and a.get("label")=="default" and b.get("value")==7,"Factory arguments/defaults lost"):return
        if not check(not a.call("__rust_initialize_once",100,"again"),"Initializer ran twice"):return
        if not check(script.invoke_static("multiply",[6])==12 and script.invoke_static("multiply",[6,3])==18,"Static dispatch failed"):return
        if not check(script.get_static_method_list()[0]["return"].type==TYPE_INT,"Static metadata missing"):return
        if not check(script.instantiate(["bad"])==null and script.instantiate([-1])==null,"Invalid construction accepted"):return
        if not check(not is_instance_id_valid(int(Engine.get_meta("rust_failed_owner"))),"Failed construction leaked its engine object"):return
        if not check(script.invoke_static("missing",[])==null,"Undeclared static accepted"):return
        if a is Node:a.free();b.free()
    print("PORTABLE_FACTORY_PASS");quit()
'''
NETWORK_PROBE='''extends SceneTree
var actor:Node
var peer:ENetMultiplayerPeer
var role:String
var folder:String
var disconnected=false
func fail(message):push_error(message);quit(1)
func write(name,text):
    var file=FileAccess.open(folder.path_join(name),FileAccess.WRITE);file.store_string(text);file.close()
func _initialize():call_deferred("run")
func run():
    var args=OS.get_cmdline_user_args();role=args[0];var port=int(args[1]);folder=args[2]
    actor=Node.new();actor.name="Rpc";actor.set_script(load("res://network.rs"));root.add_child(actor)
    peer=ENetMultiplayerPeer.new()
    var api=root.get_multiplayer()
    if role=="server":
        peer.set_bind_ip("127.0.0.1")
        if peer.create_server(port,2)!=OK:fail("Server creation failed");return
        api.multiplayer_peer=peer
        api.peer_disconnected.connect(on_disconnected)
        actor.rpc_id(1,"authority_only")
        write("server.ready","ready")
    else:
        if peer.create_client("127.0.0.1",port)!=OK:fail("Client creation failed");return
        api.multiplayer_peer=peer
        api.connected_to_server.connect(on_connected)
    await create_timer(10).timeout
    fail("RPC test timeout")
func on_connected():
    actor.rpc_id(1,"submit",21,"typed payload")
    while actor.get("acks")<1:await process_frame
    if actor.get("sum")!=21 or actor.get("authority_calls")!=1:fail("RPC payload/local call failed");return
    actor.rpc_id(1,"authority_only")
    await create_timer(0.15).timeout
    actor.rpc_id(1,"query")
    while actor.get("acks")<2:await process_frame
    if actor.get("authority_calls")!=1:fail("Unauthorized RPC was accepted");return
    write("client.pass","typed RPC, authority rejection and replies OK")
    peer.close()
    print("PORTABLE_RPC_CLIENT_PASS");quit()
func on_disconnected(id):
    if actor.get("sum")!=21 or actor.get("authority_calls")!=1 or actor.get("sender")!=id or actor.get("text")!="typed payload":fail("Server state/sender mismatch");return
    write("server.pass","disconnect observed")
    print("PORTABLE_RPC_SERVER_PASS");quit()
'''
