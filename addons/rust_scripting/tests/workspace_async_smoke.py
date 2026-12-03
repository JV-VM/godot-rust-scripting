#!/usr/bin/env python3
"""Real editor cancellation, stale input and shutdown with deterministic worker gates.

Fault instrumentation is installed only in this disposable fixture, after the
canonical archive has been extracted; the production worker has no delay flag.
"""
import argparse,hashlib,json,shutil
from pathlib import Path
from qualification_common import Fixture,write_json
from native_resource_edits_smoke import SOURCE
CHECKS=['responsive-preparation', 'cancel', 'unsaved-buffer-conflict', 'external-source-conflict', 'added-reference-conflict', 'external-settings-conflict', 'external-uid-conflict', 'shutdown-joins-worker', 'no-undo-on-rejection', 'no-prepared-ticket-leak']
GATE='''
# Disposable test instrumentation: hold a completed staged record before return.
_original_build_record=native.build_record
def _gated_build_record(project,plan,godot):
 record=_original_build_record(project,plan,godot)
 (project/'.godot/stage-ready').write_text('ready')
 while (project/'.godot/stage-hold').exists():
  check();time.sleep(.01)
 return record
native.build_record=_gated_build_record
'''
EDITOR='''@tool
extends EditorPlugin
var finished=false
func _enter_tree():call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func write(path,text):
 var file=FileAccess.open(path,FileAccess.WRITE);file.store_string(text);file.close()
func submit(actions,expected):
 await actions.apply_edits([{"kind":"rename","old_path":"res://adapter.rs","path":"res://moved.rs"}],expected,"gated refactor",expected)
 finished=true
func run():
 for i in range(30):await get_tree().process_frame
 var plugin
 for child in get_parent().get_children():
  if child.get_script()!=null and child.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":plugin=child
 if plugin==null:fail("Rust plugin missing");return
 while get_editor_interface().get_resource_filesystem().is_scanning() or plugin.get("_build_thread")!=null:await get_tree().process_frame
 plugin.set_process(false)
 var actions=plugin.get("_editor_actions")
 var script=load("res://adapter.rs");get_editor_interface().edit_script(script)
 for i in range(8):await get_tree().process_frame
 var original=FileAccess.get_file_as_string("res://adapter.rs")
 var settings=FileAccess.get_file_as_string("res://project.godot")
 var uid=FileAccess.get_file_as_string("res://adapter.rs.uid")
 var documents=actions.documents();var edit=documents["res://adapter.rs"].editor
 for scenario in ["cancel","buffer","disk","catalog","settings","autoload-buffer","uid","shutdown"]:
  finished=false;write("res://.godot/stage-hold","hold");DirAccess.remove_absolute("res://.godot/stage-ready")
  submit(actions,{"res://adapter.rs":original,"res://moved.rs":null})
  var deadline=Time.get_ticks_msec()+15000
  var beats=0
  while not FileAccess.file_exists("res://.godot/stage-ready") and not finished and Time.get_ticks_msec()<deadline:
   beats+=1;await get_tree().process_frame
  if finished or beats<2 or not FileAccess.file_exists("res://.godot/stage-ready"):fail("No responsive prepared gate: "+scenario+": "+str(plugin.get("_status").text));return
  if FileAccess.file_exists("res://moved.rs") or FileAccess.get_file_as_string("res://adapter.rs")!=original:fail("Worker published authored files");return
  match scenario:
   "cancel":actions.cancel_file_operation()
   "buffer":edit.text=original+"// unsaved edit\\n"
   "disk":write("res://adapter.rs",original+"// external edit\\n")
   "catalog":write("res://new-reference.gd",'extends Node\\nconst Adapter=preload("res://adapter.rs")\\n')
   "settings":write("res://project.godot",settings+"\\n; external setting edit\\n")
   "autoload-buffer":ProjectSettings.set_setting("autoload/NewAuto","*res://adapter.rs")
   "uid":write("res://adapter.rs.uid","uid://foreign\\n")
   "shutdown":actions.shutdown()
  DirAccess.remove_absolute("res://.godot/stage-hold")
  deadline=Time.get_ticks_msec()+15000
  while not finished and Time.get_ticks_msec()<deadline:await get_tree().process_frame
  if not finished or FileAccess.file_exists("res://moved.rs") or actions.get("_last_transaction")!=null:fail("Cancelled/stale action committed: "+scenario);return
  if scenario=="buffer" and edit.text!=original+"// unsaved edit\\n":fail("Unsaved editor work lost");return
  if scenario=="disk" and FileAccess.get_file_as_string("res://adapter.rs")!=original+"// external edit\\n":fail("External file edit lost");return
  if scenario=="uid" and FileAccess.get_file_as_string("res://adapter.rs.uid")!="uid://foreign\\n":fail("External UID edit lost");return
  if scenario=="settings" and FileAccess.get_file_as_string("res://project.godot")!=settings+"\\n; external setting edit\\n":fail("External settings edit lost");return
  ProjectSettings.set_setting("autoload/NewAuto",null)
  edit.text=original;edit.tag_saved_version();write("res://adapter.rs",original);write("res://project.godot",settings);write("res://adapter.rs.uid",uid)
  DirAccess.remove_absolute("res://new-reference.gd");DirAccess.remove_absolute("res://new-reference.gd.uid")
  var prepared=DirAccess.open("res://.godot/rust_scripting/workspace-prepared")
  if prepared!=null and prepared.get_files().size()!=0:fail("Cancelled ticket leaked: "+scenario);return
  print("WORKSPACE_REJECT_PASS "+scenario)
 print("WORKSPACE_ASYNC_PASS");get_tree().quit(0)
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--engine-record',type=Path,required=True);a=p.parse_args();f=Fixture(a.output)
 record=json.loads(a.engine_record.read_text(encoding='utf-8'));manifest=json.loads((f.addon/'engine/4.7.2-contracts-v2/manifest.json').read_text(encoding='utf-8'));engine_sha=hashlib.sha256(Path(f.godot).read_bytes()).hexdigest()
 if record.get('binary_sha256')!=engine_sha or record.get('patch_sha256')!=manifest['patch_sha256'] or record.get('source_commit')!=manifest['upstream_commit']:raise RuntimeError('Native engine/source/patch record mismatch')
 shutil.copy2(a.engine_record,f.root/'engine-build.json');f.provenance.update(engine_profile=manifest['profile'],engine_source_commit=manifest['upstream_commit'],engine_patch_sha256=manifest['patch_sha256'],engine_sha256=engine_sha)
 f.write('adapter.rs',SOURCE);f.build()
 f.write('seeds.gd','extends SceneTree\nfunc _initialize():\n if ResourceSaver.save(load("res://adapter.rs"),"res://adapter.rs")!=OK:quit(1);return\n quit(0)\n')
 f.run('seeds',[f.godot,'--headless','--path',str(f.project),'--script','res://seeds.gd']);(f.project/'seeds.gd').unlink();(f.project/'seeds.gd.uid').unlink(missing_ok=True)
 helper=f.addon/'rust/workspace_async.py';original=helper.read_text(encoding='utf-8');helper.write_text(original.replace("if __name__=='__main__':",GATE+"\nif __name__=='__main__':"), encoding='utf-8')
 write_json(f.root/'fault-instrumentation.json',{'file':'rust/workspace_async.py','original_sha256':hashlib.sha256(original.encode()).hexdigest(),'instrumented_sha256':hashlib.sha256(helper.read_bytes()).hexdigest(),'purpose':'Hold real staged result to inject cancellation or concurrent user edits before commit.'})
 f.editor_probe(EDITOR);output=f.run('editor',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=180)
 if 'WORKSPACE_ASYNC_PASS' not in output or '\nERROR:' in output or 'SCRIPT ERROR:' in output:raise RuntimeError(output[-7000:])
 write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'engine_evidence':{'file':'engine-build.json','sha256':hashlib.sha256((f.root/'engine-build.json').read_bytes()).hexdigest()},'checks':CHECKS,'contract_assertions':[{'id':'feature.resource-operation-edits','status':'pass','delivery':'workflow','checks':CHECKS}],'fault_instrumentation':'fault-instrumentation.json'})
 print('Async native staging cancellation, concurrent edits and shutdown: PASS')
if __name__=='__main__':main()
