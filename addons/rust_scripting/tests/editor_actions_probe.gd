@tool
extends EditorPlugin
var plugin: EditorPlugin
var language: Object
var actions: RefCounted
var paused_pid := 0
var failed := false
var metrics := {"calls_ms":[],"heartbeat_ms":[],"scenarios":[]}
const PATH := "res://rust_domain/core/src/lib.rs"
const HELPER := "res://rust_domain/core/src/helper.rs"
const CONSUMER := "res://rust_domain/core/src/consumer.rs"
var original := ""

func _enter_tree() -> void:
	_run.call_deferred()

func fail(message: String) -> void:
	failed = true
	if paused_pid != 0:
		OS.execute("kill",PackedStringArray(["-CONT",str(paused_pid)]))
	push_error(message)
	get_tree().quit(1)

func frame() -> void:
	var start := Time.get_ticks_usec()
	await get_tree().process_frame
	metrics.heartbeat_ms.append((Time.get_ticks_usec()-start)/1000.0)

func cancelled_within_deadline(reason: String) -> bool:
	# The production coordinator polls every 100 ms. Frame counts are not a
	# duration: X11 without VSync can render ten frames before one poll.
	var started := Time.get_ticks_msec()
	while not actions.get("_pending").is_empty() and Time.get_ticks_msec()-started<1000:
		await frame()
	if not actions.get("_pending").is_empty():
		fail(reason+" within 1000 ms");return false
	if not metrics.has("cancellation_ms"):metrics["cancellation_ms"]=[]
	metrics.cancellation_ms.append(Time.get_ticks_msec()-started)
	return true

func open(path: String) -> CodeEdit:
	get_editor_interface().edit_script(load(path))
	await frame()
	return get_editor_interface().get_script_editor().get_current_editor().get_base_editor() as CodeEdit

func point(edit: CodeEdit, token: String, last := true) -> void:
	var offset := edit.text.rfind(token) if last else edit.text.find(token)
	var before := edit.text.substr(0,offset)
	var line := before.count("\n")
	var column := before.length()-before.rfind("\n")-1
	edit.set_caret_line(line)
	edit.set_caret_column(column+mini(2,token.length()))
	edit.grab_focus()

func request(kind: String, argument := "", ready := true) -> Dictionary:
	var started := Time.get_ticks_usec()
	var id: int = actions.start(kind,argument)
	metrics.calls_ms.append((Time.get_ticks_usec()-started)/1000.0)
	if id == 0:
		fail("Action could not queue: "+kind)
		return {}
	var deadline := Time.get_ticks_msec()+120000
	while not actions.get("_pending").is_empty() and Time.get_ticks_msec()<deadline:
		await frame()
	if not actions.get("_pending").is_empty():
		fail("UI action did not finish: "+kind)
		return {}
	var result: Dictionary=actions.last_response
	if ready and result.get("status")!="ready":
		fail("Action failed: "+kind+" "+str(result))
	return result

func warm(edit: CodeEdit) -> void:
	var source := edit.text
	edit.text += "\nfn warm(){let _=String::;}\n"
	point(edit,"String::")
	edit.set_caret_column(edit.get_caret_column()+6)
	edit.request_code_completion(true)
	var deadline := Time.get_ticks_msec()+120000
	while Time.get_ticks_msec()<deadline:
		for option in edit.get_code_completion_options():
			if String(option.get("display_text","")).begins_with("new — "):
				edit.text=source
				await frame()
				return
		await frame()
	fail("Analyzer did not warm: "+str(language.call("analyzer_status")))

func stop_server() -> void:
	paused_pid=int(JSON.parse_string(language.call("analyzer_metrics")).pid)
	suspend_process(paused_pid,true)

func resume_server() -> void:
	suspend_process(paused_pid,false)
	paused_pid=0

