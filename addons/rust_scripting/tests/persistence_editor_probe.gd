@tool
extends EditorPlugin
var failed:=false
func _enter_tree():run.call_deferred()
func check(ok:bool,message:String)->bool:
 if not ok:failed=true;push_error(message);get_tree().quit(1)
 return ok
func frames(n:=5):
 for i in range(n):await get_tree().process_frame
func properties(root:Node)->Dictionary:
 var found={}
 if root is EditorProperty:found[str(root.get_edited_property())]=root
 for child in root.get_children():found.merge(properties(child))
 return found
func find_signal(item:TreeItem)->TreeItem:
 while item!=null:
  var meta=item.get_metadata(0)
  if meta is Dictionary and meta.get("name")=="pulse":return item
  var child=find_signal(item.get_first_child())
  if child!=null:return child
  item=item.get_next()
 return null
func warning_visible(item:TreeItem)->bool:
 while item!=null:
  for i in item.get_button_count(0):
   if item.get_button_tooltip_text(0,i).contains("F05 visible warning"):return true
  if warning_visible(item.get_first_child()):return true
  item=item.get_next()
 return false
func rename_adapter(script:Script,uid:int)->bool:
 var dock=EditorInterface.get_file_system_dock()
 dock.navigate_to_path("res://adapter.rs");await frames(10)
 var focused:=false
 for list in dock.find_children("*","ItemList",true,false):
  for i in list.item_count:
   if list.get_item_metadata(i) is String and list.get_item_metadata(i)=="res://adapter.rs":list.select(i);list.grab_focus();focused=true
 for tree in dock.find_children("*","Tree",true,false):
  if tree.get_selected()!=null and tree.get_selected().get_metadata(0) is String and tree.get_selected().get_metadata(0)=="res://adapter.rs":tree.grab_focus();focused=true
 if not check(focused,"FileSystem selected source for native rename"):return false
 var key=InputEventKey.new();key.keycode=KEY_F2;key.pressed=true
 get_viewport().push_input(key);await frames()
 var renamed:=false
 for edit in get_tree().root.find_children("*","LineEdit",true,false):
  if edit.is_visible_in_tree() and edit.text=="adapter.rs":
   edit.text="adapter_moved.rs";edit.text_submitted.emit(edit.text);renamed=true;break
 if not check(renamed,"Native FileSystem rename editor"):return false
 await frames(30)
 if not check(script.resource_path=="res://adapter_moved.rs" and ResourceLoader.get_resource_uid(script.resource_path)==uid,"Native rename preserves Script/UID identity"):return false
 var fresh=Node3D.new();fresh.set_script(script)
 var live:=fresh.get("count")!=null
 fresh.free()
 return check(live,"Renamed script keeps compiled behavior until new process")
