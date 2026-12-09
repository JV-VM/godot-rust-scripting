#!/usr/bin/env python3
"""Typed authoring, generated handlers and independent pure Cargo code in real Godot."""
import argparse,json,sys,hashlib
from pathlib import Path
from qualification_common import Fixture,write_json, native_library

SOURCE='''// godot-rust-script
// godot-rust-base: Node3D
use godot::prelude::*;
use godot::classes::Object;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script {
 #[export(range="0,100,1",category="Actor",group="Movement")] count:i64,
 #[export] target:Option<Gd<godot::classes::Node>>,
 #[export] assets:Array<Gd<godot::classes::Resource>>,
}
#[crate::rust_script(fields,tool)]
impl Script {
 #[constructor] fn initialize(&mut self,#[default(7)] count:i64)->Result<(),GString>{self.count=count;Ok(())}
 #[func] fn add(&mut self,value:i64,#[default(2)] times:i64)->i64 {self.count+=pure_domain::multiply(value,times);self.count}
 #[func] fn clear(&mut self){self.count=0;}
 #[func] fn factory_name(value:i64)->GString{format!("value:{value}").as_str().into()}
 #[func] fn node_name(&self,#[owner] owner:&mut Gd<godot::classes::Node3D>)->StringName{owner.get_name()}
 #[func] fn set_target(&mut self,target:Option<Gd<godot::classes::Node>>){self.target=target;}
 #[signal] fn changed(value:i64){}
 #[constant] const MAX_COUNT:i64=100;
 #[callback] fn ready(&mut self,_owner:&mut Gd<Object>){self.count+=1;}
}
#[crate::rust_handlers]
impl Script {
 #[func]
 fn _on_signal(
  &mut self,
  value:i64,
 ){self.count=value;}
 #[func] fn _handler_label(&self,#[default(GString::from(r"first\nsecond"))] label:GString)->GString{label}
}
'''
PROBE='''extends SceneTree
var failed:=false
func check(ok:bool,message:String)->void:
 if not ok:failed=true;push_error(message)
func _initialize()->void:
 var script=ResourceLoader.load("res://adapter.rs", "Script", ResourceLoader.CACHE_MODE_IGNORE)
 check(script is RustScript and script.source_code==FileAccess.get_file_as_string("res://adapter.rs"),"native Rust source loader")
 var node=script.instantiate([10])
 var other=script.instantiate([])
 check(node is Node3D,"typed constructor owner")
 check(node.get("count")==10 and other.get("count")==7,"constructor/default/instance isolation")
 check(node.call("add",3)==16,"typed method/default dispatch")
 check(node.call("node_name")==node.name,"checked typed owner")
 check(node.call("_handler_label")=="first\nsecond","multiline handler signature/default survives source mapping")
 check(node.get_method_argument_count("add")==2,"native method arity")
 for expression in ["add()","add(1,2,3)","add('invalid')","set_target(123)","unknown_method()"]:
  var compiled:=Expression.new()
  check(compiled.parse(expression)==OK,"parse negative expression")
  compiled.execute([],node,false)
  check(compiled.has_execute_failed(),"invalid call must fail: "+expression)
 check(node.get("count")==16,"invalid calls preserve state")
 check(node.has_signal("changed"),"derived signal metadata")
 var connected:int=node.connect("changed",Callable(node,"_on_signal"))
 check(connected==OK,"generated handler is callable")
 node.emit_signal("changed",41)
 check(node.get("count")==41,"generated handler receives argument")
 node.call("set_target",other)
 check(node.get("target")==other,"typed nullable object property")
 node.call("set_target",null)
 check(node.get("target")==null,"nil typed object argument")
 node.call("clear")
 check(node.get("count")==0,"void method result")
 check(script.invoke_static("factory_name",[5])=="value:5","typed statics")
 check(script.get_script_constant_map().get("MAX_COUNT")==100,"typed constants")
 var found:=false
 for method in node.get_method_list():
  if method.name=="set_target":
   check(method.args[0].class_name=="Node","object class metadata")
   found=true
 check(found,"native method reflection")
 var property_found:=false
 for prop in node.get_property_list():
  if prop.name=="assets":
   check(prop.type==TYPE_ARRAY and not prop.hint_string.is_empty(),"typed container metadata")
   property_found=true
 check(property_found,"derived properties")
 node.free();other.free()
 if not failed:print("AUTHORING_PASS")
 quit(1 if failed else 0)
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('adapter.rs',SOURCE)
  f.write('pure_domain/Cargo.toml','[package]\nname="pure_domain"\nversion="0.1.0"\nedition="2024"\n')
  f.write('pure_domain/src/lib.rs','pub fn multiply(a:i64,b:i64)->i64{a*b}\n#[test]fn independent(){assert_eq!(multiply(3,2),6);}\n')
  manifest=f.addon/'rust/Cargo.toml';s=manifest.read_text(encoding='utf-8').replace('[dependencies]','[dependencies]\npure_domain={path="../../../pure_domain"}');manifest.write_text(s, encoding='utf-8')
  f.run('pure-core',['cargo','test','--offline','--manifest-path',str(f.project/'pure_domain/Cargo.toml')])
  f.build();f.write('probe.gd',PROBE)
  output=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])
  if 'AUTHORING_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
  native=native_library(f.addon/'rust/staged/debug');digest=hashlib.sha256(native.read_bytes()).hexdigest()
  original=f.project/'adapter.rs'
  bad=SOURCE.replace('self.count=count;Ok(())','let wrong:i64="invalid";self.count=count;Ok(())')
  original.write_text(bad, encoding='utf-8')
  try:f.run('rejected-type-build',[sys.executable,str(f.addon/'rust/build_editor.py'),'--json'])
  except RuntimeError:
   if f.commands[-1].get('exit')!=101 or f.commands[-1].get('timeout'):raise
  else:raise RuntimeError('Invalid typed source unexpectedly compiled')
  messages=[]
  for line in (f.root/'rejected-type-build.log').read_text(encoding='utf-8').splitlines():
   try:item=json.loads(line)
   except ValueError:continue
   if item.get('reason')=='compiler-message' and item['message']['level']=='error':messages.append(item['message'])
  mapping=json.loads((f.addon/'rust/script_map.json').read_text(encoding='utf-8'));mirror=mapping['res://adapter.rs'].split('/')[-1]
  expected_line=next(i for i,line in enumerate(bad.splitlines(),1) if 'let wrong:i64=' in line)
  if not any(span['file_name'].endswith(mirror) and span['line_start']==expected_line for message in messages for span in message['spans']):raise RuntimeError('Type error lost original line/script-map mapping')
  if hashlib.sha256(native.read_bytes()).hexdigest()!=digest:raise RuntimeError('Rejected source replaced the last working library')
  original.write_text(SOURCE, encoding='utf-8')
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':['native-rust-source-loader','typed-metadata','default-arguments','constructor','statics','constants','signals','appended-handlers','typed-owner','nil-and-container-properties','pure-cargo-library','original-source-error-mapping','failed-build-preserves-binary'],
      'contract_assertions': [{'id': 'feature.typed-authoring',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['typed-metadata',
                   'default-arguments',
                   'constructor',
                   'statics',
                   'constants',
                   'signals',
                   'appended-handlers',
                   'typed-owner',
                   'nil-and-container-properties',
                   'pure-cargo-library',
                   'original-source-error-mapping',
                   'failed-build-preserves-binary']},
          {'id':'ScriptExtension._get_constants','status':'pass','delivery':'engine','checks':['constants']},
          {'id':'ResourceFormatLoader._load','status':'pass','delivery':'engine',
           'checks':['native-rust-source-loader']}]})
  print('Typed authoring PASS')
 except Exception as error:write_json(f.root/'result.json',{'status':'fail','error':str(error)});raise
if __name__=='__main__':main()
