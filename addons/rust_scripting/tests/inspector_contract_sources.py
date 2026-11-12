"""Owned dynamic metadata and Godot serialization fixtures, with no game dependencies."""
SOURCE=r'''// godot-rust-script
// godot-rust-base: BASE
use godot::prelude::*;
use godot::classes::Object;
use godot::register::info::{PropertyInfo,PropertyHintInfo,PropertyHint,PropertyUsageFlags};
use crate::bridge::{RustObjectScript,ExportedProperty,ScriptMethod};
pub struct Script { count:i64, values:Vec<i64>, revision:u64, payload:Variant, broken:bool }
impl Default for Script {fn default()->Self {Self {count:1,values:vec![0;8],revision:0,payload:Variant::nil(),broken:false}}}
impl RustObjectScript for Script {
    fn is_editor_tool(&self)->bool {true}
    fn reentrant_property_snapshot(&self)->bool {true}
    fn exported_properties(&self)->Vec<ExportedProperty>{vec![ExportedProperty{name:"count",default:1_i64.to_variant()},ExportedProperty{name:"payload",default:Variant::nil()}]}
    fn property_info(&self,name:&str)->Option<PropertyInfo>{
        if name=="count" {let mut p=PropertyInfo::new_export::<i64>(name);p.hint_info=PropertyHintInfo{hint:PropertyHint::RANGE,hint_string:"1,8,1".into()};Some(p)}
        else if name=="payload" {Some(PropertyInfo::new_export::<Variant>(name))}else{None}
    }
    fn dynamic_properties(&self)->Vec<PropertyInfo>{
        if self.broken {panic!("intentional metadata provider failure");}
        let mut list=Vec::new();for i in 0..self.count {let mut p=PropertyInfo::new_export::<i64>(&format!("entry_{i}"));p.hint_info=PropertyHintInfo{hint:PropertyHint::RANGE,hint_string:"0,100,1".into()};list.push(p);}
        let mut p=PropertyInfo::new_var::<i64>("computed");p.usage=PropertyUsageFlags::EDITOR|PropertyUsageFlags::READ_ONLY;list.push(p);list
    }
    fn property_list_revision(&self)->u64{self.revision}
    fn property_revert(&self,name:&str)->Option<Variant>{match name {"count"=>Some(1_i64.to_variant()),"payload"=>Some(Variant::nil()),_ if name.starts_with("entry_")=>Some(0_i64.to_variant()),_=>None}}
    fn validate_property(&self,p:&mut PropertyInfo)->bool {if p.property_name=="process_priority" {p.usage|=PropertyUsageFlags::READ_ONLY;true}else{false}}
    fn get_property(&self,name:&str)->Option<Variant>{match name {"count"=>Some(self.count.to_variant()),"payload"=>Some(self.payload.clone()),"computed"=>Some(999_i64.to_variant()),_=>name.strip_prefix("entry_").and_then(|i|i.parse::<usize>().ok()).filter(|i|*i<self.count as usize).map(|i|self.values[i].to_variant())}}
    fn set_property(&mut self,name:&str,v:&Variant)->bool {match name {
        "count"=>{let Ok(n)=v.try_to::<i64>() else{return false};if !(1..=8).contains(&n){return false};self.count=n;self.revision+=1;true},
        "payload"=>{self.payload=v.clone();true},
        _=>{if let Some(i)=name.strip_prefix("entry_").and_then(|i|i.parse::<usize>().ok()).filter(|i|*i<self.count as usize) {if let Ok(v)=v.try_to::<i64>() {self.values[i]=v;return true}}false}
    }}
    fn process(&mut self,owner:&mut Gd<Object>,_delta:f64) {
        if owner.has_meta("grow_on_process") {owner.remove_meta("grow_on_process");self.count=2;self.revision+=1;crate::bridge::notify_properties_changed(owner);}
    }
    fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"break_metadata",arguments:&[]},ScriptMethod{name:"repair_metadata",arguments:&[]},ScriptMethod{name:"grow",arguments:&[]},ScriptMethod{name:"ping",arguments:&[]}]}
    fn call_method(&mut self,owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{match name {
        "break_metadata"=>{self.broken=true;crate::bridge::notify_properties_changed(owner);Some(Variant::nil())},
        "repair_metadata"=>{self.broken=false;crate::bridge::notify_properties_changed(owner);Some(Variant::nil())},
        "grow"=>{self.count=3;self.revision+=1;crate::bridge::notify_properties_changed(owner);Some(Variant::nil())},
        "ping"=>{owner.notify_property_list_changed();Some(Variant::nil())},_=>None}}
}
'''
SOURCES={'dynamic_node.rs':SOURCE.replace('BASE','Node'),'dynamic_resource.rs':SOURCE.replace('BASE','Resource')}
start=SOURCES['dynamic_resource.rs'].index('    fn process(');end=SOURCES['dynamic_resource.rs'].index('    fn methods(',start)
SOURCES['dynamic_resource.rs']=SOURCES['dynamic_resource.rs'][:start]+SOURCES['dynamic_resource.rs'][end:]
PROBE=r'''extends SceneTree
var refreshes=0
func check(ok:bool,message:String)->bool:
    if ok:return true
    push_error(message);quit(1);return false
func _initialize():call_deferred("run")
func run():
    ProjectSettings.set_setting("rust_scripting/batch_callbacks",OS.get_cmdline_user_args().has("batch"))
    var node=Node.new();node.set_script(load("res://dynamic_node.rs"));root.add_child(node)
    node.property_list_changed.connect(func():refreshes+=1)
    node.set("count",4)
    if not check(refreshes==1 and node.get_property_list().any(func(p):return p.name=="entry_3"),"Setter schema refresh missing"):return
    if not check(node.property_can_revert("count") and node.property_get_revert("count")==1 and node.property_can_revert("payload") and node.property_get_revert("payload")==null,"Native revert/default nil missing"):return
    var native=node.get_property_list().filter(func(p):return p.name=="process_priority")[0]
    if not check(native.usage & PROPERTY_USAGE_READ_ONLY,"Native property validation missing"):return
    node.call("grow")
    if not check(refreshes==2 and not node.get_property_list().any(func(p):return p.name=="entry_3"),"Callback refresh did not remove property"):return
    node.call("ping")
    if not check(refreshes<6,"Refresh recursion"):return
    var gd=load("res://payload.gd").new();gd.label="from GDScript";gd.numbers=Array([2,7],TYPE_INT,"",null)
    node.set("entry_2",42);node.set("payload",gd)
    var packed=PackedScene.new();if not check(packed.pack(node)==OK,"Pack failed"):return
    if not check(ResourceSaver.save(packed,"user://dynamic.tscn")==OK,"Scene save failed"):return
    var scene=ResourceLoader.load("user://dynamic.tscn","",ResourceLoader.CACHE_MODE_IGNORE).instantiate()
    if not check(scene.get("count")==3 and scene.get("entry_2")==42 and scene.get("payload").label=="from GDScript" and scene.get("payload").numbers==[2,7],"Scene round trip lost dynamic data or nested GDScript resource"):return
    for ext in ["tres","res"]:
        var resource=Resource.new();resource.set_script(load("res://dynamic_resource.rs"));resource.set("count",3);resource.set("entry_2",77);resource.set("payload",gd)
        var path="user://dynamic."+ext
        if not check(ResourceSaver.save(resource,path)==OK,"Resource save failed"):return
        var restored=ResourceLoader.load(path,"",ResourceLoader.CACHE_MODE_IGNORE)
        if not check(restored.get("count")==3 and restored.get("entry_2")==77 and restored.get("payload").numbers.is_typed(),"Resource round trip lost data/type"):return
        var holder=load("res://holder.gd").new();holder.value=restored
        if not check(ResourceSaver.save(holder,"user://holder."+ext)==OK,"GDScript holder save failed"):return
        var back=ResourceLoader.load("user://holder."+ext,"",ResourceLoader.CACHE_MODE_IGNORE)
        if not check(back.value.get("entry_2")==77,"GDScript to Rust resource reference lost"):return
        if ext=="tres" and not check(not FileAccess.get_file_as_string(path).contains("computed"),"Non-STORAGE property persisted"):return
    node.set("count",node.property_get_revert("count"))
    if not check(node.get("count")==1 and not node.get_property_list().any(func(p):return p.name=="entry_1"),"Revert did not shrink schema"):return
    node.set_meta("grow_on_process",true)
    for i in range(3):await process_frame
    if not check(node.get("count")==2 and node.get_property_list().any(func(p):return p.name=="entry_1"),"Process/batch schema refresh missing"):return
    node.call("break_metadata")
    if not check(node.get_property_list().any(func(p):return p.name=="entry_1"),"Failing metadata provider erased last list"):return
    node.call("repair_metadata")
    if not check(node.get("count")==2 and node.property_get_revert("count")==1,"Metadata repair lost state/default"):return
    var nested=Node.new();nested.set_script(load("res://dynamic_node.rs"));root.add_child(nested)
    var once=[false]
    nested.property_list_changed.connect(func():
        if not once[0]:once[0]=true;nested.set("count",2))
    nested.set("count",4)
    for i in range(3):await process_frame
    if not check(nested.get("count")==2 and not nested.get_property_list().any(func(p):return p.name=="entry_2"),"Nested metadata refresh lost setter or did not coalesce"):return
    nested.free();scene.free();node.free()
    print("INSPECTOR_SERIALIZATION_PASS");quit(0)
'''
PAYLOAD='extends Resource\n@export var label:String\n@export var numbers:Array[int]=[]\n'
HOLDER='extends Resource\n@export var value:Resource\n'

