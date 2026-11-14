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
func release_graph(root):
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

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    f=Fixture(p.parse_args().output)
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
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'format':'explicit .rustgraph; native .tres/.res cycle behavior unchanged'})
        print('Mixed cyclic Resource graphs through native .rustgraph saver/loader PASS')
    except Exception as e:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(e)});raise
if __name__=='__main__':main()
