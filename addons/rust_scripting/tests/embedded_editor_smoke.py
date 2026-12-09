#!/usr/bin/env python3
"""Real Script Editor + rust-analyzer for embedded author Rust, not scene bytes."""
import argparse, json, sys
from pathlib import Path
from qualification_common import Fixture,write_json

SOURCE='''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
#[derive(Default)]pub struct Script;
#[crate::rust_script]
impl Script {#[func] fn value(&mut self)->i64{embedded_target()}}
/// Embedded author documentation 🚀.
fn embedded_target()->i64 {domain::domain_target()}
fn embedded_use()->i64 {embedded_target()}
'''
PROBE=r'''@tool
extends EditorPlugin
var plugin:EditorPlugin
var actions:RefCounted
var language:Object
var path="res://inline.tscn::RustScript_inline"
func _enter_tree():call_deferred("run")
func fail(message):push_error(message);get_tree().quit(1)
func frame():await get_tree().process_frame
func point(edit:CodeEdit,token:String):
    var offset=edit.text.rfind(token);var before=edit.text.substr(0,offset)
    edit.set_caret_line(before.count("\n"));edit.set_caret_column(before.length()-before.rfind("\n")-1+2);edit.grab_focus()
func request(kind:String,argument:String=""):
    if actions.start(kind,argument)==0:fail("Cannot queue embedded "+kind);return {}
    var deadline=Time.get_ticks_msec()+120000
    while not actions.get("_pending").is_empty() and Time.get_ticks_msec()<deadline:await frame()
    var result=actions.last_response
    if not actions.get("_pending").is_empty() or result.get("status")!="ready":fail("Embedded action failed: "+kind+str(result));return {}
    return result.get("data",{})
func run():
    for candidate in get_tree().root.find_children("*","EditorPlugin",true,false):
        if candidate.get_script()!=null and candidate.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":plugin=candidate
    if plugin==null:fail("Missing plugin");return
    plugin.set("_build_pending",false)
    language=plugin.call("_find_rust_language");actions=plugin.get("_editor_actions")
    get_editor_interface().open_scene_from_path("res://inline.tscn")
    for i in range(10):await frame()
    var script=load(path)
    get_editor_interface().edit_script(script)
    for i in range(5):await frame()
    var edit:CodeEdit=get_editor_interface().get_script_editor().get_current_editor().get_base_editor()
    var original=edit.text
    if not actions.documents().has(path) or actions.documents()[path].source!=original:fail("Embedded source/editor mapping missing");return
    plugin.call("_refresh_analyzer")
    if edit.syntax_highlighter==null or edit.syntax_highlighter.get_script()!=load("res://addons/rust_scripting/rust_highlighter.gd"):fail("Embedded highlighter missing");return
    # A compiler-style span must target the author Rust lines, never serialized
    # scene lines. This is an explicit UI mapping probe, not a native-delivery
    # claim for a synthetic compiler event.
    var mapping=JSON.parse_string(FileAccess.get_file_as_string("res://addons/rust_scripting/rust/script_map.json"))
    plugin.call("_add_diagnostic",{"message":"span mapping probe","spans":[{"is_primary":true,"file_name":mapping[path],"line_start":8,"column_start":4}]},"error")
    plugin.call("_refresh_current_markers")
    var annotations:Dictionary=plugin.get("_annotations")
    if not annotations.has(path) or annotations[path].source!=original or plugin.get("_marked_edit")!=edit:fail("Embedded compiler span mapped to container bytes: "+str({"keys":annotations.keys(),"expected":original,"actual":annotations.get(path,{}).get("source"),"marked":plugin.get("_marked_edit")==edit,"location":plugin.call("_location_from_span",{"file_name":mapping[path],"line_start":8,"column_start":4})}));return
    plugin.call("_clear_markers");plugin.get("_annotations").clear();plugin.get("_diagnostics").clear()
    # Completion consumes the live Rust buffer at the Cargo mirror URI.
    edit.text=original+"\nfn completion_probe(){let _=String::;}\n"
    point(edit,"String::");edit.set_caret_column(edit.get_caret_column()+6)
    edit.request_code_completion(true)
    var deadline=Time.get_ticks_msec()+120000
    var completed=false
    while Time.get_ticks_msec()<deadline:
        var items=edit.get_code_completion_options()
        if items.any(func(item):return String(item.get("display_text","")).begins_with("new — ")):completed=true;break
        await frame()
    if not completed:fail("Embedded analyzer completion missing: "+str(language.call("analyzer_status")));return
    edit.text=original
    await frame()
    point(edit,"embedded_target")
    var hover={}
    deadline=Time.get_ticks_msec()+120000
    while hover.get("text","").is_empty() and Time.get_ticks_msec()<deadline:hover=await request("hover")
    if not String(hover.get("text","")).contains("Embedded author documentation"):fail("Embedded hover mapped wrong text: "+str(hover));return
    plugin.get("_insight_dialog").hide()
    var definition=await request("definition")
    if not definition.get("locations",[]).any(func(location):return location.path==path and int(location.line)==7):fail("Embedded definition lost author path/line: "+str(definition));return
    point(edit,"domain_target")
    var domain=await request("definition")
    if not domain.get("locations",[]).any(func(location):return location.path=="res://domain/src/lib.rs"):fail("Embedded-to-pure definition missing: "+str(domain));return
    get_editor_interface().edit_script(script)
    await frame()
    point(edit,"embedded_target")
    var rename=await request("rename","renamed_target")
    if rename.get("edits",[]).size()<3 or not rename.edits.all(func(item):return item.path==path):fail("Embedded rename source mapping missing: "+str(rename));return
    plugin.get("_rename_preview").hide()
    actions.apply_edits(rename.edits,rename.expected_sources,"embedded rename",rename.expected_disk)
    for i in range(5):await frame()
    if not edit.text.contains("fn renamed_target") or edit.text.contains("embedded_target"):fail("Embedded edit did not apply");return
    var tx=actions.get("_last_transaction")
    if tx==null:fail("Embedded edit has no undo transaction");return
    tx.undo()
    if edit.text!=original:fail("Embedded undo did not restore source");return
    tx.redo()
    if not edit.text.contains("fn renamed_target"):fail("Embedded redo failed");return
    # Save through Godot's native scene saver, never write Rust into binary/text
    # container bytes from an LSP worker or a generic disk text transaction.
    script.source_code=edit.text
    get_editor_interface().mark_scene_as_unsaved()
    get_editor_interface().save_all_scenes()
    if not FileAccess.get_file_as_string("res://inline.tscn").contains("fn renamed_target"):fail("Native scene save lost embedded edits");return
    edit.text+="\nfn broken(){let value:i32=\"wrong\";}\n"
    deadline=Time.get_ticks_msec()+120000
    var diagnosed=false
    while Time.get_ticks_msec()<deadline:
        var diagnostics=language.call("analyzer_diagnostics",path,edit.text)
        if diagnostics.any(func(item):return int(item.line)==edit.get_line_count()-1 or String(item.message).contains("mismatched types")):diagnosed=true;break
        await frame()
    edit.text=original;script.source_code=original
    if not diagnosed:fail("Embedded live diagnostics missing");return
    print("EMBEDDED_EDITOR_PASS");get_tree().quit(0)
'''

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--binary',action='store_true');a=p.parse_args();f=Fixture(a.output)
    f.write('inline.tscn','[gd_scene load_steps=2 format=3]\n[sub_resource type="RustScript" id="RustScript_inline"]\nrust_source_code = '+json.dumps(SOURCE,ensure_ascii=False)+'\n[node name="Embedded" type="Node"]\nscript=SubResource("RustScript_inline")\n')
    f.write('domain/Cargo.toml','[package]\nname="domain"\nversion="0.1.0"\nedition="2024"\n')
    f.write('domain/src/lib.rs','pub fn domain_target()->i64{31}\n')
    f.run('sync',[sys.executable,str(f.addon/'rust/sync_libraries.py'),'--project',str(f.project)])
    f.build()
    probe=PROBE
    if a.binary:
        f.write('save-binary.gd',"extends SceneTree\nfunc _initialize():\n var resource=load(\"res://inline.tscn\")\n if ResourceSaver.save(resource,\"res://inline.scn\",ResourceSaver.FLAG_COMPRESS)!=OK:quit(1);return\n quit(0)\n")
        f.run('save-binary',[f.godot,'--headless','--path',str(f.project),'--script','res://save-binary.gd'])
        (f.project/'inline.tscn').unlink()
        f.build();probe=probe.replace('inline.tscn','inline.scn')
        # Inspect the saved script through the native binary loader, not a text
        # search in compressed scene bytes.
        probe=probe.replace('not FileAccess.get_file_as_string("res://inline.scn").contains("fn renamed_target")','not String(ResourceLoader.load("res://inline.scn","",ResourceLoader.CACHE_MODE_IGNORE).get_state().get_node_property_value(0,0).source_code).contains("fn renamed_target")')
    f.editor_probe(probe)
    output=f.run('editor',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=420)
    if 'EMBEDDED_EDITOR_PASS' not in output or 'SCRIPT ERROR:' in output or '\nERROR:' in output:raise RuntimeError(output[-8000:])
    write_json(f.root/'result.json',{'status':'pass','container':'binary' if a.binary else 'text','provenance':f.provenance,'checks':['embedded-editor-buffer','embedded-cargo-span-mapping','embedded-highlighter','embedded-completion','embedded-hover','embedded-definition','embedded-to-pure-definition','embedded-rename','embedded-undo-redo','native-scene-source-save','embedded-live-diagnostics'],'contract_assertions':[{'id':'feature.embedded-rust-scripts','status':'pass','delivery':'workflow','checks':['embedded-editor-buffer','embedded-cargo-span-mapping','embedded-highlighter','embedded-completion','embedded-hover','embedded-definition','embedded-to-pure-definition','embedded-rename','embedded-undo-redo','native-scene-source-save','embedded-live-diagnostics']}]})
    print('Native embedded Script Editor, analyzer, author locations, refactor, undo and save: PASS')
if __name__=='__main__':main()
