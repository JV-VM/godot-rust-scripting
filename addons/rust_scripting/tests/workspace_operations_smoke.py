#!/usr/bin/env python3
"""Real editor chained moves, autoloads, safe deletion and additional references."""
import argparse,sys,json,hashlib,shutil
from pathlib import Path
from qualification_common import Fixture,write_json
from native_resource_edits_smoke import SOURCE,SEEDS
CHECKS=['async-heartbeat', 'chained-moves', 'autoload-disk-and-live-setting', 'unreferenced-uid-deletion', 'gdscript-reference-adapter', 'live-instance-deletion-refusal', 'referenced-deletion-refusal', 'dependent-buffer-sync', 'extended-byte-undo', 'extended-redo', 'source-permutation', 'swap-uid-cache', 'swap-native-dependencies', 'swap-undo-redo']
EDITOR='''@tool
extends EditorPlugin
func _enter_tree():call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func settle(plugin):
 for i in range(240):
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
 var before=FileAccess.get_file_as_string("res://adapter.rs")
 var unused=FileAccess.get_file_as_string("res://unused.rs")
 var settings=FileAccess.get_sha256("res://project.godot")
 var consumer=load("res://consumer.gd");get_editor_interface().edit_script(consumer)
 for i in range(6):await get_tree().process_frame
 var consumer_before=FileAccess.get_file_as_string("res://consumer.gd")
 var old_uid=FileAccess.get_file_as_string("res://adapter.rs.uid")
 # Referenced and live attached resources must be refused before publication.
 var unused_script=load("res://"+"unused.rs")
 var live=Node.new();live.set_script(unused_script);get_tree().root.add_child(live)
 await actions.apply_edits([{"kind":"delete","path":"res://unused.rs"}],{"res://unused.rs":unused},"refuse live delete",{"res://unused.rs":unused})
 if actions.get("_last_transaction")!=null or not FileAccess.file_exists("res://unused.rs"):fail("Live instance deletion was accepted");return
 live.free()
 var guarded=FileAccess.get_file_as_string("res://guarded.rs")
 await actions.apply_edits([{"kind":"delete","path":"res://guarded.rs"}],{"res://guarded.rs":guarded},"refuse referenced delete",{"res://guarded.rs":guarded})
 if actions.get("_last_transaction")!=null or not FileAccess.file_exists("res://guarded.rs"):fail("Referenced deletion was accepted");return
 var expected={"res://adapter.rs":before,"res://intermediate.rs":null,"res://moved/adapter.rs":null,"res://unused.rs":unused}
 var edits=[{"kind":"rename","old_path":"res://adapter.rs","path":"res://intermediate.rs"},{"kind":"rename","old_path":"res://intermediate.rs","path":"res://moved/adapter.rs"},{"kind":"delete","path":"res://unused.rs"}]
 var beats=0
 var beat=func():set_meta("beats",int(get_meta("beats",0))+1)
 get_tree().process_frame.connect(beat)
 await actions.apply_edits(edits,expected,"complete file operations",expected)
 get_tree().process_frame.disconnect(beat)
 var transaction=actions.get("_last_transaction")
 if transaction==null or not transaction.applied:fail("Extended transaction failed: "+str(plugin.get("_status").text));return
 if int(get_meta("beats",0))<2:fail("Preparation blocked the editor");return
 if FileAccess.file_exists("res://unused.rs") or FileAccess.file_exists("res://unused.rs.uid") or FileAccess.file_exists("res://intermediate.rs"):fail("Deletion/chain final state incorrect");return
 if FileAccess.get_file_as_string("res://moved/adapter.rs.uid")!=old_uid:fail("Chained move lost UID");return
 if ProjectSettings.get_setting("autoload/MoveAuto")!="*res://moved/adapter.rs" or not FileAccess.get_file_as_string("res://project.godot").contains("*res://moved/adapter.rs"):fail("Autoload setting not published");return
 if not FileAccess.get_file_as_string("res://consumer.gd").contains('preload("res://moved/adapter.rs")') or FileAccess.get_file_as_string("res://consumer.gd").contains('preload("res://adapter.rs")'):fail("GDScript dependency not updated");return
 if consumer.source_code!=FileAccess.get_file_as_string("res://consumer.gd"):fail("Dependent buffer/cache not synchronized");return
 var history=get_undo_redo().get_history_undo_redo(0)
 history.undo()
 if not FileAccess.file_exists("res://unused.rs.uid") or FileAccess.get_sha256("res://project.godot")!=settings or FileAccess.get_file_as_string("res://consumer.gd")!=consumer_before:fail("Extended undo was not byte exact");return
 history.redo()
 if FileAccess.file_exists("res://unused.rs") or ProjectSettings.get_setting("autoload/MoveAuto")!="*res://moved/adapter.rs":fail("Extended redo failed");return
 # Swap two existing sources via a temporary endpoint. Final identities must
 # follow the scripts, not the paths, including native dependencies and UIDs.
 history.undo()
 var script_a=ResourceLoader.get_cached_ref("res://adapter.rs")
 var uid_b=FileAccess.get_file_as_string("res://unused.rs.uid")
 var swap_expected={"res://adapter.rs":before,"res://unused.rs":unused,"res://temporary.rs":null}
 await settle(plugin)
 await actions.apply_edits([{"kind":"rename","old_path":"res://adapter.rs","path":"res://temporary.rs"},{"kind":"rename","old_path":"res://unused.rs","path":"res://adapter.rs"},{"kind":"rename","old_path":"res://temporary.rs","path":"res://unused.rs"}],swap_expected,"swap source identities",swap_expected)
 var swapped=actions.get("_last_transaction")
 if swapped==transaction or not swapped.applied:fail("Source permutation failed: "+str(plugin.get("_status").text));return
 if script_a.resource_path!="res://unused.rs" or unused_script.resource_path!="res://adapter.rs":fail("Swap resource cache identities lost");return
 if FileAccess.get_file_as_string("res://unused.rs.uid")!=old_uid or FileAccess.get_file_as_string("res://adapter.rs.uid")!=uid_b:fail("Swap UID sidecars lost");return
 if not FileAccess.get_file_as_string("res://consumer.gd").contains('preload("res://unused.rs")'):fail("Swap dependent reference lost");return
 for native_path in ["res://level.tscn","res://plain.scn","res://compressed.scn","res://data.tres","res://data.res"]:
  var found=false
  for reference in ResourceLoader.get_dependencies(native_path):
   if String(reference).contains("res://unused.rs"):found=true
   if String(reference).contains("res://adapter.rs"):fail("Swap retained old native dependency");return
  if not found:fail("Swap lost native dependency: "+native_path);return
 await settle(plugin)
 if ResourceUID.get_id_path(ResourceUID.text_to_id(old_uid.strip_edges()))!="res://unused.rs" or ResourceUID.get_id_path(ResourceUID.text_to_id(uid_b.strip_edges()))!="res://adapter.rs":fail("Filesystem scan lost swap UID bindings");return
 history.undo()
 if FileAccess.get_file_as_string("res://adapter.rs")!=before or FileAccess.get_file_as_string("res://unused.rs")!=unused or consumer.source_code!=consumer_before:fail("Swap undo lost exact sources/cache");return
 history.redo()
 if script_a.resource_path!="res://unused.rs":fail("Swap redo lost cache identity");return
 await settle(plugin)
 print("WORKSPACE_TIMING "+JSON.stringify({"preparation_usec":transaction.preparation_usec,"commit_usec":transaction.commit_usec}))
 print("WORKSPACE_OPERATIONS_PASS");get_tree().quit(0)
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--engine-record',type=Path,required=True);a=p.parse_args();f=Fixture(a.output)
 record=json.loads(a.engine_record.read_text(encoding='utf-8'));manifest=json.loads((f.addon/'engine/4.7.2-contracts-v2/manifest.json').read_text(encoding='utf-8'));engine_sha=hashlib.sha256(Path(f.godot).read_bytes()).hexdigest()
 if record.get('binary_sha256')!=engine_sha or record.get('patch_sha256')!=manifest['patch_sha256'] or record.get('source_commit')!=manifest['upstream_commit']:raise RuntimeError('Native engine/source/patch record mismatch')
 shutil.copy2(a.engine_record,f.root/'engine-build.json');f.provenance.update(engine_profile=manifest['profile'],engine_source_commit=manifest['upstream_commit'],engine_patch_sha256=manifest['patch_sha256'],engine_sha256=engine_sha)
 f.write('adapter.rs',SOURCE);f.write('unused.rs',SOURCE.replace('RustMovable','RustUnused').replace('fn is_editor_tool(&self)->bool{true}','fn is_editor_tool(&self)->bool{false}'))
 f.write('guarded.rs',SOURCE.replace('RustMovable','RustGuarded').replace('fn is_editor_tool(&self)->bool{true}','fn is_editor_tool(&self)->bool{false}'));f.write('reference.gd','extends Node\nconst Guard=preload("res://guarded.rs")\n')
 f.write('moved/.gdkeep','');f.config+='[autoload]\nMoveAuto="*res://adapter.rs"\n';f.write('project.godot',f.config)
 f.write('level.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://adapter.rs" id="1"]\n[node name="Actor" type="Node"]\nscript=ExtResource("1")\n');f.build()
 f.write('seeds.gd',SEEDS.replace(' var packed=load', ' if ResourceSaver.save(load("res://"+"unused.rs"),"res://unused.rs")!=OK:quit(1);return\n var packed=load'))
 f.run('seeds',[f.godot,'--headless','--path',str(f.project),'--script','res://seeds.gd'])
 (f.project/'seeds.gd').unlink();(f.project/'seeds.gd.uid').unlink(missing_ok=True)
 f.write('consumer.gd','extends Node\nconst Adapter=preload("res://adapter.rs")\n# keep res://adapter.rs in this comment\n')
 f.editor_probe(EDITOR);output=f.run('editor',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=180)
 if 'WORKSPACE_OPERATIONS_PASS' not in output or '\nERROR:' in output or 'SCRIPT ERROR:' in output:raise RuntimeError(output[-7000:])
 write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'engine_evidence':{'file':'engine-build.json','sha256':hashlib.sha256((f.root/'engine-build.json').read_bytes()).hexdigest()},'timing':json.loads(next(line.removeprefix('WORKSPACE_TIMING ') for line in output.splitlines() if line.startswith('WORKSPACE_TIMING '))),'checks':CHECKS,'contract_assertions':[{'id':'feature.resource-operation-edits','status':'pass','delivery':'workflow','checks':CHECKS}]})
 print('Extended native file operations and editor responsiveness: PASS')
if __name__=='__main__':main()
