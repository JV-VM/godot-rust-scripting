#!/usr/bin/env python3
"""Test Rust lifecycle, real input dispatch, notifications and reflection in Godot."""
import os
from contextlib import nullcontext
import subprocess
import re
from pathlib import Path
import shutil
import tempfile
from batch_semantics_smoke import ADDON, run

SOURCE='''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::{Object, InputEvent};
use crate::bridge::{RustObjectScript, ScriptMethod, ScriptSignal};
use crate::async_scope::AsyncScope;
use godot::register::info::{PropertyInfo, PropertyHintInfo};
use godot::register::info::PropertyHint;
#[derive(Default)]
pub struct Script { scope:AsyncScope, enters: i64, exits: i64, ready_count: i64, inputs: i64, unhandled: i64, keys: i64, notices: i64 }
impl RustObjectScript for Script {
    crate::rust_script_properties!(enters:i64, exits:i64, ready_count:i64, inputs:i64, unhandled:i64, keys:i64, notices:i64);
    fn property_info(&self, name:&str)->Option<PropertyInfo> {
        if name!="enters" { return None }
        let mut info=PropertyInfo::new_export::<i64>(name);
        info.hint_info=PropertyHintInfo { hint:PropertyHint::RANGE, hint_string:"0,100,1".into() };
        Some(info)
    }
    fn methods(&self)->Vec<ScriptMethod> {vec![ScriptMethod { name:"add", arguments:&["left","right"] }]}
    fn method_argument_types(&self,_name:&str)->Vec<VariantType> { vec![VariantType::INT,VariantType::INT] }
    fn method_return_type(&self,_name:&str)->VariantType { VariantType::INT }
    fn method_default_arguments(&self,_name:&str)->Vec<Variant> { vec![7_i64.to_variant()] }
    fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,args:&[&Variant])->Option<Variant> {
        (name=="add").then(|| (args[0].to::<i64>()+args[1].to::<i64>()).to_variant())
    }
    fn signals(&self)->Vec<ScriptSignal> { vec![ScriptSignal { name:"changed_value", arguments:&["value"] }] }
    fn signal_argument_types(&self,_name:&str)->Vec<VariantType> { vec![VariantType::INT] }
    fn constants(&self)->godot::builtin::VarDictionary { let mut d=godot::builtin::VarDictionary::new();d.set("LIMIT",99);d }
    fn rpc_config(&self)->godot::builtin::VarDictionary {
        let mut cfg=godot::builtin::VarDictionary::new();
        cfg.set("rpc_mode",1);cfg.set("call_local",false);cfg.set("transfer_mode",2);cfg.set("channel",0);
        let mut d=godot::builtin::VarDictionary::new();d.set("add",&cfg);d
    }
    fn enter_tree(&mut self, _owner:&mut Gd<Object>) { self.enters+=1; }
    fn exit_tree(&mut self, _owner:&mut Gd<Object>) { self.exits+=1; }
    fn ready(&mut self, owner:&mut Gd<Object>) {
        self.ready_count+=1;
        let id=owner.instance_id();
        let node=owner.clone().cast::<godot::classes::Node>();
        let mut tree=node.get_tree();
        let timer=tree.create_timer(0.01);
        self.scope.spawn(async move {
            timer.signals().timeout().to_future().await;
            if let Ok(mut owner)=Gd::<Object>::try_from_instance_id(id) { owner.set_meta("async_done", &true.to_variant()); }
        }).unwrap();
    }
    fn input(&mut self, _owner:&mut Gd<Object>, _event:Gd<InputEvent>) { self.inputs+=1; }
    fn unhandled_input(&mut self, _owner:&mut Gd<Object>, _event:Gd<InputEvent>) { self.unhandled+=1; }
    fn unhandled_key_input(&mut self, _owner:&mut Gd<Object>, _event:Gd<InputEvent>) { self.keys+=1; }
    fn notification(&mut self, _owner:&mut Gd<Object>, what:i32, _reversed:bool) { if what==9001 { self.notices+=1; } }
}
'''
PROBE='''extends SceneTree
func check(value:bool, message:String) -> bool:
    if value: return true
    push_error(message)
    quit(1)
    return false
func _initialize():
    call_deferred("run")
func run():
    print("CONTRACT_BEGIN")
    var layered=Node.new()
    layered.set_meta("order", "")
    layered.set_script(load("res://derived.rs"))
    root.add_child(layered)
    layered.notification(9002)
    layered.notification(9002,true)
    root.remove_child(layered)
    if not check(layered.get_meta("order")=="baseenter,childenter,basenotify,childnotify,childnotify,basenotify,childexit,baseexit,","Inheritance lifecycle order wrong"):return
    layered.free()
    print("CONTRACT_INHERITANCE_OK")
    var strict_script=load("res://strict.rs")
    var strict=Node.new();strict.set_script(strict_script)
    var init_info=strict_script.get_script_method_list().filter(func(m):return m.name=="_init")[0]
    if not check(strict.get("enters")==0 and init_info.args.is_empty() and strict.call("add",3)==10,"Implicit constructor queried strict legacy method providers"):return
    strict.free()
    var script=load("res://adapter.rs")
    var constructor=script.get_script_method_list().filter(func(m):return m.name=="_init")[0]
    if not check(constructor.args.is_empty() and constructor.default_args.is_empty() and constructor["return"].type==TYPE_NIL,"Legacy constructor reflected unrelated method metadata"):return
    var node=Node.new()
    node.set_script(script)
    root.add_child(node)
    await process_frame
    if not check(node.get("enters")==1 and node.get("ready_count")==1,"Tree entry callbacks missing"):return
    if not check(node.call("add",3)==10 and node.call("add",3,4)==7,"Default arguments not applied"):return
    print("CONTRACT_DEFAULTS_OK")
    var props=node.get_property_list().filter(func(p):return p.name=="enters")
    if not check(props.size()==1 and props[0].hint==PROPERTY_HINT_RANGE and props[0].hint_string=="0,100,1","Inspector hints missing"):return
    var methods=node.get_method_list().filter(func(m):return m.name=="add")
    if not check(methods.size()==1 and methods[0]["return"].type==TYPE_INT,"Typed methods missing"):return
    var declared=script.get_script_method_list().filter(func(m):return m.name=="add")
    if not check(declared.size()==1 and declared[0].default_args==[7],"Default metadata missing"):return
    if not check(script.get_script_constant_map().get("LIMIT")==99,"Constants missing"):return
    var signals=node.get_signal_list().filter(func(s):return s.name=="changed_value")
    if not check(signals.size()==1 and signals[0].args[0].type==TYPE_INT,"Signal types missing"):return
    node.notification(9001)
    node.notification(9001, true)
    if not check(node.get("notices")==2,"Notifications missing or duplicated"):return
    var control=Control.new()
    control.set_script(load("res://control.rs"))
    root.add_child(control)
    var gui_event=InputEventMouseButton.new()
    control.call("_gui_input", gui_event)
    if not check(control.get("inputs")==1,"GUI input dispatch missing"):return
    control.free()
    if not check(Callable(node,"_input").get_argument_count()==1,"Callback argument counts wrong"):return
    print("CONTRACT_REFLECTION_OK")
    var event=InputEventKey.new()
    event.keycode=KEY_F8
    event.pressed=true
    Input.parse_input_event(event)
    await process_frame
    if not check(node.get("inputs")>0 and node.get("unhandled")>0 and node.get("keys")>0,"Input callbacks missing"):return
    root.remove_child(node)
    if not check(node.get("exits")==1,"Exit callback missing"):return
    root.add_child(node)
    if not check(node.get("enters")==2 and node.get("ready_count")==1,"Reentry lifecycle changed"):return
    print("CONTRACT_TIMER_WAIT")
    await create_timer(0.05).timeout
    if not check(node.has_meta("async_done"),"Scoped timer future did not complete"):return
    var canceled=Node.new()
    canceled.set_script(load("res://cancel.rs"))
    root.add_child(canceled)
    canceled.free()
    var self_free=Node.new()
    self_free.set_script(load("res://self_free.rs"))
    root.add_child(self_free)
    var weak_self=weakref(self_free)
    print("CONTRACT_TIMER_WAIT")
    await create_timer(0.05).timeout
    if not check(not root.has_meta("escaped"),"Dropped behavior retained its future"):return
    if not check(weak_self.get_ref()==null,"Future could not free its owner safely"):return
    node.free()
    var pending=Node.new()
    pending.set_script(load("res://pending.rs"))
    root.add_child(pending)
    await process_frame
    print("RUST_CONTRACTS_PASS")
    quit()
'''

