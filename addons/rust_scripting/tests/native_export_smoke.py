#!/usr/bin/env python3
"""Drive Project > Export's real preset list, button and file-selected signal."""
from __future__ import annotations
import argparse,json,os,re,sys,zipfile
from pathlib import Path
from qualification_common import Fixture,write_json, display_args, DISPLAY_NAME, HOST_EXPORT

SOURCE='''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustNodeScript;
#[derive(Default)] pub struct Script;
impl RustNodeScript for Script {
 fn ready(&mut self,_owner:&mut Gd<Object>){godot_print!("NATIVE_PLATFORM_GAME_PASS");}
}
'''
EDITOR='''@tool
extends EditorPlugin
func _enter_tree():
 if OS.get_environment("RUST_EXPORT_STATUS_FILE").is_empty():
  get_tree().create_timer(180).timeout.connect(func():fail("Native export probe watchdog expired"))
  call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func nodes(node: Node) -> Array:
 var found: Array = [node]
 for child in node.get_children(true):found.append_array(nodes(child))
 return found
func run():
 for i in range(25):await get_tree().process_frame
 var plugin
 for child in get_parent().get_children():
  if child.get_script()!=null and child.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":plugin=child
 if plugin==null:fail("Rust plugin missing");return
 while plugin.get("_build_thread")!=null:await get_tree().process_frame
 plugin.set_process(false)
 var clicked=false
 for node in nodes(get_tree().root):
  if node is PopupMenu:
   for i in range(node.item_count):
    if node.get_item_text(i) in ["Export...","Export…",tr("Export...")]:
     node.id_pressed.emit(node.get_item_id(i));clicked=true;break
  if clicked:break
 if not clicked:fail("Project Export menu item missing");return
 for i in range(5):await get_tree().process_frame
 var dialog
 for node in nodes(get_tree().root):
  if node.get_class()=="ProjectExportDialog":dialog=node
 if dialog==null or not dialog.visible:fail("Native Project Export dialog did not open");return
 var selected=false
 for node in nodes(dialog):
  if node is ItemList:
   for i in range(node.item_count):
    if node.get_item_text(i)=="RustBundle" or node.get_item_text(i).begins_with("RustBundle ("):node.select(i);node.item_selected.emit(i);selected=true;break
 if not selected:fail("Rust platform preset missing in native dialog");return
 if dialog.get_current_preset().get("rust/native_preset")!="Desktop":fail("Native preset selection did not reach engine");return
 for attempt in range(2):
  for node in nodes(dialog):
   if node is AcceptDialog and node.visible:node.hide()
  for i in range(5):await get_tree().process_frame
  var exported=false
  for node in nodes(dialog):
   if node is Button and node.text in ["Export Project...","Export Project…",tr("Export Project...")]:
    if node.disabled:fail("Native export button unexpectedly disabled");return
    node.pressed.emit();exported=true;break
  if not exported:fail("Native export button missing");return
  var file_dialog
  for node in nodes(dialog):
   if node is EditorFileDialog and node.visible:file_dialog=node
  if file_dialog==null:fail("Native save dialog did not open");return
  file_dialog.hide()
  file_dialog.file_selected.emit(OS.get_environment("RUST_NATIVE_BUNDLE"))
  if attempt==0:
   if not FileAccess.file_exists(OS.get_environment("RUST_NATIVE_BUNDLE")):fail("Native export did not publish a bundle");return
   set_meta("bundle_before",FileAccess.get_sha256(OS.get_environment("RUST_NATIVE_BUNDLE")))
   var file=FileAccess.open("res://node.rs",FileAccess.WRITE);file.store_string("// godot-rust-script\\ninvalid Rust syntax");file.close()
  else:
   var platform=plugin.get("_native_export_platform")
   var errors=0
   for i in range(platform.get_message_count()):
    if platform.get_message_type(i)==EditorExportPlatform.EXPORT_MESSAGE_ERROR:errors+=1
   if errors==0 or FileAccess.get_sha256(OS.get_environment("RUST_NATIVE_BUNDLE"))!=get_meta("bundle_before"):fail("Native failure did not preserve the previous bundle");return
 for node in nodes(dialog):
  if node is AcceptDialog and node.visible:node.hide()
 dialog.hide()
 for i in range(10):await get_tree().process_frame
 print("NATIVE_PROJECT_EXPORT_CONTRACT_PASS");get_tree().quit(0)
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('node.rs',SOURCE);f.write('main.gd','extends Node\nfunc _ready():\n await get_tree().process_frame\n get_tree().quit(0)\n')
  f.write('main.tscn','[gd_scene load_steps=3 format=3]\n[ext_resource type="Script" path="res://node.rs" id="1"]\n[ext_resource type="Script" path="res://main.gd" id="2"]\n[node name="Main" type="Node"]\nscript=ExtResource("2")\n[node name="Rust" type="Node" parent="."]\nscript=ExtResource("1")\n')
  f.config+='run/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n';f.write('project.godot',f.config)
  f.write('export_presets.cfg','[preset.0]\nname="Desktop"\nplatform='+json.dumps(HOST_EXPORT[0])+'\nrunnable=false\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/debug='+json.dumps(f.env['GODOT_EXPORT_DEBUG_TEMPLATE'])+'\n[preset.1]\nname="RustBundle"\nplatform="Rust (transactional)"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n[preset.1.options]\nrust/native_preset="Desktop"\n')
  f.build();f.editor_probe(EDITOR)
  bundle=f.root/'native-game.zip';display=[*display_args(), '--rendering-method','gl_compatibility','--audio-driver','Dummy'] if a.gui else ['--headless']
  text=f.run('native-dialog',[f.godot,*display,'--language','en','--editor','--path',str(f.project)],env={**f.env,'RUST_NATIVE_BUNDLE':str(bundle)},timeout=900)
  errors=re.findall(r'^ERROR:.*$',text,re.MULTILINE)
  if 'NATIVE_PROJECT_EXPORT_CONTRACT_PASS' not in text or 'SCRIPT ERROR:' in text or errors!=['ERROR: Rust export: Export failed; previous bundle preserved.']:raise RuntimeError(text[-7000:])
  target=f.root/'unpacked';target.mkdir()
  with zipfile.ZipFile(bundle) as archive:
   archive.extractall(target)
   for entry in archive.infolist():
    path=target/entry.filename
    if path.is_file():path.chmod((entry.external_attr>>16)&0o777 or 0o644)
  # The exported game must not depend on the developer PATH (a minimal one on POSIX).
  runtime_env={**f.env,'PATH':'/usr/bin:/bin'} if os.name!='nt' else f.env
  text=f.run('exported-runtime',[str(target/HOST_EXPORT[2]),'--headless'],env=runtime_env)
  if 'NATIVE_PLATFORM_GAME_PASS' not in text or '\nERROR:' in text:raise RuntimeError(text[-6000:])
  checks=['native-dialog-success','native-dialog-failure','native-failure-preserves-bundle','exported-runtime']
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'display':DISPLAY_NAME if a.gui else 'headless','checks':checks,'contract_assertions':[{'id':'feature.native-export-platform','status':'pass','delivery':'workflow','checks':checks}],'entrypoint':'Project > Export > Rust (transactional); the ordinary native preset is delegated, not patched.'})
 except Exception as e:
  write_json(f.root/'result.json',{'status':'fail','error':str(e),'provenance':f.provenance});raise
if __name__=='__main__':main()
