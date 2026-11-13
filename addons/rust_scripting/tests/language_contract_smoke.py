#!/usr/bin/env python3
"""Exercise language services and built-in Rust resources in a real engine."""
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from qualification_common import Fixture,write_json

EMBEDDED='''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustNodeScript,ScriptMethod};
#[derive(Default)] pub struct Script;
impl RustNodeScript for Script {
 fn ready(&mut self,owner:&mut Gd<Object>){owner.set_meta("embedded_rust",&73_i64.to_variant());}
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"value",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{(name=="value").then(||73_i64.to_variant())}
}
'''

GLOBAL_DROP='''// godot-rust-script
// godot-rust-base: RefCounted
use godot::prelude::*;
#[derive(Default)]pub struct Script;
impl crate::bridge::RustNodeScript for Script {}
impl Drop for Script {
 fn drop(&mut self) {
  if let Some(value)=crate::language_support::global_constant("ContractAutoload") {
   let mut node=value.to::<Gd<godot::classes::Object>>();
   node.set_meta("global_drop_reentered",&true.to_variant());
  }
 }
}
'''

ADAPTER='''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object,IScriptLanguageExtension};
use godot::builtin::VarArray;
use crate::bridge::{RustNodeScript,ScriptMethod};
#[derive(Default)] pub struct Script;
impl RustNodeScript for Script {
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"contracts",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,_name:&str,_args:&[&Variant])->Option<Variant>{
  let mut lang=crate::language().unwrap();
  assert!(crate::language_support::thread_context_info().get("initialized").unwrap().to::<bool>());
  assert!(crate::language_support::global_constant("ContractAutoload").is_some());
  {
   let mut l=lang.bind_mut();
   l.add_named_global_constant("CONTRACT_NAMED".into(),41_i64.to_variant());
   assert_eq!(crate::language_support::global_constant("CONTRACT_NAMED").unwrap().to::<i64>(),41);
   assert!(!l.get_public_constants().is_empty());
   assert!(l.get_public_functions().len()>=3);
   assert!(l.get_public_annotations().len()>=10);
   let globals=l.debug_get_globals(1,1);
   assert_eq!(globals.get("globals").unwrap().to::<PackedStringArray>().len(),1);
   l.remove_named_global_constant("CONTRACT_NAMED".into());
   assert!(crate::language_support::global_constant("CONTRACT_NAMED").is_none());
   l.profiling_start();l.profiling_set_save_native_calls(false);
  }
  crate::profiling::native_call("ignored",||());
  lang.bind_mut().profiling_set_save_native_calls(true);
  crate::profiling::native_call("Object.get_instance_id",||_owner.instance_id());
  lang.bind_mut().profiling_stop();
  let (tx,rx)=std::sync::mpsc::channel();
  let exited=crate::language_support::thread_context_info().get("exited").unwrap().to::<i64>();
  let callback=Callable::from_sync_fn("RustThreadContract",move |_| {
   tx.send(crate::language_support::thread_context()).unwrap();
  });
  let mut thread=godot::classes::ClassDb::singleton().instantiate("Thread").to::<Gd<Object>>();
  assert_eq!(thread.call("start",&[callback.to_variant()]).to::<i64>(),0);
  thread.call("wait_to_finish",&[]);
  let worker=rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap();
  assert!(worker.depth>0,"Godot thread-enter hook not delivered");
  assert_eq!(crate::language_support::thread_context().depth,0);
  assert!(crate::language_support::thread_context_info().get("exited").unwrap().to::<i64>()>exited);
  let mut script=godot::classes::ResourceLoader::singleton().load("res://global_drop.rs").unwrap();
  let instance=script.call("instantiate",&[VarArray::new().to_variant()]);
  lang.bind_mut().add_named_global_constant("DROP_REENTRY".into(),instance.clone());
  drop(instance);
  let mut autoload=crate::language_support::global_constant("ContractAutoload").unwrap().to::<Gd<Object>>();
  autoload.set_meta("global_drop_reentered",&false.to_variant());
  lang.bind_mut().remove_named_global_constant("DROP_REENTRY".into());
  assert!(autoload.get_meta("global_drop_reentered").to::<bool>(),"RefCounted destructor did not reenter globals");
  Some(true.to_variant())
 }
}
'''

PROBE='''extends SceneTree
func fail(message):
 push_error(message);quit(1)
func _initialize():call_deferred("run")
func run():
 var adapter=load("res://adapter.rs").instantiate([])
 if not adapter.contracts():fail("Language services failed");return
 adapter.free()
 var scene=load("res://inline.tscn").instantiate()
 root.add_child(scene)
 if scene.get_meta("embedded_rust",0)!=73 or scene.value()!=73:fail("Embedded callbacks missing");return
 var script=scene.get_script()
 if not script.is_built_in():fail("Expected native built-in script resource");return
 var code=script.source_code
 if ResourceSaver.save(script,"user://embedded.res")!=OK:fail("Cannot persist embedded Rust");return
 var restored=ResourceLoader.load("user://embedded.res","",ResourceLoader.CACHE_MODE_IGNORE)
 if restored.source_code!=code:fail("Binary source round-trip failed");return
 var node=restored.instantiate([])
 if node.value()!=73:fail("Relocated binary Rust resource lost factory");return
 node.free()
 var resource=load("res://standalone.tres")
 var other=resource.instantiate([])
 if other.value()!=73:fail("Text Rust resource lost factory");return
 other.free();scene.queue_free()
 await process_frame
 print("LANGUAGE_EMBEDDED_CONTRACT_PASS");quit(0)
'''