EDITOR_PROBE=r'''@tool
extends EditorPlugin
var value:Resource
func _enter_tree():call_deferred("run")
func fields(node:Node)->Array:
    var found=[]
    if node is EditorProperty:found.append(str(node.get_edited_property()))
    for child in node.get_children():found.append_array(fields(child))
    return found
func check(ok:bool,message:String)->bool:
    if ok:return true
    push_error(message);get_tree().quit(1);return false
func run():
    await get_tree().process_frame;await get_tree().process_frame
    value=Resource.new();value.set_script(load("res://dynamic_resource.rs"))
    EditorInterface.inspect_object(value)
    for i in range(5):await get_tree().process_frame
    var inspector=EditorInterface.get_inspector()
    if not check(inspector.get_edited_object()==value and fields(inspector).has("entry_0"),"Inspector did not expose Rust editor property"):return
    var undo=get_undo_redo()
    undo.create_action("Rust dynamic schema",UndoRedo.MERGE_DISABLE,value)
    undo.add_do_property(value,"count",4);undo.add_undo_property(value,"count",1);undo.commit_action()
    for i in range(5):await get_tree().process_frame
    if not check(fields(inspector).has("entry_3"),"Inspector did not rebuild after setter"):return
    var history=undo.get_history_undo_redo(undo.get_object_history_id(value));history.undo()
    for i in range(5):await get_tree().process_frame
    if not check(not fields(inspector).has("entry_3") and value.get("count")==1,"Inspector undo did not rebuild schema"):return
    history.redo()
    for i in range(5):await get_tree().process_frame
    if not check(fields(inspector).has("entry_3") and value.get("count")==4,"Inspector redo did not rebuild schema"):return
    EditorInterface.inspect_object(null)
    print("EDITOR_INSPECTOR_UNDO_PASS");get_tree().quit(0)
'''
