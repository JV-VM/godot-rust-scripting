#!/usr/bin/env python3
"""Native ResourceSaver/Loader .rustgraph round trips mixed Rust/GDScript cycles."""
import argparse
import json
from pathlib import Path
from qualification_common import Fixture,write_json
from persistence_smoke import DATA

GDSCRIPT='''extends Resource
@export var optional:Resource
@export var children:Array[Resource]=[]
@export var nested:Dictionary={}
@export var numbers:Array[int]=[]
@export var label:String=""
@export var sample:float=0.0
'''

PROBE=r'''extends SceneTree
var failed=false
var checks=[]
var output_path:String
func check(value:bool,message:String):
 if value:checks.append(message)
 else:failed=true;push_error(message)
static func release_graph(root):
 root.remove_meta("cycle")
 var child=root.get("optional")
 var nested=root.get("nested")
 if nested.has("shared"):
  nested.shared.clear();nested.dictionary.clear();nested.typed.clear();nested.clear()
 root.set("optional",null);root.get("children").clear()
 if child!=null:child.set("optional",null);child.get("children").clear();child.get("nested").clear()
func make_graph():
 var root=Resource.new();root.set_script(load("res://data.rs"));root.set("value",41)
 var child=load("res://data.gd").new();child.label="Unicode 🚀";child.sample=NAN;child.optional=root
 root.set("optional",child)
 root.set_meta("cycle",root)
 root.set("children",Array([child,child,root],TYPE_OBJECT,"Resource",null))
 child.children=Array([root,child],TYPE_OBJECT,"Resource",null)
 root.set("numbers",Array([2,7],TYPE_INT,"",null))
 var shared=[];shared.append(root);shared.append(child);shared.append(shared)
 var dictionary={};dictionary.self=dictionary;dictionary.list=shared
 var typed:Dictionary[String,Resource]={"root":root,"child":child}
 var nested={"shared":shared,"dictionary":dictionary,"typed":typed}
 root.set("nested",nested);child.nested=nested
 return root
func verify_graph(root,label):
 var child=root.get("optional")
 check(root.get("value")==41 and child.label=="Unicode 🚀",label+"-values")
 check(is_nan(child.sample),label+"-nonfinite-scalar")
 check(child.optional==root and root.get("children")[2]==root and child.children[1]==child,label+"-root-back-reference")
 check(root.has_meta("cycle") and root.get_meta("cycle")==root,label+"-dynamic-metadata-cycle")
 check(root.get("children")[0]==child and root.get("children")[1]==child,label+"-shared-resource")
 var nested=root.get("nested")
 check(is_same(nested,child.nested) and is_same(nested.shared[2],nested.shared) and is_same(nested.dictionary.self,nested.dictionary),label+"-container-identity-cycles")
 check(root.get("numbers").is_typed() and root.get("numbers")==[2,7] and nested.typed.is_typed_key() and nested.typed.is_typed_value() and nested.typed.root==root,label+"-typed-containers")
 check(root.call("increment")==42,label+"-restored-rust-behavior")
 root.set("value",41)
func wire(document):
 var bytes="RUSTGRAPH1\n".to_utf8_buffer();bytes.append_array(var_to_bytes(document));return bytes
func save_bytes(path,bytes):
 var file=FileAccess.open(path,FileAccess.WRITE);file.store_buffer(bytes);file.close()
func _initialize():run.call_deferred()
func run():
 output_path=OS.get_cmdline_user_args()[0]
 var root=make_graph()
 check(ResourceSaver.save(root,output_path)==OK,"native-graph-save")
 var restored=ResourceLoader.load(output_path,"",ResourceLoader.CACHE_MODE_IGNORE)
 if restored==null:push_error("Graph load failed");quit(1);return
 verify_graph(restored,"roundtrip")
 check(restored!=root and restored.get("optional")!=root.get("optional"),"independent-materialization")
 var dependencies=Array(ResourceLoader.get_dependencies(output_path))
 check(dependencies.any(func(path):return path.contains("res://data.rs")) and dependencies.any(func(path):return path.contains("res://data.gd")) and dependencies.any(func(path):return path.contains("resource_graph.gd")),"native-dependency-discovery")
 var wa=weakref(restored);var wb=weakref(restored.get("optional"))
 release_graph(restored);restored=null
 check(wa.get_ref()==null and wb.get_ref()==null,"explicit-cycle-release")
 var graph_path="res://identified.rustgraph"
 check(ResourceSaver.save(root,graph_path)==OK,"identified-graph-save")
 # Runtime UID lookup uses the imported project cache. Verify persisted IDs
 # after an actual editor rescan in a separate process.
 var before_save=FileAccess.get_file_as_bytes(graph_path)
 check(ResourceSaver.save(root,graph_path)==OK and FileAccess.get_file_as_bytes(graph_path)==before_save,"stable-graph-uid-on-resave")
 var duplicate_path="res://duplicate.rustgraph"
 check(ResourceSaver.save(root,duplicate_path)==OK and FileAccess.get_file_as_bytes(duplicate_path)!=before_save,"independent-save-as-uid")
 var reassigned=ResourceUID.create_id()
 check(ResourceSaver.set_uid(duplicate_path,reassigned)==OK,"native-saver-uid-reassignment")
 save_bytes("res://expected.uid.bin",var_to_bytes(reassigned))
 var copy=ResourceLoader.load(duplicate_path,"",ResourceLoader.CACHE_MODE_IGNORE)
 verify_graph(copy,"identified-copy")
 release_graph(copy);copy=null
 var before=FileAccess.get_file_as_bytes(output_path)
 var old=root.get("nested")
 root.set("nested",{"unsupported":Callable(self,"run")})
 check(ResourceSaver.save(root,output_path)!=OK and FileAccess.get_file_as_bytes(output_path)==before,"failed-save-preserves-previous-file")
 root.set("nested",old)
 for suffix in ["readonly","symlink"]:
  var path=output_path+"-"+suffix+".rustgraph"
  check(ResourceSaver.save(root,path)!=OK and FileAccess.get_file_as_bytes(path)==PackedByteArray([7,8,9]),"protected-"+suffix+"-preserves-file")
 var helper=load("res://addons/rust_scripting/resource_graph.gd")
 var document=bytes_to_var(before.slice("RUSTGRAPH1\n".to_utf8_buffer().size()))
 var invalid=document.duplicate(true)
 invalid.nodes.append({"kind":"array","type":{"type":TYPE_NIL,"class":"","script":""},"items":[{"ref":invalid.nodes.size()}]})
 var corrupt=output_path+"-orphan.rustgraph";save_bytes(corrupt,wire(invalid))
 check(ResourceLoader.load(corrupt,"",ResourceLoader.CACHE_MODE_IGNORE)==null,"orphan-cycle-rejected-before-materialization")
 var external=Gradient.new();external.set_meta("untouched",73)
 var external_path="res://external.tres";check(ResourceSaver.save(external,external_path)==OK,"external-fixture-save")
 invalid={"schema":1,"root":{"ref":0},"nodes":[{"kind":"resource","script":"res://data.rs","properties":[["optional",{"ref":1}],["unknown_property",{"value":1}]]},{"kind":"external","path":external_path}]}
 corrupt=output_path+"-rollback.rustgraph";save_bytes(corrupt,wire(invalid))
 check(ResourceLoader.load(corrupt,"",ResourceLoader.CACHE_MODE_IGNORE)==null and external.get_meta("untouched")==73,"failed-load-preserves-cached-external-resource")
 var rewritten=helper.rewrite_dependencies(before,{"res://data.gd":"res://renamed.gd"})
 check(helper.dependencies(rewritten,false).has("res://renamed.gd") and not helper.dependencies(rewritten,false).has("res://data.gd"),"declared-dependency-rewrite-helper")
 release_graph(root);root=null
 print("RESOURCE_GRAPH_CHECKS "+JSON.stringify(checks))
 if not failed:print("RESOURCE_GRAPH_PASS")
 quit(1 if failed else 0)
'''