EDITOR='''@tool
extends EditorPlugin
func _enter_tree():call_deferred("run")
func run():
 for i in range(20):await get_tree().process_frame
 var language
 for i in range(Engine.get_script_language_count()):
  var candidate=Engine.get_script_language(i)
  if candidate.is_class("RustScriptLanguage"):language=candidate
 if language==null:push_error("Rust language missing");get_tree().quit(1);return
 get_editor_interface().get_script_editor().goto_help("class_name:@Rust")
 for i in range(10):await get_tree().process_frame
 var hits=language.call("language_protocol_hits")
 var file=FileAccess.open(OS.get_environment("RUST_LANGUAGE_HITS"),FileAccess.WRITE)
 file.store_string(JSON.stringify(hits));file.close()
 print("LANGUAGE_NATIVE_CATALOG_PASS");get_tree().quit(0)
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
 f=Fixture(a.output)
 try:
  f.write('adapter.rs',ADAPTER)
  f.write('global_drop.rs',GLOBAL_DROP)
  f.write('plain.tscn','[gd_scene format=3]\n[node name="Plain" type="Node"]\n')
  f.write('inline.tscn','[gd_scene load_steps=2 format=3]\n[sub_resource type="RustScript" id="RustScript_inline"]\nrust_source_code = '+json.dumps(EMBEDDED,ensure_ascii=False)+'\n[node name="Inline" type="Node"]\nscript = SubResource("RustScript_inline")\n')
  f.write('standalone.tres','[gd_resource type="RustScript" format=3]\n[resource]\nrust_source_code = '+json.dumps(EMBEDDED,ensure_ascii=False)+'\n')
  f.write('autoload.tscn','[gd_scene format=3]\n[node name="ContractAutoload" type="Node"]\n')
  f.config+='[autoload]\nContractAutoload="*res://autoload.tscn"\n'
  f.write('project.godot',f.config);f.write('probe.gd',PROBE)
  f.build()
  builder=[sys.executable,str(f.addon/'rust/build_editor.py'),'--activate']
  f.run('settle-uid-build',builder)
  f.write('plain.tscn','[gd_scene format=3]\n[node name="EditedPlain" type="Node"]\n')
  text=f.run('plain-scene-build',builder)
  if 'Compiling godot_rust_scripting ' in text:raise RuntimeError('Ordinary scene edit recompiled the Rust crate')
  text=f.run('unchanged-build',builder)
  if 'Compiling godot_rust_scripting ' in text:raise RuntimeError('No-change build recompiled the Rust crate')
  text=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])
  if 'LANGUAGE_EMBEDDED_CONTRACT_PASS' not in text or 'SCRIPT ERROR:' in text or '\nERROR:' in text:raise RuntimeError(text[-6000:])
  f.editor_probe(EDITOR)
  text=f.run('editor-native',[f.godot,'--headless','--editor','--path',str(f.project)],env={**f.env,'RUST_LANGUAGE_HITS':str(f.root/'native-language-hits.json')})
  if 'LANGUAGE_NATIVE_CATALOG_PASS' not in text or 'SCRIPT ERROR:' in text or '\nERROR:' in text:raise RuntimeError(text[-6000:])
  hits=json.loads((f.root/'native-language-hits.json').read_text())
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':['native-autoload-global','language-catalogs','named-global-lifecycle','bounded-debug-globals','native-thread-hooks','embedded-scene-callback','embedded-text-resource','embedded-binary-roundtrip','relocated-embedded-factory','no-change-build','plain-scene-no-rebuild','global-destructor-reentry'],'protocol_calls':'Catalog/admin hooks are exercised via the typed binding trait; native lifecycle delivery is asserted independently.'})
  result=json.loads((f.root/'result.json').read_text());result['native_language_hooks']=hits
  result['contract_assertions']=[{'id':'feature.embedded-rust-scripts','status':'pass','delivery':'workflow','checks':['embedded-scene-callback','embedded-text-resource','embedded-binary-roundtrip','relocated-embedded-factory']},
    {'id':'ScriptLanguageExtension._add_global_constant','status':'pass','delivery':'engine','checks':['native-autoload-global']},
    {'id':'ScriptLanguageExtension._thread_enter','status':'pass','delivery':'engine','checks':['native-thread-hooks']},
    {'id':'ScriptLanguageExtension._thread_exit','status':'pass','delivery':'engine','checks':['native-thread-hooks']}]
  for name in ['_init','_get_public_functions','_get_public_constants','_get_public_annotations']:
   if hits.get(name,0)>0:result['contract_assertions'].append({'id':'ScriptLanguageExtension.'+name,'status':'pass','delivery':'engine','checks':['language-catalogs'],'observed_calls':hits[name]})
  write_json(f.root/'result.json',result)
 except Exception as error:
  write_json(f.root/'result.json',{'status':'fail','error':str(error),'provenance':f.provenance});raise
if __name__=='__main__':main()
