#!/usr/bin/env python3
"""Native persistence, constructors, identities and main-thread source handoff."""
import argparse
from pathlib import Path
from qualification_common import Fixture, write_json

DATA = '''// godot-rust-script
// godot-rust-base: Resource
use godot::prelude::*;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script {
 #[export] value:i64,
 #[export] optional:Option<Gd<godot::classes::Resource>>,
 #[export] children:Array<Gd<godot::classes::Resource>>,
 #[export] numbers:Array<i64>,
 #[export] nested:VarDictionary,
}
#[crate::rust_script(fields)]
impl Script {
 #[constructor] fn initialize(&mut self,#[default(7)] value:i64){self.value=value;}
 #[func] fn increment(&mut self)->i64{self.value+=1;self.value}
 #[virtual_method] fn _setup_local_to_scene(&mut self){self.value+=100;}
}
'''
NODE = '''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script {#[export] data:Option<Gd<godot::classes::Resource>>,#[export] other:Option<Gd<godot::classes::Resource>>,#[export] count:i64}
#[crate::rust_script(fields)]
impl Script {#[constructor] fn initialize(&mut self,#[default(5)] count:i64){self.count=count;}}
'''
PROBE = r'''extends SceneTree
var failed:=false
func check(ok:bool,message:String)->bool:
 if not ok:failed=true;push_error(message)
 return ok
func _initialize():call_deferred("run")
func run():
 var script=load("res://data.rs")
 var data=Resource.new();data.set_script(script)
 check(data.get("value")==7,"native set_script initializes default constructor")
 check(data.get_method_argument_count("_init")==1,"native constructor signature")
 var explicit=script.instantiate([12])
 check(explicit.get("value")==12,"explicit constructor runs exactly once with arguments")
 data.set("value",41);data.set("numbers",Array([2,7],TYPE_INT,"",null))
 var nested={"items":[{"label":"Unicode 🚀","values":PackedInt32Array([3,8])}]}
 data.set("nested",nested)
 var child=Resource.new();child.set_script(script);child.set("value",23)
 data.set("optional",child);data.set("children",Array([child,child],TYPE_OBJECT,"Resource",null))
 for ext in ["tres","res"]:
  var path="user://f05-data."+ext
  check(ResourceSaver.save(data,path)==OK,"save "+ext)
  var back=ResourceLoader.load(path,"",ResourceLoader.CACHE_MODE_IGNORE)
  check(back.get("value")==41 and back.get("numbers")==[2,7] and back.get("numbers").is_typed(),"resource typed/default restoration "+ext)
  check(back.get("nested")==nested,"nested containers "+ext)
  check(back.get("optional")==back.get("children")[0] and back.get("children")[0]==back.get("children")[1],"shared resource identity "+ext)
  check(back.call("increment")==42,"restored resource behavior "+ext)
 var shallow=data.duplicate(false)
 check(shallow.get("value")==41 and shallow.get("optional")==child,"shallow Resource duplicate")
 var deep=data.duplicate_deep(Resource.DEEP_DUPLICATE_ALL)
 check(deep.get("optional")!=child and deep.get("optional")==deep.get("children")[0],"deep duplicate preserves graph identity")
 var node=Node.new();node.set_script(load("res://node.rs"))
 check(node.get("count")==5,"native node constructor")
 node.set("count",17);node.set("data",data);node.set("other",data)
 var clone=node.duplicate()
 check(clone.get("count")==17,"node duplicate restores values after constructor")
 clone.free()
 var packed=PackedScene.new();check(packed.pack(node)==OK,"pack Rust node")
 for ext in ["tscn","scn"]:
  var path="user://f05-scene."+ext
  check(ResourceSaver.save(packed,path)==OK,"save "+ext)
  var scene=ResourceLoader.load(path,"",ResourceLoader.CACHE_MODE_IGNORE)
  var restored=scene.instantiate()
  check(restored.get("count")==17 and restored.get("data").get("value")==41,"scene restores after constructors "+ext)
  check(restored.get("data")==restored.get("other"),"scene shared Resource identity "+ext)
  restored.free()
 data.resource_local_to_scene=true
 packed=PackedScene.new();check(packed.pack(node)==OK,"pack local-to-scene resource")
 var first=packed.instantiate();var second=packed.instantiate()
 check(first.get("data")!=second.get("data") and first.get("data")==first.get("other"),"local_to_scene isolates instances and preserves internal sharing")
 check(first.get("data").get("value")==141,"native setup_local_to_scene callback")
 first.free();second.free();node.free()
 # Strong graph cycles remain explicitly owned; breaking the cycle releases them.
 var a=Resource.new();a.set_script(script)
 var b=Resource.new();b.set_script(script)
 a.set("optional",b);b.set("optional",a)
 check(a.get("optional").get("optional")==a,"strong cyclic graph identity")
 var wa=weakref(a);var wb=weakref(b)
 a.set("optional",null);b.set("optional",null);a=null;b=null
 check(wa.get_ref()==null and wb.get_ref()==null,"explicitly broken cycles release")
 var language:Object
 for i in Engine.get_script_language_count():
  if Engine.get_script_language(i).is_class("RustScriptLanguage"):language=Engine.get_script_language(i)
 check(language.request_source("res://../escape.rs")==0,"source path boundary")
 var ticket=language.request_source("res://data.rs")
 check(ticket>0,"source ticket")
 var response={"status":"pending"}
 for i in range(600):
  response=language.poll_source(ticket)
  if response.status!="pending":break
  await process_frame
 check(response.status=="ready" and response.get("script")==script,"async main handoff preserves cached Script identity")
 ticket=language.request_source("res://data.rs")
 check(language.cancel_source(ticket) and language.poll_source(ticket).status=="cancelled","source cancellation")
 var saved_source:String=script.source_code
 script.source_code=saved_source+"\n// unsaved source must survive a background read\n"
 ticket=language.request_source("res://data.rs")
 for i in range(600):
  response=language.poll_source(ticket)
  if response.status!="pending":break
  await process_frame
 check(response.status=="error" and script.source_code.ends_with("// unsaved source must survive a background read\n"),"async loading preserves conflicting unsaved/cached source")
 script.source_code=saved_source
 ticket=language.request_source("res://cold.rs")
 for i in range(600):
  response=language.poll_source(ticket)
  if response.status!="pending":break
  await process_frame
 check(response.status=="ready" and response.get("script").resource_path=="res://cold.rs" and response.get("script").can_instantiate(),"cold source creates compiled Script on main")
 var tickets=[]
 for i in range(17):tickets.append(language.request_source("res://data.rs"))
 check(language.poll_source(tickets[0]).status=="cancelled","source ticket capacity retires oldest")
 for id in tickets:language.cancel_source(id)
 ticket=language.request_source("res://absent.rs")
 for i in range(600):
  response=language.poll_source(ticket)
  if response.status!="pending":break
  await process_frame
 check(response.status=="error","missing source reports bounded error")
 if not failed:print("PERSISTENCE_PASS")
 quit(1 if failed else 0)
'''

