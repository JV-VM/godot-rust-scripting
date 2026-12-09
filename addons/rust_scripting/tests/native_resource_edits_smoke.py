#!/usr/bin/env python3
"""Real adapter/UID move with native text/binary dependencies, undo and fresh runtime."""
from pathlib import Path
import argparse,hashlib,json,shutil,sys
from qualification_common import Fixture,write_json
SOURCE='''// godot-rust-script
// godot-rust-class: RustMovable
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustNodeScript,ScriptMethod};
#[derive(Default)]pub struct Script {count:i64}
impl RustNodeScript for Script {
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"increment",arguments:&[]},ScriptMethod{name:"count",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{match name {"increment"=>{self.count+=1;Some(self.count.to_variant())},"count"=>Some(self.count.to_variant()),_=>None}}
 fn is_editor_tool(&self)->bool{true}
 fn ready(&mut self,owner:&mut Gd<Object>){owner.set_meta("native_move",&91_i64.to_variant());}
}
'''
SEEDS='''extends SceneTree
func _initialize():
 var adapter=load("res://adapter.rs")
 if ResourceSaver.save(adapter,"res://adapter.rs")!=OK:quit(1);return
 var packed=load("res://level.tscn")
 for path in ["res://level.tscn","res://plain.scn","res://compressed.scn"]:
  if ResourceSaver.save(packed,path,ResourceSaver.FLAG_COMPRESS if "compressed" in path else 0)!=OK:quit(1);return
 var other=Resource.new();other.set_meta("value",73)
 if ResourceSaver.save(other,"res://other.tres")!=OK:quit(1);return
 var resource=Resource.new();resource.set_meta("adapter",load("res://adapter.rs"));resource.set_meta("other",other)
 for path in ["res://data.tres","res://data.res"]:
  if ResourceSaver.save(resource,path,ResourceSaver.FLAG_COMPRESS if path.ends_with(".res") else 0)!=OK:quit(1);return
 var graph=Resource.new()
 graph.set_meta("adapter",adapter);graph.set_meta("self_link",graph)
 var graph_error=ResourceSaver.save(graph,"res://graph.rustgraph")
 graph.remove_meta("self_link")
 if graph_error!=OK:quit(1);return
 print("NATIVE_MOVE_SEEDS_PASS");quit(0)
'''
EDITOR='''@tool
extends EditorPlugin
const FILES=["res://level.tscn","res://plain.scn","res://compressed.scn","res://data.tres","res://data.res","res://graph.rustgraph"]
func _enter_tree():call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func settle(plugin):
 for i in range(180):
  await get_tree().process_frame
  if not plugin.get("_filesystem_scan_requested") and not get_editor_interface().get_resource_filesystem().is_scanning():return
func run():
 for i in range(25):await get_tree().process_frame
 var plugin
 for child in get_parent().get_children():
  if child.get_script()!=null and child.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":plugin=child
 if plugin==null:fail("Rust plugin missing");return
 await settle(plugin)
 while plugin.get("_build_thread")!=null:await get_tree().process_frame
 plugin.set_process(false)
 var actions=plugin.get("_editor_actions")
 var script=load("res://adapter.rs")
 var cached_scene=load("res://level.tscn")
 get_editor_interface().edit_script(script)
 for i in range(10):await get_tree().process_frame
 var existing=cached_scene.instantiate();get_tree().root.add_child(existing)
 if existing.call("increment")!=1:fail("Initial live behavior failed");return
 var uid_text=FileAccess.get_file_as_string("res://adapter.rs.uid")
 var uid=ResourceUID.text_to_id(uid_text.strip_edges())
 if uid==ResourceUID.INVALID_ID:fail("Rust source UID missing");return
 var source=FileAccess.get_file_as_string("res://adapter.rs")
 var expected={"res://adapter.rs":source,"res://moved/adapter.rs":null}
 var graph_uid=ResourceLoader.get_resource_uid("res://graph.rustgraph")
 if graph_uid==ResourceUID.INVALID_ID:fail("Graph UID missing before rename");return
 var before={}
 for path in FILES:before[path]=FileAccess.get_sha256(path)
 await actions.apply_edits([{"kind":"rename","old_path":"res://adapter.rs","path":"res://moved/adapter.rs"}],expected,"native adapter move",expected)
 var transaction=actions.get("_last_transaction")
 if transaction==null or not transaction.applied or not transaction.native_backend:fail("Native adapter move failed: "+str(plugin.get("_status").text));return
 if existing.call("count")!=1:fail("File move reset existing Rust behavior");return
 if FileAccess.file_exists("res://adapter.rs") or FileAccess.get_file_as_string("res://moved/adapter.rs.uid")!=uid_text:fail("Rust UID not moved intact");return
 if script.resource_path!="res://moved/adapter.rs" or ResourceUID.get_id_path(uid)!="res://moved/adapter.rs":fail("Native cache/UID identity lost");return
 for path in FILES:
  var found=false
  for dependency in ResourceLoader.get_dependencies(path):
   if String(dependency).contains("res://adapter.rs"):fail("Stale source fallback remained: "+path);return
   if String(dependency).contains("res://moved/adapter.rs"):found=true
  if not found:fail("Moved dependency missing: "+path);return
 if graph_uid!=ResourceLoader.get_resource_uid("res://graph.rustgraph"):fail("Graph UID changed during rename");return
 var live=cached_scene.instantiate();get_tree().root.add_child(live)
 if live.get_meta("native_move",0)!=91:fail("Cached scene lost live script binding");return
 live.free()
 var history=get_undo_redo().get_history_undo_redo(0)
 history.undo()
 if script.resource_path!="res://adapter.rs" or ResourceUID.get_id_path(uid)!="res://adapter.rs" or FileAccess.get_file_as_string("res://adapter.rs.uid")!=uid_text:fail("Native undo lost script/UID identity");return
 for path in FILES:
  if FileAccess.get_sha256(path)!=before[path]:fail("Undo failed exact dependency byte restoration: "+path);return
 history.redo()
 if existing.call("count")!=1:fail("Undo/redo reset existing Rust behavior");return
 if not transaction.applied or script.resource_path!="res://moved/adapter.rs":fail("Native redo failed");return
 var current=FileAccess.get_file_as_bytes("res://data.tres")
 var file=FileAccess.open("res://data.tres",FileAccess.WRITE);file.store_string("external edit");file.close()
 transaction.undo()
 if FileAccess.get_file_as_string("res://data.tres")!="external edit" or not FileAccess.file_exists("res://moved/adapter.rs"):fail("Undo clobbered an external dependency edit");return
 file=FileAccess.open("res://data.tres",FileAccess.WRITE);file.store_buffer(current);file.close()
 await settle(plugin)
 existing.free()
 print("NATIVE_RESOURCE_MOVE_PASS");get_tree().quit(0)
'''
RUNTIME='''extends SceneTree
func _initialize():call_deferred("run")
func run():
 var named=RustMovable.new()
 if named.get_script().resource_path!="res://moved/adapter.rs":push_error("Named class cache retained old source path");quit(1);return
 named.free()
 for path in ["res://level.tscn","res://plain.scn","res://compressed.scn"]:
  var node=load(path).instantiate();root.add_child(node)
  if node.get_meta("native_move",0)!=91:push_error("Moved adapter callback lost");quit(1);return
  node.free()
 for path in ["res://data.tres","res://data.res"]:
  var resource=load(path)
  if resource.get_meta("adapter").resource_path!="res://moved/adapter.rs" or resource.get_meta("other").get_meta("value")!=73:push_error("Resource graph/UID lost");quit(1);return
 var graph=load("res://graph.rustgraph")
 var graph_ok=graph!=null and graph.get_meta("self_link")==graph and graph.get_meta("adapter").resource_path=="res://moved/adapter.rs"
 if graph!=null:graph.remove_meta("self_link")
 if not graph_ok:push_error("Resource graph move lost a reference or cycle");quit(1);return
 print("NATIVE_MOVED_RUNTIME_PASS");quit(0)
'''
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--engine-record',required=True,type=Path);a=p.parse_args();f=Fixture(a.output)
 record=json.loads(a.engine_record.read_text(encoding='utf-8'));manifest=json.loads((f.addon/'engine/4.7.2-contracts-v2/manifest.json').read_text(encoding='utf-8'))
 engine_sha=hashlib.sha256(Path(f.godot).read_bytes()).hexdigest()
 if record.get('binary_sha256')!=engine_sha or record.get('patch_sha256')!=manifest['patch_sha256'] or record.get('source_commit')!=manifest['upstream_commit']:raise RuntimeError('Native engine/source/patch record mismatch')
 shutil.copy2(a.engine_record,f.root/'engine-build.json')
 f.provenance.update(engine_profile=manifest['profile'],engine_source_commit=manifest['upstream_commit'],engine_patch_sha256=manifest['patch_sha256'],engine_sha256=engine_sha)
 f.write('adapter.rs',SOURCE);f.write('moved/.gdkeep','')
 f.write('level.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://adapter.rs" id="1"]\n[node name="Actor" type="Node"]\nscript=ExtResource("1")\n')
 f.build();f.write('seeds.gd',SEEDS)
 text=f.run('seeds',[f.godot,'--headless','--path',str(f.project),'--script','res://seeds.gd'])
 if 'NATIVE_MOVE_SEEDS_PASS' not in text or '\nERROR:' in text:raise RuntimeError(text[-5000:])
 f.editor_probe(EDITOR);text=f.run('editor',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=180)
 if 'NATIVE_RESOURCE_MOVE_PASS' not in text or '\nERROR:' in text or 'SCRIPT ERROR:' in text:raise RuntimeError(text[-7000:])
 # Fresh build/process proves the original source map is not masking the move.
 f.build();f.write('moved-runtime.gd',RUNTIME)
 text=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://moved-runtime.gd'])
 if 'NATIVE_MOVED_RUNTIME_PASS' not in text or '\nERROR:' in text or 'SCRIPT ERROR:' in text:raise RuntimeError(text[-5000:])
 checks=['native-source-move','uid-sidecar-preserved','native-uid-cache','native-script-cache','native-text-dependencies','native-binary-dependencies','native-compressed-dependencies','graph-dependencies-preserve-uid-and-cycle','unrelated-resource-identity','native-editor-undo-redo','dependency-byte-undo','external-edit-preservation','isolated-native-no-author-load','fresh-moved-runtime','live-behavior-state-preserved']
 write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'engine_evidence':{'file':'engine-build.json','sha256':hashlib.sha256((f.root/'engine-build.json').read_bytes()).hexdigest()},'contract_assertions':[{'id':'feature.resource-operation-edits','status':'pass','delivery':'workflow','checks':checks}], 'limits':['This probe covers native moves only (text format 3, binary format 6 and .rustgraph). Extended operations and cancellation require the separate workspace probes; arbitrary custom loaders remain unsupported.']})
 print('Native adapter move, dependency identities, UID cache, undo/redo and fresh process: PASS')
if __name__=='__main__':main()
