#!/usr/bin/env python3
"""Real editor apply/undo/redo of previewed resource operations, with disk guards."""
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from qualification_common import Fixture,write_json, display_args, DISPLAY_NAME

EDITOR='''@tool
extends EditorPlugin
func _enter_tree():call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func run():
 for i in range(25):await get_tree().process_frame
 var plugin
 for child in get_parent().get_children():
  if child.get_script()!=null and child.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":plugin=child
 if plugin==null:fail("Rust plugin missing");return
 while plugin.get("_filesystem_scan_requested") or get_editor_interface().get_resource_filesystem().is_scanning():await get_tree().process_frame
 plugin.set_process(false)
 while plugin.get("_build_thread")!=null:await get_tree().process_frame
 if FileAccess.get_file_as_string("res://recovered.rs")!="before crash":fail("Startup workspace recovery missing");return
 var actions=plugin.get("_editor_actions")
 var opened=load("res://a.rs")
 get_editor_interface().edit_script(opened)
 for i in range(10):await get_tree().process_frame
 if not actions.documents().has("res://a.rs"):fail("Pure Rust tab did not open");return
 var before=FileAccess.get_file_as_string("res://a.rs")
 var expected={"res://a.rs":before,"res://b.rs":null,"res://created.rs":null,"res://deleted.rs":"old module"}
 var edits=[{"kind":"rename","old_path":"res://a.rs","path":"res://b.rs"},{"kind":"create","path":"res://created.rs"},{"path":"res://created.rs","document":2,"line":0,"column":0,"end_line":0,"end_column":0,"new_text":"pub fn created() {}\\n"},{"kind":"delete","path":"res://deleted.rs"}]
 await actions.apply_edits(edits,expected,"resource edit",expected)
 var transaction=actions.get("_last_transaction")
 if transaction==null or not transaction.applied:fail("Resource operation failed: "+str(plugin.get("_status").text));return
 if FileAccess.file_exists("res://a.rs") or not FileAccess.file_exists("res://b.rs") or FileAccess.file_exists("res://deleted.rs") or not FileAccess.file_exists("res://created.rs"):fail("Resource disk state mismatch");return
 if opened.resource_path!="res://b.rs" or not actions.documents().has("res://b.rs"):fail("Open Rust tab did not follow rename");return
 var history=get_undo_redo().get_history_undo_redo(0)
 history.undo()
 if not FileAccess.file_exists("res://a.rs") or FileAccess.file_exists("res://b.rs") or not FileAccess.file_exists("res://deleted.rs") or FileAccess.file_exists("res://created.rs"):fail("Resource undo failed");return
 if opened.resource_path!="res://a.rs":fail("Open Rust tab did not follow undo");return
 history.redo()
 if not FileAccess.file_exists("res://b.rs") or FileAccess.file_exists("res://a.rs"):fail("Resource redo failed");return
 # apply/undo/redo occur in one frame. Coalesce requests even when the
 # plugin's _process is disabled, and never scan inline from a deferred action.
 for i in range(8):plugin._request_filesystem_scan()
 var connections=0
 for entry in get_tree().process_frame.get_connections():
  if entry.callable.get_object()==plugin and entry.callable.get_method()=="_flush_filesystem_scan":connections+=1
 if connections!=1:fail("Filesystem scan requests were not coalesced");return
 for i in range(60):
  await get_tree().process_frame
  if not plugin.get("_filesystem_scan_requested") and not get_editor_interface().get_resource_filesystem().is_scanning():break
 if plugin.get("_filesystem_scan_requested"):fail("Filesystem scan did not drain with plugin processing disabled");return
 var filesystem=get_editor_interface().get_resource_filesystem()
 if filesystem.get_file_type("res://b.rs")!="TextFile" or not filesystem.get_file_type("res://a.rs").is_empty():fail("Incremental filesystem index did not reflect the rename");return
 var file=FileAccess.open("res://b.rs",FileAccess.WRITE);file.store_string("external edit");file.close()
 transaction.undo()
 if FileAccess.get_file_as_string("res://b.rs")!="external edit" or FileAccess.file_exists("res://a.rs"):fail("Guarded undo overwrote later changes");return
 print("RESOURCE_EDIT_CONTRACT_PASS");get_tree().quit(0)
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('a.rs','pub fn a() {}\n');f.write('deleted.rs','old module')
  f.build()
  # Simulate a crash after publication, after the builder has already finished.
  # Only plugin startup can recover this pending transaction before the probe.
  sys.path.insert(0,str(f.addon/'rust'))
  import workspace_transaction as transaction
  f.write('recovered.rs','before crash')
  identity=transaction.apply(f.project,{'before':{'res://recovered.rs':'before crash'},'after':{'res://recovered.rs':'after crash'}})
  journal=transaction.storage(f.project)/(identity+'.json');record=transaction.load(f.project,journal)
  record.update(state='applying',rollback_to='before');transaction.save(journal,record)
  f.editor_probe(EDITOR)
  display=[*display_args(), '--rendering-method','gl_compatibility','--audio-driver','Dummy'] if a.gui else ['--headless']
  text=f.run('editor',[f.godot,*display,'--editor','--path',str(f.project)],timeout=180)
  if 'RESOURCE_EDIT_CONTRACT_PASS' not in text or 'SCRIPT ERROR:' in text or '\nERROR:' in text:raise RuntimeError(text[-7000:])
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'display':DISPLAY_NAME if a.gui else 'headless','checks':['create-file','rename-file','delete-file','ordered-new-file-text-edit','native-editor-undo','native-editor-redo','stale-disk-preservation','startup-crash-recovery','coalesced-safe-filesystem-scan'], 'contract_assertions':[{'id':'feature.safe-workspace-edits','status':'pass','delivery':'workflow',
    'checks':['create-file','rename-file','delete-file','ordered-new-file-text-edit',
              'native-editor-undo','native-editor-redo','stale-disk-preservation','startup-crash-recovery']},
    {'id':'feature.resource-operation-edits','status':'pass','delivery':'workflow',
    'checks':['create-file','rename-file','delete-file','ordered-new-file-text-edit','native-editor-undo',
              'native-editor-redo','stale-disk-preservation','startup-crash-recovery','coalesced-safe-filesystem-scan']}],
  'limit':'Attached/UID-bearing moves/removals use Godot FileSystem; resource operations require saved source snapshots.'})
 except Exception as e:
  write_json(f.root/'result.json',{'status':'fail','error':str(e),'provenance':f.provenance});raise
if __name__=='__main__':main()