CYCLES='''extends SceneTree
func _initialize():
 for script in [load("res://cycle_data.gd"),load("res://data.rs")]:
  var a=Resource.new();a.set_script(script)
  var b=Resource.new();b.set_script(script)
  a.set("optional",b);b.set("optional",a)
  for ext in ["tres","res"]:
   var path="user://cycle-limit."+ext
   if ResourceSaver.save(a,path)!=OK:push_error("Unexpected cycle save result");quit(1);return
   var restored=ResourceLoader.load(path,"",ResourceLoader.CACHE_MODE_IGNORE)
   if restored==null or restored.get("optional").get("optional")==restored:
    push_error("Pinned cyclic persistence limit changed; review support policy");quit(1);return
   restored.get("optional").set("optional",null);restored.set("optional",null)
  a.set("optional",null);b.set("optional",null)
 print("CYCLIC_PERSISTENCE_LIMIT_CONFIRMED");quit()
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--export',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('data.rs',DATA);f.write('node.rs',NODE);f.write('cold.rs',NODE);f.write('probe.gd',PROBE);f.build()
  output=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])
  if 'PERSISTENCE_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
  f.write('cycle_data.gd','extends Resource\n@export var optional:Resource\n');f.write('cycles.gd',CYCLES)
  output=f.run('native-cycle-limit',[f.godot,'--headless','--path',str(f.project),'--script','res://cycles.gd'])
  # This is an explicit paired negative probe, not a general log suppression.
  errors=[line for line in output.splitlines() if 'ERROR:' in line]
  if 'CYCLIC_PERSISTENCE_LIMIT_CONFIRMED' not in output or len(errors)!=2 or any(line!='ERROR: Resource was not pre cached for the resource section, bug?' for line in errors):raise RuntimeError(output[-6000:])
  if a.export:
   runner=PROBE.replace('extends SceneTree','extends Node').replace('func _initialize():call_deferred("run")','func _ready():call_deferred("run")').replace('await process_frame','await get_tree().process_frame').replace('quit(1 if failed else 0)','get_tree().quit(1 if failed else 0)')
   binary=f.export(runner)
   output=f.run('release',[str(binary),'--headless'])
   if 'PERSISTENCE_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':['native-constructors','tres','res','tscn','scn','PackedScene','duplicate','local-to-scene','typed-nested-containers','shared-identity','cycle-release','source-handoff','cancellation','cached-source-preserved'],'limits':['cyclic-resource-persistence: pinned native saver drops the back reference in both GDScript and Rust'],'export':a.export,
      'contract_assertions': [{'id': 'feature.async-source-handoff',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['source-handoff', 'cancellation', 'cached-source-preserved']}]})
  print('Native persistence PASS')
 except Exception as error:write_json(f.root/'result.json',{'status':'fail','error':str(error)});raise
if __name__=='__main__':main()