EDITOR_RENAME=r'''@tool
extends EditorPlugin

func _enter_tree():
 run.call_deferred()

func frames(count):
 for i in range(count):
  await get_tree().process_frame

func file_operation(old_name,new_name,duplicate=false):
 var dock=EditorInterface.get_file_system_dock()
 var path="res://"+old_name
 dock.navigate_to_path(path)
 await frames(12)
 var focused=false
 for list in dock.find_children("*","ItemList",true,false):
  for i in list.item_count:
   if list.get_item_metadata(i) is String and list.get_item_metadata(i)==path:
    list.select(i)
    list.grab_focus()
    focused=true
 for tree in dock.find_children("*","Tree",true,false):
  if tree.get_selected()!=null and tree.get_selected().get_metadata(0) is String and tree.get_selected().get_metadata(0)==path:
   tree.grab_focus()
   focused=true
 if not focused:
  return false
 var key=InputEventKey.new()
 key.keycode=KEY_D if duplicate else KEY_F2
 key.ctrl_pressed=duplicate
 key.pressed=true
 get_viewport().push_input(key)
 await frames(6)
 for edit in get_tree().root.find_children("*","LineEdit",true,false):
  if edit.is_visible_in_tree() and edit.text==old_name:
   edit.text=new_name
   if duplicate:
    edit.text_changed.emit(new_name)
    var dialog=edit.get_parent()
    while dialog!=null and not dialog is AcceptDialog:
     dialog=dialog.get_parent()
    if dialog==null:
     return false
    dialog.get_ok_button().pressed.emit()
   else:
    edit.text_submitted.emit(new_name)
   await frames(30)
   return FileAccess.file_exists("res://"+new_name) and FileAccess.file_exists(path)==duplicate
 return false

func run():
 await frames(12)
 while EditorInterface.get_resource_filesystem().is_scanning():
  await frames(1)
 var uid=ResourceLoader.get_resource_uid("res://identified.rustgraph")
 if uid<0 or not await file_operation("data.gd","moved_data.gd"):
  push_error("FileSystem could not rename the graph dependency")
  get_tree().quit(1)
  return
 var dependencies=ResourceLoader.get_dependencies("res://identified.rustgraph")
 if not dependencies.has("res://moved_data.gd") or dependencies.has("res://data.gd"):
  push_error("FileSystem did not rewrite graph dependencies")
  get_tree().quit(1)
  return
 if not await file_operation("identified.rustgraph","moved_graph.rustgraph") or ResourceLoader.get_resource_uid("res://moved_graph.rustgraph")!=uid:
  push_error("FileSystem graph rename did not preserve the UID")
  get_tree().quit(1)
  return
 var original=ResourceLoader.load("res://moved_graph.rustgraph")
 if original==null:
  get_tree().quit(1)
  return
 var duplicate="res://copied_graph.rustgraph"
 var copied=await file_operation("moved_graph.rustgraph","copied_graph.rustgraph",true)
 release_graph(original)
 original=null
 if not copied:
  push_error("FileSystem could not duplicate the graph")
  get_tree().quit(1)
  return
 var duplicate_uid=ResourceLoader.get_resource_uid(duplicate)
 if duplicate_uid<0 or duplicate_uid==uid or ResourceUID.get_id_path(uid)!="res://moved_graph.rustgraph" or ResourceUID.get_id_path(duplicate_uid)!=duplicate:
  push_error("FileSystem did not reassign the copied graph UID")
  get_tree().quit(1)
  return
 print("GRAPH_EDITOR_RENAME_PASS")
 get_tree().quit()
'''