def main():
    env=os.environ.copy()
    godot=env['GODOT_BIN']
    destination=env.get('RUST_CONTRACT_TEST_DIR')
    if destination:Path(destination).mkdir(parents=True,exist_ok=False)
    context=nullcontext(destination) if destination else tempfile.TemporaryDirectory(prefix='rust-contracts-')
    with context as tmp:
        root=Path(tmp);env['GODOT_RUST_SCRIPTING_DIST_DIR']=str(root/'dist')
        run(['python3',str(ADDON/'tools/package_rust_plugin.py')],env)
        addon=next((root/'dist').glob('godot-rust-scripting-v*/addons/rust_scripting'))
        project=root/'project';installed=project/'addons/rust_scripting'
        shutil.copytree(addon,installed)
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust Contracts"\nrun/main_scene="res://main.tscn"\n', encoding='utf-8')
        (project/'adapter.rs').write_text(SOURCE, encoding='utf-8')
        strict=SOURCE.replace('{ vec![VariantType::INT,VariantType::INT] }','{ assert_eq!(_name,"add");vec![VariantType::INT,VariantType::INT] }').replace('{ VariantType::INT }','{ assert_eq!(_name,"add");VariantType::INT }').replace('{ vec![7_i64.to_variant()] }','{ assert_eq!(_name,"add");vec![7_i64.to_variant()] }')
        (project/'strict.rs').write_text(strict, encoding='utf-8')
        inherited='''// godot-rust-script
HEADER
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustObjectScript;
#[derive(Default)] pub struct Script;
fn log(owner:&mut Gd<Object>, message:&str) {
    let old=owner.get_meta("order").try_to::<GString>().unwrap_or_default();
    owner.set_meta("order", &format!("{old}{message},").to_variant());
}
impl RustObjectScript for Script {
    fn enter_tree(&mut self,owner:&mut Gd<Object>) { log(owner,"LABELenter"); }
    fn exit_tree(&mut self,owner:&mut Gd<Object>) { log(owner,"LABELexit"); }
    fn notification(&mut self,owner:&mut Gd<Object>,what:i32,_reversed:bool) { if what==9002 {log(owner,"LABELnotify");} }
}
'''
        (project/'base.rs').write_text(inherited.replace('HEADER','// godot-rust-base: Node').replace('LABEL','base'), encoding='utf-8')
        (project/'derived.rs').write_text(inherited.replace('HEADER','// godot-rust-extends: res://base.rs').replace('LABEL','child'), encoding='utf-8')
        (project/'control.rs').write_text(SOURCE.replace('godot-rust-base: Node','godot-rust-base: Control').replace('    fn input(&mut self,','    fn gui_input(&mut self, _owner:&mut Gd<Object>, _event:Gd<InputEvent>) { self.inputs+=1; }\n    fn input(&mut self,'), encoding='utf-8')
        scoped = '''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object, Node};
use crate::bridge::RustObjectScript;
use crate::async_scope::AsyncScope;
#[derive(Default)] pub struct Script { scope:AsyncScope }
impl RustObjectScript for Script {
    fn ready(&mut self, owner:&mut Gd<Object>) {
        let node=owner.clone().cast::<Node>();
        let mut tree=node.get_tree();
        let id=node.instance_id();
        self.scope.spawn(async move {
            tree.signals().process_frame().to_future().await;
            BODY
        }).unwrap();
    }
}
'''
        (project/'cancel.rs').write_text(scoped.replace('BODY','tree.get_root().set_meta("escaped", &true.to_variant());'), encoding='utf-8')
        (project/'self_free.rs').write_text(scoped.replace('BODY','if let Ok(owner)=Gd::<Node>::try_from_instance_id(id) { owner.free(); }'), encoding='utf-8')
        (project/'pending.rs').write_text(scoped.replace('BODY','let timer=tree.create_timer(60.0); timer.signals().timeout().to_future().await;'), encoding='utf-8')
        (project/'probe.gd').write_text(PROBE, encoding='utf-8')
        # Official release templates can disable command-line script overrides.
        # Execute through a real main scene instead of relying on --script.
        runner=PROBE.replace('extends SceneTree','extends Node').replace('func _initialize():','func _ready():').replace('root.', 'get_tree().root.').replace('await process_frame','await get_tree().process_frame').replace('await create_timer(', 'await get_tree().create_timer(')
        runner=re.sub(r'(?<![.\w])quit\(', 'get_tree().quit(', runner)
        (project/'runner.gd').write_text(runner, encoding='utf-8')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://runner.gd" id="1"]\n[node name="Contracts" type="Node"]\nscript = ExtResource("1")\n', encoding='utf-8')
        run(['python3',str(installed/'rust/build_editor.py')],env)
        shutil.copy2(installed/'rust_scripting.gdextension.template',installed/'rust_scripting.gdextension')
        run([godot,'--headless','--editor','--path',str(project),'--quit-after','100'],env)
        output=run([godot,'--headless','--path',str(project),'--script','res://probe.gd','--quit-after','1000000'],env,timeout=30)
        if 'RUST_CONTRACTS_PASS' not in output or 'panicked' in output:raise RuntimeError(output)
        print('Lifecycle, input, reflection, defaults, signals and scoped async: OK',flush=True)
        if env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            # The contract probe is a SceneTree script; launch it from the export binary.
            preset='[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/release="'+env['GODOT_EXPORT_RELEASE_TEMPLATE']+'"\n'
            (project/'export_presets.cfg').write_text(preset, encoding='utf-8')
            with (project/'project.godot').open('a', encoding='utf-8') as stream:
                stream.write('\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
            binary=root/'export/game.x86_64'
            run(['python3',str(installed/'tools/export_game.py'),'--godot',godot,'--project',str(project),'--os','linux','--arch','x86_64','--preset','Linux','--output',str(binary)],env,timeout=600)
            try:
                output=run([str(binary),'--headless','--quit-after','1000000'],env,timeout=10)
            except subprocess.TimeoutExpired as error:
                partial=(error.stdout or b'').decode(errors='replace') if isinstance(error.stdout,bytes) else (error.stdout or '')
                (root/'release.log').write_text(partial, encoding='utf-8')
                raise RuntimeError('Release timed out:\n'+partial) from error
            (root/'release.log').write_text(output, encoding='utf-8')
            if 'RUST_CONTRACTS_PASS' not in output or 'panicked' in output:raise RuntimeError(output)
            print('Contract fixture in standalone Linux release: OK',flush=True)

if __name__=='__main__': main()