# Freeze the analyzer to exercise cancellation: SIGSTOP/SIGCONT on POSIX,
# NtSuspendProcess/NtResumeProcess through the qualification Python on Windows.
func suspend_process(pid:int, stop:bool) -> void:
	if OS.get_name()!="Windows":
		OS.execute("kill",PackedStringArray(["-STOP" if stop else "-CONT",str(pid)]));return
	var call:="NtSuspendProcess" if stop else "NtResumeProcess"
	var code:="import ctypes,sys;k=ctypes.windll.kernel32;h=k.OpenProcess(0x0800,False,int(sys.argv[1]));"+\
		"assert h,'OpenProcess failed';r=getattr(ctypes.windll.ntdll,'%s')(h);k.CloseHandle(h);sys.exit(r)" % call
	var output:=[]
	var status:=OS.execute(OS.get_environment("RUST_QUALIFICATION_PYTHON"),PackedStringArray(["-c",code,str(pid)]),output,true)
	if status!=0:fail("Could not %s the analyzer process: %s" % ["suspend" if stop else "resume","".join(output)])

func visit_icons(item: TreeItem, wanted: Dictionary) -> void:
	while item!=null:
		var data = item.get_metadata(0)
		if data is String and wanted.has(data) and item.get_icon(0)==plugin.call("_rust_file_icon",data):
			wanted[data]=true
		if item.get_text(0)=="IconNode3D":
			var expected=get_editor_interface().get_base_control().get_theme_icon("Node3D","EditorIcons")
			if item.get_icon(0)==expected:metrics["native_node_icon"]=true
		visit_icons(item.get_first_child(),wanted)
		item=item.get_next()

func check_icons() -> void:
	await open(PATH)
	await open("res://adapter.rs")
	plugin.call("_refresh_rust_script_editor_icons")
	var script_icons := {PATH:false,"res://adapter.rs":false}
	for list in get_editor_interface().get_script_editor().find_children("*","ItemList",true,false):
		for index in range(list.item_count):
			var path: String=list.get_item_tooltip(index)
			if script_icons.has(path) and list.get_item_icon(index)==plugin.call("_rust_file_icon",path):
				script_icons[path]=true
	if not script_icons.values().all(func(v):return v):
		fail("Script Editor role icons missing");return
	var stock=get_editor_interface().get_base_control().get_theme_icon("Script","EditorIcons")
	if plugin.get("_pure_rust_icon").get_width()!=stock.get_width() or plugin.get("_godot_rust_icon").get_width()!=stock.get_width():
		fail("Rust file icon size differs from stock editor icons");return
	for path in script_icons:
		get_editor_interface().get_file_system_dock().navigate_to_path(path)
		for i in range(5):await frame()
		plugin.call("_refresh_rust_file_icons")
		var found := {path:false}
		for tree in get_editor_interface().get_file_system_dock().find_children("*","Tree",true,false):visit_icons(tree.get_root(),found)
		for list in get_editor_interface().get_file_system_dock().find_children("*","ItemList",true,false):
			for index in range(list.item_count):
				if list.get_item_metadata(index)==path and (list.get_item_icon(index)==plugin.call("_rust_file_icon",path) or list.get_item_tag_icon(index)==plugin.call("_rust_file_icon",path)):
					found[path]=true
		if not found[path]:
			fail("FileSystem role icon missing: "+path);return
	get_editor_interface().open_scene_from_path("res://icon_scene.tscn")
	for i in range(10):await frame()
	for tree in get_editor_interface().get_base_control().find_children("*","Tree",true,false):visit_icons(tree.get_root(),{})
	var root := get_editor_interface().get_edited_scene_root()
	if root==null or int(root.get("events"))<1:
		fail("Godot scene signal did not reach the existing reflected Rust method");return
	metrics["existing_signal_connection"] = true
	if not metrics.get("native_node_icon",false):
		fail("Attached Rust changed the native scene-node icon");return
	metrics.scenarios.append("FileSystem/Script Editor icons, stock size, node icon and existing signal handler")
	if DisplayServer.get_name()!="headless":
		await get_tree().process_frame
		get_viewport().get_texture().get_image().save_png(ProjectSettings.globalize_path("res://../editor-actions.png"))