EDITOR_RENAME += PROBE[PROBE.index('static func release_graph'):PROBE.index('func make_graph')]

UID_PROBE=r'''extends SceneTree
func _initialize():
 var original=ResourceLoader.get_resource_uid("res://identified.rustgraph")
 var copy=ResourceLoader.get_resource_uid("res://duplicate.rustgraph")
 var expected=bytes_to_var(FileAccess.get_file_as_bytes("res://expected.uid.bin"))
 if original<0 or copy!=expected or original==copy:
  push_error("Imported graph IDs are missing, duplicated or changed");quit(1);return
 var graph=ResourceLoader.load(ResourceUID.id_to_text(original))
 if graph==null or graph.get("optional").optional!=graph:
  push_error("Imported UID failed to resolve the cyclic graph");quit(1);return
 load("res://probe.gd").release_graph(graph)
 print("GRAPH_UID_IMPORT_PASS");quit()
'''

MOVE_PROBE=UID_PROBE.replace('identified.rustgraph','moved_graph.rustgraph').replace(
    ' load("res://probe.gd").release_graph(graph)',
    ''' var copied=ResourceLoader.load("res://copied_graph.rustgraph")
 if copied==null or copied==graph or copied.get("optional").optional!=copied or copied.call("increment")!=42:
  push_error("Native FileSystem duplicate lost graph identity or Rust behavior");quit(1);return
 var probe=load("res://probe.gd")
 probe.release_graph(copied)
 probe.release_graph(graph)'''
)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--export',action='store_true')
    args=p.parse_args()
    f=Fixture(args.output)
    try:
        target=f.root/'protected-target';target.write_bytes(bytes([7,8,9]))
        readonly=f.root/'mixed.rustgraph-readonly.rustgraph';readonly.write_bytes(bytes([7,8,9]));readonly.chmod(0o444)
        (f.root/'mixed.rustgraph-symlink.rustgraph').symlink_to(target)
        f.write('data.rs',DATA);f.write('data.gd',GDSCRIPT);f.write('probe.gd',PROBE);f.build()
        output=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd','--',str(f.root/'mixed.rustgraph')],timeout=30)
        errors=[line for line in output.splitlines() if line.startswith(('ERROR:','SCRIPT ERROR:'))]
        expected=['Callables, signals and RIDs are runtime values','invalid document','unknown stored property: unknown_property']
        allowed=lambda line:line in ['ERROR: Rust resource graph: '+text for text in expected] or line.startswith(('ERROR: Rust resource graph publication failed: ','ERROR: Failed loading resource: ','ERROR: Error loading resource: '))
        if 'RESOURCE_GRAPH_PASS' not in output or any(not allowed(line) for line in errors):raise RuntimeError(output[-11000:])
        if list(f.root.glob('.*.rustgraph-*')):raise RuntimeError('Failed save left temporary graph files')
        checks=json.loads(next(line.removeprefix('RESOURCE_GRAPH_CHECKS ') for line in output.splitlines() if line.startswith('RESOURCE_GRAPH_CHECKS ')))
        f.write('uid_probe.gd',UID_PROBE)
        f.run('uid-rescan',[f.godot,'--headless','--editor','--path',str(f.project),'--import'])
        uid_output=f.run('uid-runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://uid_probe.gd'])
        if 'GRAPH_UID_IMPORT_PASS' not in uid_output or 'ERROR:' in uid_output:
            raise RuntimeError(uid_output[-6000:])
        checks.append('uid-load-after-editor-import')
        f.editor_probe(EDITOR_RENAME)
        editor_output=f.run('editor-rename',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=60)
        if 'GRAPH_EDITOR_RENAME_PASS' not in editor_output or 'ERROR:' in editor_output:
            raise RuntimeError(editor_output[-6000:])
        f.write('project.godot',f.config)
        f.write('uid_probe.gd',MOVE_PROBE)
        moved=f.run('uid-after-rename',[f.godot,'--headless','--path',str(f.project),'--script','res://uid_probe.gd'])
        if 'GRAPH_UID_IMPORT_PASS' not in moved or 'ERROR:' in moved:
            raise RuntimeError(moved[-6000:])
        if 'ObjectDB instances were leaked' in editor_output:
            raise RuntimeError(editor_output[-6000:])
        checks.extend(['editor-rename-preserves-uid-and-dependencies','editor-duplicate-reassigns-uid'])
        if args.export:
            runner = """extends Node
func _ready():
 var graph=ResourceLoader.load("res://moved_graph.rustgraph")
 if graph==null or graph.get("optional").optional!=graph or graph.call("increment")!=42:
  push_error("Selected-resource export lost the cyclic graph or Rust behavior");get_tree().quit(1);return
 if FileAccess.file_exists("res://duplicate.rustgraph"):
  push_error("Unselected graph was bundled");get_tree().quit(1);return
 release_graph(graph)
 graph=null
 print("GRAPH_SELECTED_EXPORT_PASS")
 get_tree().quit()
"""
            runner += PROBE[PROBE.index('static func release_graph'):PROBE.index('func make_graph')]
            binary=f.export(runner,selected_resources=('res://moved_graph.rustgraph',))
            output=f.run('selected-runtime',[str(binary),'--headless'],timeout=60)
            if 'GRAPH_SELECTED_EXPORT_PASS' not in output or 'ERROR:' in output:
                raise RuntimeError(output[-6000:])
            checks.append('selected-graph-export-runtime')
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'contract_assertions':[{
            'id':'feature.cyclic-resource-persistence','status':'pass','delivery':'workflow',
            'checks':checks}],'format':'explicit .rustgraph; native .tres/.res cycle behavior unchanged'})
        print('Mixed cyclic Resource graphs through native .rustgraph saver/loader PASS')
    except Exception as e:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(e)});raise
if __name__=='__main__':main()
