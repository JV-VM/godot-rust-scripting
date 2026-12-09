#!/usr/bin/env python3
"""Real Inspector widgets, inert storage, UID moves and native signal generation."""
import argparse,sys,hashlib,json
from pathlib import Path
from qualification_common import ADDON,Fixture,write_json, display_args, driver_args, DISPLAY_NAME, native_library
from native_language_editor_smoke import instrument

TOOL='''// godot-rust-script
// godot-rust-base: Node3D
use godot::prelude::*;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script {
 #[export(range="0,100,1",category="Actor",group="Movement")] count:i64,
 #[export] offset:Vector3,
 #[export] target:Option<Gd<godot::classes::Resource>>,
 #[export] numbers:Array<i64>,
}
#[crate::rust_script(fields,tool)]
impl Script {
 #[signal] fn pulse(value:i64){}
 #[callback] fn get_configuration_warnings(&mut self,_owner:&mut Gd<godot::classes::Object>)->PackedStringArray{PackedStringArray::from(&[GString::from("F05 visible warning")])}
}
'''
INERT='''// godot-rust-script
// godot-rust-base: Resource
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ExportedProperty};
#[derive(Default)] pub struct Script;
impl RustObjectScript for Script {
 fn exported_properties(&self)->Vec<ExportedProperty>{vec![ExportedProperty{name:"value",default:7_i64.to_variant()},ExportedProperty{name:"nullable",default:Variant::nil()}]}
 fn get_property(&self,_name:&str)->Option<Variant>{panic!("NON_TOOL_GET_EXECUTED")}
 fn set_property(&mut self,_name:&str,_value:&Variant)->bool{panic!("NON_TOOL_SET_EXECUTED")}
 fn initialize(&mut self,_owner:&mut Gd<Object>,_args:&[&Variant])->Result<(),GString>{panic!("NON_TOOL_INIT_EXECUTED")}
}
'''
RUNTIME='''extends SceneTree
func _initialize():
 var node=load("res://editor_scene.tscn").instantiate()
 node.emit_signal("pulse",63)
 if node.get("count")!=63:push_error("Native generated handler did not dispatch");quit(1);return
 node.free();print("GENERATED_HANDLER_PASS");quit()
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('adapter.rs',TOOL);f.write('inert.rs',INERT)
  f.write('editor_scene.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://adapter.rs" id="1"]\n[node name="EditorAdapter" type="Node3D"]\nscript=ExtResource("1")\n')
  hooks=('can_make_function','find_function','make_function')
  patch=instrument(f,'lib.rs','impl IScriptLanguageExtension for RustScriptLanguage {',hooks) if a.gui else None
  f.build();f.editor_probe((ADDON/'tests/persistence_editor_probe.gd').read_text(encoding='utf-8'))
  prefix=[*display_args(), '--rendering-method','gl_compatibility',*driver_args(), '--audio-driver','Dummy'] if a.gui else ['--headless']
  output=f.run('editor',[f.godot,*prefix,'--editor','--path',str(f.project)],timeout=180)
  if 'PERSISTENCE_EDITOR_PASS' not in output or 'ERROR:' in output or 'NON_TOOL_' in output:raise RuntimeError(output[-6000:])
  editor_output=output
  # The editor saved the native-generated handler at author source, then a new
  # process compiles and executes it. Text reload is not native hot reload.
  f.run('handler-build',[sys.executable,str(f.addon/'rust/build_editor.py')])
  f.write('project.godot',f.config);f.write('handler_probe.gd',RUNTIME)
  output=f.run('handler-runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://handler_probe.gd'])
  if 'GENERATED_HANDLER_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
  # Compiled UID identity also survives a path change across fresh processes.
  # This fixture supplies the already-updated scene reference explicitly; the
  # native editor's dependency rewrite was exercised in the previous process.
  old=f.project/'adapter_moved.rs';new=f.project/'adapter_uid.rs';old.rename(new)
  Path(str(old)+'.uid').rename(Path(str(new)+'.uid'))
  scene=f.project/'editor_scene.tscn';scene.write_text(scene.read_text(encoding='utf-8').replace('adapter_moved.rs','adapter_uid.rs'), encoding='utf-8')
  f.run('uid-rescan',[f.godot,'--headless','--editor','--path',str(f.project),'--import'])
  output=f.run('uid-runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://handler_probe.gd'])
  if 'GENERATED_HANDLER_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
  native=native_library(f.addon/'rust/staged/debug');digest=hashlib.sha256(native.read_bytes()).hexdigest()
  f.write('duplicate.rs',new.read_text(encoding='utf-8'));f.write('duplicate.rs.uid',Path(str(new)+'.uid').read_text(encoding='utf-8'))
  try:f.run('duplicate-uid-rejected',[sys.executable,str(f.addon/'rust/build_editor.py')])
  except RuntimeError:
   if f.commands[-1].get('exit')!=101 or 'Duplicate Rust script UID' not in (f.root/'duplicate-uid-rejected.log').read_text(encoding='utf-8'):raise
  else:raise RuntimeError('Duplicate UID unexpectedly compiled')
  if hashlib.sha256(native.read_bytes()).hexdigest()!=digest:raise RuntimeError('Duplicate UID replaced the working library')
  write_json(f.root/'result.json',{'status':'pass','display':DISPLAY_NAME if a.gui else 'headless','provenance':f.provenance,'checks':['native-inspector-widgets','groups-hints','undo-redo','nil-revert','inert-storage','uid','native-signal-handler','handler-runtime','multi-object','visible-warning','native-file-rename','compiled-uid-new-process','duplicate-uid-rejected'],
      'contract_assertions': [{'id': 'feature.signal-handler-generation',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['native-signal-handler', 'handler-runtime']},
       {'id': 'feature.uid-resource-moves',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['uid',
                   'native-file-rename',
                   'compiled-uid-new-process',
                   'duplicate-uid-rejected']},
       {'id': 'feature.inert-editor-storage',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['inert-storage', 'nil-revert', 'undo-redo', 'multi-object']}]})
  if a.gui:
   report=f.root/'result.json'
   result=json.loads(report.read_text(encoding='utf-8'))
   result['observation_patch_sha256']=patch
   for hook in hooks:
    count=editor_output.splitlines().count('EDITOR_NATIVE lib.rs '+hook)
    if count<1:raise RuntimeError('Native Signals dock did not dispatch '+hook)
    result['contract_assertions'].append({'id':'ScriptLanguageExtension._'+hook,
     'status':'pass','delivery':'engine','checks':['native-signal-handler','handler-runtime'],
     'observed_calls':count})
   write_json(report,result)
 except Exception as error:write_json(f.root/'result.json',{'status':'fail','error':str(error)});raise
if __name__=='__main__':main()