func run():
 await frames(10)
 var rust:EditorPlugin
 for candidate in get_tree().root.find_children("*","EditorPlugin",true,false):
  if candidate.get_script()!=null and candidate.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":rust=candidate
 if not check(rust!=null,"Rust editor plug-in"):return
 rust.set("_build_pending",false)
 EditorInterface.open_scene_from_path("res://editor_scene.tscn")
 await frames(15)
 var node=EditorInterface.get_edited_scene_root()
 EditorInterface.inspect_object(node)
 await frames()
 var inspector=EditorInterface.get_inspector()
 var widgets=properties(inspector)
 for field in ["count","offset","target","numbers"]:
  if not check(widgets.has(field),"Native Inspector widget "+field):return
 var count:EditorProperty=widgets.count
 # Use the native EditorProperty change signal and editor history, not a direct setter.
 count.emit_changed("count",24)
 await frames()
 if not check(node.get("count")==24,"Inspector property signal writes typed Rust field"):return
 var undo=get_undo_redo().get_history_undo_redo(get_undo_redo().get_object_history_id(node))
 undo.undo();await frames()
 if not check(node.get("count")==0,"Native Inspector undo"):return
 undo.redo();await frames()
 if not check(node.get("count")==24,"Native Inspector redo"):return
 if not check(node.property_can_revert("target") and node.property_get_revert("target")==null,"Inspector nil revert"):return
 var metadata=node.get_property_list()
 if not check(metadata.any(func(p):return p.name=="Movement" and p.usage & PROPERTY_USAGE_GROUP),"Inspector group metadata"):return
 if not check(metadata.any(func(p):return p.name=="count" and p.hint==PROPERTY_HINT_RANGE),"Inspector range metadata"):return
 var warning:=false
 for tree in EditorInterface.get_base_control().find_children("*","Tree",true,false):
  warning=warning or warning_visible(tree.get_root())
 if not check(warning,"Native scene-tree configuration warning is visible"):return
 var second=Node3D.new();second.name="Second";second.set_script(load("res://adapter.rs"));node.add_child(second);second.owner=node
 var selection=EditorInterface.get_selection();selection.clear();selection.add_node(node);selection.add_node(second)
 await frames(10)
 var multi=inspector.get_edited_object()
 if not check(multi!=null and multi.get_class()=="MultiNodeEdit","Native multi-object Inspector"):return
 widgets=properties(inspector)
 if not check(widgets.has("count"),"Common typed field on multi-object Inspector"):return
 widgets.count.emit_changed("count",38);await frames()
 if not check(node.get("count")==38 and second.get("count")==38,"Multi-object edit reaches both Rust instances"):return
 selection.clear();second.free()
 var inert=Resource.new();inert.set_script(load("res://inert.rs"))
 EditorInterface.inspect_object(inert);await frames()
 if not check(properties(inspector).has("value") and inert.get("value")==7,"Inert editor default without getter"):return
 properties(inspector).value.emit_changed("value",31);await frames()
 if not check(inert.get("value")==31,"Inert editor value without setter"):return
 if not check(ResourceSaver.save(inert,"res://inert-data.tres")==OK,"Save inert storage"):return
 var restored=ResourceLoader.load("res://inert-data.tres","",ResourceLoader.CACHE_MODE_IGNORE)
 if not check(restored.get("value")==31,"Reload inert storage without user initialization"):return
 var script=load("res://adapter.rs")
 if not check(ResourceSaver.save(script,"res://adapter.rs")==OK and FileAccess.file_exists("res://adapter.rs.uid"),"Rust UID sidecar creation"):return
 var uid=ResourceLoader.get_resource_uid("res://adapter.rs")
 if not check(uid>=0 and ResourceUID.text_to_id(FileAccess.get_file_as_string("res://adapter.rs.uid").strip_edges())==uid,"UID identity"):return
 EditorInterface.inspect_object(node)
 EditorInterface.get_selection().clear();EditorInterface.get_selection().add_node(node)
 EditorInterface.edit_script(script)
 await frames(10)
 # Native Signals dock activates the signal, then the native connection dialog
 # requests make_function through Godot's Script Editor.
 var signal_tree:Tree
 var item:TreeItem
 for tree in EditorInterface.get_base_control().find_children("*","Tree",true,false):
  var found=find_signal(tree.get_root())
  if found!=null:signal_tree=tree;item=found
 if not check(item!=null,"Native Signals dock contains typed pulse"):return
 item.select(0);signal_tree.item_activated.emit()
 await frames()
 var dialogs=get_tree().root.find_children("*","ConnectDialog",true,false)
 if not check(not dialogs.is_empty(),"Native connection dialog opens"):return
 var dialog:ConfirmationDialog=dialogs[0]
 for edit in dialog.find_children("*","LineEdit",true,false):
  if edit.accessibility_name=="Receiver Method":edit.text="_on_native_pulse";edit.text_changed.emit(edit.text)
 dialog.get_ok_button().pressed.emit()
 await frames(10)
 var edit:CodeEdit=EditorInterface.get_script_editor().get_current_editor().get_base_editor()
 if not check(edit.text.contains("#[crate::rust_handlers]") and edit.text.contains("fn _on_native_pulse") and edit.text.contains("value: i64"),"Native make_function generated typed Rust handler"):return
 edit.text=edit.text.replace("// Handle the signal here.","self.count = value;")
 if DisplayServer.get_name()=="headless":
  # Dummy rendering has no thumbnail texture. Exercise storage, while the X11
  # campaign uses the actual editor Save All path below.
  var packed=PackedScene.new();packed.pack(node);ResourceSaver.save(packed,"res://editor_scene.tscn")
 else:EditorInterface.save_all_scenes()
 for menu in EditorInterface.get_script_editor().find_children("*","MenuButton",true,false):
  if menu.text=="File":menu.get_popup().id_pressed.emit(7) # pinned FILE_MENU_SAVE_ALL
 await frames(10)
 if not check(FileAccess.get_file_as_string("res://adapter.rs").contains("self.count = value;"),"Save All saved author source"):return
 if not await rename_adapter(script,uid):return
 if DisplayServer.get_name()!="headless":get_viewport().get_texture().get_image().save_png(ProjectSettings.globalize_path("res://../inspector.png"))
 EditorInterface.inspect_object(null)
 if not failed:print("PERSISTENCE_EDITOR_PASS")
 get_tree().quit(1 if failed else 0)