func check_templates() -> void:
	plugin.call("_show_new_pure_module_from_filesystem",["res://"])
	plugin.get("_pure_module_dialog").hide()
	plugin.call("_create_pure_module","res://created_pure.rs")
	var pure := FileAccess.get_file_as_string("res://created_pure.rs")
	if pure.begins_with("// godot-rust-script") or "RustNodeScript" in pure:
		fail("Pure Rust creation used the attachable template");return
	var pure_script=load("res://created_pure.rs")
	if pure_script==null or pure_script.can_instantiate():
		fail("Pure Rust template was not editable/nonattachable");return
	var scene_root := get_editor_interface().get_edited_scene_root()
	get_editor_interface().get_selection().clear()
	get_editor_interface().get_selection().add_node(scene_root)
	var dialogs := get_tree().root.find_children("*","ScriptCreateDialog",true,false)
	if dialogs.is_empty():
		fail("Native Attach Script dialog missing");return
	var dialog: ScriptCreateDialog=dialogs[0]
	dialog.config("Node3D","res://created_adapter.rs",false,true)
	var language_menu: OptionButton
	var rust_index := -1
	for menu in dialog.find_children("*","OptionButton",true,false):
		for index in range(menu.item_count):
			if menu.get_item_text(index)=="Rust":
				language_menu=menu;rust_index=index
	if language_menu==null:
		fail("Rust absent from native Attach Script language menu");return
	language_menu.select(rust_index)
	language_menu.item_selected.emit(rust_index)
	dialog.popup_centered()
	for i in range(5):await frame()
	dialog.get_ok_button().pressed.emit()
	for i in range(10):await frame()
	dialog.hide()
	if not FileAccess.file_exists("res://created_adapter.rs"):
		fail("Native Attach Script did not create the Rust source");return
	var adapter := FileAccess.get_file_as_string("res://created_adapter.rs")
	if not adapter.begins_with("// godot-rust-script") or not "RustNodeScript" in adapter or not "godot-rust-base: Node3D" in adapter:
		fail("Native Attach Script generated the wrong Rust template");return
	metrics["templates"] = true
	metrics.scenarios.append("native Attach Script and FileSystem pure module templates")

func _run() -> void:
	for candidate in get_tree().root.find_children("*","EditorPlugin",true,false):
		if candidate.get_script()!=null and candidate.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":
			plugin=candidate
	if plugin==null:
		fail("Rust plug-in missing");return
	language=plugin.call("_find_rust_language")
	actions=plugin.get("_editor_actions")
	if language==null or actions==null:
		fail("Async action service missing");return
	# Normal plugin processing stays enabled: real scanning, LSP polling and UI work.
	plugin.set("_build_pending",false)
	# Plain text sorts before Rust. Its CodeEdit must never be paired with a Script.
	var script_editor := get_editor_interface().get_script_editor()
	for menu in script_editor.find_children("*","MenuButton",true,false):
		if menu.text=="File":menu.get_popup().id_pressed.emit(2) # pinned FILE_MENU_OPEN
	for dialog in script_editor.find_children("*","EditorFileDialog",true,false):
		dialog.file_selected.emit("res://000_notes.txt")
		dialog.hide()
	for i in range(5):await frame()
	var edit := await open(PATH)
	original=edit.text
	var mapped: Dictionary=actions.documents()
	if script_editor.get_open_script_editors().size()<=script_editor.get_open_scripts().size() or mapped.get(PATH,{}).get("source","")!=original:
		fail("Plain-text tab confused Rust document identities");return
	metrics["mixed_text_tabs"] = true
	await warm(edit)
	point(edit,"contract_target")
	var hover := await request("hover")
	if not "Documentation from the real" in str(hover):
		fail("Live hover did not return the source Rustdoc");return
	plugin.get("_insight_dialog").hide()
	point(edit,"contract_target")
	var refs := await request("references")
	if refs.get("data",{}).get("locations",[]).size()<3:
		fail("Cross-file references missing");return
	point(edit,"contract_target")
	var navigation := await request("definition")
	if navigation.get("data",{}).get("locations",[]).is_empty():
		fail("Definition missing");return
	edit=await open(PATH);point(edit,"contract_target")
	var call_started := Time.get_ticks_usec()
	edit.symbol_validate.emit("contract_target")
	edit.symbol_lookup.emit("contract_target",edit.get_caret_line(),edit.get_caret_column())
	metrics.calls_ms.append((Time.get_ticks_usec()-call_started)/1000.0)
	var native_deadline := Time.get_ticks_msec()+120000
	while not actions.get("_pending").is_empty() and Time.get_ticks_msec()<native_deadline:await frame()
	if actions.last_response.get("status")!="ready" or actions.last_response.get("data",{}).get("locations",[]).is_empty():
		fail("Native CodeEdit symbol lookup did not deliver asynchronously");return
	metrics["native_symbol_lookup"] = true
	metrics.scenarios.append("live hover/reference/definition + unicode")
	edit=await open(PATH)
	point(edit,"contract_target")
	await request("rename","renamed_target")
	if plugin.get("_pending_rename").size()<3:
		fail("Rename did not include multiple source files");return
	var helper := await open(HELPER)
	helper.begin_complex_operation();helper.insert_text("// unsaved change\n",0,0);helper.end_complex_operation()
	await actions.apply_edits(plugin.get("_pending_rename").duplicate(true),plugin.get("_pending_edit_sources").duplicate(true),"stale rename")
	if edit.text!=original or "renamed_target" in helper.text:
		fail("Stale preview changed sources");return
	helper.undo()
	metrics.scenarios.append("stale unsaved preview rejected without partial writes")
	edit=await open(PATH);point(edit,"contract_target")
	await request("rename","renamed_target")
	plugin.get("_rename_preview").hide()
	await actions.apply_edits(plugin.get("_pending_rename").duplicate(true),plugin.get("_pending_edit_sources").duplicate(true),"live rename")
	var docs: Dictionary=actions.documents()
	for path in [PATH,HELPER,CONSUMER]:
		if not docs.has(path) or String(docs[path].editor.text) != FileAccess.get_file_as_string(path).replace("\r\n","\n").replace("contract_target","renamed_target"):
			fail("Multi-buffer rename failed for "+path);return
		if "renamed_target" in FileAccess.get_file_as_string(path):
			fail("Refactor wrote disk before Save All");return
	var transaction: RefCounted=actions.get("_last_transaction")
	var history := plugin.get_undo_redo().get_history_undo_redo(0)
	history.undo()
	if transaction.applied or not transaction.matches(true):
		fail("Grouped native undo failed");return
	history.redo()
	if not transaction.applied or not transaction.matches(false):
		fail("Grouped native redo failed");return
	edit=await open(PATH);edit.grab_focus()
	for i in range(25):await frame()
	var undo_event := InputEventKey.new()
	undo_event.keycode=KEY_Z;undo_event.ctrl_pressed=true;undo_event.pressed=true
	get_viewport().push_input(undo_event)
	for i in range(5):await frame()
	if transaction.applied or not transaction.matches(true):
		fail("Ctrl+Z did not undo the whole Rust workspace transaction");return
	var redo_event := InputEventKey.new()
	redo_event.keycode=KEY_Z;redo_event.ctrl_pressed=true;redo_event.shift_pressed=true;redo_event.pressed=true
	get_viewport().push_input(redo_event)
	for i in range(5):await frame()
	if not transaction.applied or not transaction.matches(false):
		fail("Ctrl+Shift+Z did not redo the whole Rust workspace transaction");return
	metrics["native_shortcuts"] = true
	metrics.scenarios.append("multi-file preview/apply + EditorUndoRedoManager + closed-file buffers")
	history.undo()
	edit=await open(PATH);point(edit,"contract_target")
	var before_action := edit.text
	edit.begin_complex_operation();edit.insert_text("\npub fn action_probe()->i32{12345}\n",edit.get_line_count()-1,edit.get_line(edit.get_line_count()-1).length());edit.end_complex_operation()
	point(edit,"12345")
	var quickfix := await request("code_actions")
	plugin.get("_actions_dialog").hide()
	var selected := {}
	for candidate in quickfix.get("data",{}).get("actions",[]):
		if not candidate.has("disabled_reason") and not candidate.get("edits",[]).is_empty():
			selected=candidate;break
	if selected.is_empty():
		fail("No real editable Rust assist returned: "+str(quickfix));return
	var before_fix := edit.text
	await actions.apply_edits(selected.edits,quickfix.data.expected_sources,String(selected.title))
	if edit.text==before_fix:
		fail("Rust quick fix did not apply");return
	plugin.get_undo_redo().get_history_undo_redo(0).undo()
	if edit.text!=before_fix:
		fail("Rust quick fix undo failed");return
	edit.undo()
	if edit.text!=before_action:
		fail("Rust assist damaged previous buffer history");return
	metrics.scenarios.append("live assist preview/apply/undo")
	# Resolve default features, host-target cfg and another workspace crate.
	for token in ["featured","platform_marker"]:
		var before_feature := edit.text
		edit.text += "\nfn feature_probe(){let _=%s();}\n" % token
		point(edit,token)
		var resolved := await request("definition")
		if resolved.get("data",{}).get("locations",[]).is_empty():
			fail("Cargo feature/target definition missing: "+token);return
		edit.text=before_feature
	edit.text += "\nfn utility_probe(){let _=utility::independent();}\n"
	point(edit,"independent")
	var utility := await request("definition")
	if not "utility/src/lib.rs" in str(utility):
		fail("Workspace dependency navigation missing");return
	edit=await open(PATH);edit.text=before_action
	var second := await open("res://second_core/src/lib.rs")
	point(second,"second")
	var second_result := await request("definition")
	if not "second_core/src/lib.rs" in str(second_result):
		fail("Second Cargo project was not analyzed");return
	metrics.scenarios.append("multiple Cargo roots, workspace, default features and host cfg")
	edit=await open(PATH);point(edit,"contract_target")
	stop_server()
	plugin.get("_references").clear();plugin.get("_references").add_item("sentinel")
	var started := Time.get_ticks_usec()
	var id: int=actions.start("references")
	metrics.calls_ms.append((Time.get_ticks_usec()-started)/1000.0)
	if id<=0 or actions.get("_pending").is_empty():
		fail("Paused analyzer did not queue the cancellation probe");return
	var previous_caret := Vector2i(edit.get_caret_line(),edit.get_caret_column())
	edit.set_caret_column(0)
	if previous_caret==Vector2i(edit.get_caret_line(),edit.get_caret_column()):
		fail("Cancellation probe did not move the caret");return
	if not await cancelled_within_deadline("Caret movement did not cancel pending action"):return
	point(edit,"contract_target")
	actions.start("hover")
	edit.begin_complex_operation();edit.insert_text("\n// typing while pending\n",edit.get_line_count()-1,edit.get_line(edit.get_line_count()-1).length());edit.end_complex_operation()
	if not await cancelled_within_deadline("Source change did not cancel pending action"):return
	edit.undo()
	var scratch := await open("res://scratch.rs")
	point(scratch,"scratch")
	actions.start("hover")
	DirAccess.remove_absolute(ProjectSettings.globalize_path("res://scratch.rs"))
	var cancel_deadline := Time.get_ticks_msec()+1000
	while not actions.get("_pending").is_empty() and Time.get_ticks_msec()<cancel_deadline:await frame()
	if not actions.get("_pending").is_empty():
		fail("Deleted file did not cancel pending action");return
	var restored=FileAccess.open("res://scratch.rs",FileAccess.WRITE);restored.store_string("pub fn scratch()->usize{0}\n");restored.close()
	resume_server()
	for i in range(20):await frame()
	if plugin.get("_references").get_item_text(0)!="sentinel":
		fail("Stale references reached the UI");return
	metrics.scenarios.append("delayed reply + caret/source/deleted-file cancellation + heartbeat")
	edit=await open(PATH)
	stop_server()
	started=Time.get_ticks_usec();plugin.call("_restart_analyzer");metrics["restart_call_ms"]=(Time.get_ticks_usec()-started)/1000.0
	paused_pid=0
	if metrics.restart_call_ms>100:
		fail("Analyzer restart blocked UI");return
	await warm(edit)
	metrics.scenarios.append("nonblocking restart of suspended analyzer")
	edit=await open("res://adapter.rs")
	await warm(edit)
	point(edit,"adapter_value")
	var adapter_hover := await request("hover")
	if not "Adapter author documentation" in str(adapter_hover):
		fail("Adapter hover did not use original author source");return
	plugin.get("_insight_dialog").hide()
	point(edit,"adapter_value")
	var adapter_refs := await request("references")
	if adapter_refs.get("data",{}).get("locations",[]).size()<2:
		fail("Adapter references missing");return
	point(edit,"adapter_value")
	var adapter_definition := await request("definition")
	var adapter_locations: Array=adapter_definition.get("data",{}).get("locations",[])
	if adapter_locations.is_empty() or adapter_locations[0].path!="res://adapter.rs" or int(adapter_locations[0].line)!=edit.text.split("\n").find("fn adapter_value()->i64{42}"):
		fail("Adapter definition did not map to original source line");return
	edit=await open("res://adapter.rs");point(edit,"adapter_value")
	var adapter_before := edit.text
	var adapter_rename := await request("rename","renamed_adapter_value")
	plugin.get("_rename_preview").hide()
	await actions.apply_edits(adapter_rename.data.edits,adapter_rename.data.expected_sources,"adapter rename")
	if edit.text!=adapter_before.replace("adapter_value","renamed_adapter_value"):
		fail("Adapter rename changed original source incorrectly");return
	plugin.get_undo_redo().get_history_undo_redo(0).undo()
	if edit.text!=adapter_before:
		fail("Adapter rename undo failed");return
	edit.text += "\nfn format_me( )-> i32 {42}\n"
	var before := edit.text
	started=Time.get_ticks_usec();actions.format_current();metrics.calls_ms.append((Time.get_ticks_usec()-started)/1000.0)
	var deadline := Time.get_ticks_msec()+30000
	while actions.get("_format_thread")!=null and Time.get_ticks_msec()<deadline:
		await frame()
	if edit.text==before or not "fn format_me() -> i32" in edit.text:
		fail("Async formatter did not apply to attached Rust");return
	metrics.scenarios.append("async rustfmt + buffer undo")
	var WorkspaceEdit=load("res://addons/rust_scripting/rust_workspace_edit.gd")
	if WorkspaceEdit.utf16_index("🚀x",1)!=-1 or WorkspaceEdit.utf16_index("🚀x",2)!=1:
		fail("UTF-16 surrogate boundary not enforced");return
	var transformed: Dictionary=WorkspaceEdit.transform("a🚀b\r\nc",[{"line":0,"column":3,"end_line":0,"end_column":4,"new_text":"B"}])
	if transformed.get("text")!="a🚀B\r\nc":
		fail("CRLF/Unicode edit changed unrelated bytes");return
	if not WorkspaceEdit.transform("// godot-rust-script\nfn x(){}",[{"line":0,"column":0,"end_line":0,"end_column":0,"new_text":"use foo;\n"}]).has("error"):
		fail("Refactor moved the required script marker");return
	if not WorkspaceEdit.transform("abcdef",[{"line":0,"column":1,"end_line":0,"end_column":4,"new_text":"x"},{"line":0,"column":2,"end_line":0,"end_column":5,"new_text":"y"}]).has("error"):
		fail("Overlapping edits were accepted");return
	if WorkspaceEdit.safe_target("res://../outside.rs") or WorkspaceEdit.safe_target("res://addons/rust_scripting/rust/src/lib.rs"):
		fail("Unsafe edit destination accepted");return
	metrics.scenarios.append("CRLF + UTF-16 + overlap/path/marker guards")
	var highlighter=load("res://addons/rust_scripting/rust_highlighter.gd").new()
	highlighter.set_semantic_tokens([{"line":0,"column":2,"length":1,"kind":"function"},{"line":0,"column":1,"length":1,"kind":"variable"}],"🚀x")
	if highlighter.get("_semantic_lines")[0].size()!=1 or highlighter.get("_semantic_lines")[0][0].start!=1:
		fail("Semantic highlighting did not respect UTF-16 boundaries");return
	metrics["semantic_tokens"] = true
	await check_icons()
	if failed:return
	await check_templates()
	if failed:return
	metrics.calls_ms.sort();metrics.heartbeat_ms.sort()
	metrics["call_p99_ms"]=metrics.calls_ms[ceili(metrics.calls_ms.size()*.99)-1]
	metrics["heartbeat_p99_ms"]=metrics.heartbeat_ms[ceili(metrics.heartbeat_ms.size()*.99)-1]
	if metrics.call_p99_ms>100 or metrics.heartbeat_p99_ms>250:
		fail("Editor responsiveness budget exceeded: "+str(metrics));return
	metrics["analyzer"]=JSON.parse_string(language.call("analyzer_metrics"))
	print("EDITOR_ACTIONS_JSON:",JSON.stringify(metrics))
	get_tree().quit(0)
