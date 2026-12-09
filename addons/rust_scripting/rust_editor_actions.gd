@tool
extends RefCounted
## Main-thread UI coordinator. Analysis and snapshots run in the Rust LSP worker.
const WorkspaceEdit = preload("res://addons/rust_scripting/rust_workspace_edit.gd")
var _host: WeakRef
var _pending := {}
var _tracked: CodeEdit
var _last_transaction: RefCounted
var _applying := false
var _resource_transaction: RefCounted
var _format_thread: Thread
var _format_context := {}
var _hover: PopupPanel
var _hover_text: RichTextLabel
var last_response := {}
var _tracked_path := ""
var documents_available := true

func setup(host: EditorPlugin) -> void:
	_host = weakref(host)
	_hover = PopupPanel.new()
	_hover.size = Vector2i(640, 260)
	_hover_text = RichTextLabel.new()
	_hover_text.custom_minimum_size = Vector2(600, 220)
	_hover_text.selection_enabled = true
	_hover.add_child(_hover_text)
	host._dock.add_child(_hover)

func host() -> EditorPlugin:
	return _host.get_ref() if _host != null else null

func documents() -> Dictionary:
	var script_editor := host().get_editor_interface().get_script_editor()
	var scripts := script_editor.get_open_scripts()
	# get_open_scripts excludes TextFile tabs; the editor list includes them.
	# Filter by the pinned engine's concrete script editor before pairing.
	var editors := script_editor.get_open_script_editors().filter(func(editor): return editor.is_class("ScriptTextEditor"))
	documents_available = scripts.size() == editors.size()
	if not documents_available:
		return {}
	var result := {}
	for index in range(scripts.size()):
		if host()._is_rust_source(scripts[index]):
			var edit: CodeEdit = editors[index].get_base_editor() as CodeEdit
			if edit != null:
				result[String(scripts[index].resource_path)] = {"source":edit.text,"editor":edit}
	return result

func all_documents() -> Dictionary:
	var script_editor := host().get_editor_interface().get_script_editor()
	var scripts := script_editor.get_open_scripts()
	var editors := script_editor.get_open_script_editors().filter(func(editor):return editor.is_class("ScriptTextEditor"))
	var result := {}
	documents_available=scripts.size()==editors.size()
	if not documents_available:return result
	for index in range(scripts.size()):
		var edit: CodeEdit=editors[index].get_base_editor() as CodeEdit
		if edit!=null:result[String(scripts[index].resource_path)]={"source":edit.text,"editor":edit}
	return result

func buffers() -> Dictionary:
	var result := {}
	var docs := documents()
	for path in docs:
		result[path] = docs[path].source
	return result

func _context_at(edit: CodeEdit, path: String, line: int, column: int) -> Dictionary:
	var point := WorkspaceEdit.offset(edit.text, line, _utf16_column(edit.get_line(line), column))
	if point < 0:
		return {}
	return {"path":path,"edit":edit,"source":edit.text,"line":line,"column":column,
		"code":edit.text.substr(0,point)+"\uffff"+edit.text.substr(point),"caret_line":edit.get_caret_line(),"caret_column":edit.get_caret_column()}

func context() -> Dictionary:
	var data: Dictionary = host()._rust_cursor_context()
	if data.is_empty():
		return {}
	return _context_at(data.edit, data.path, data.edit.get_caret_line(), data.edit.get_caret_column())

func current(data: Dictionary) -> bool:
	if host() == null or not is_instance_valid(data.get("edit")):
		return false
	var script_editor := host().get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	return script != null and FileAccess.file_exists(String(data.path).get_slice("::",0)) and String(script.resource_path) == data.path and data.edit.text == data.source and data.edit.get_caret_line() == data.caret_line and data.edit.get_caret_column() == data.caret_column

func start(kind: String, argument := "", supplied := {}) -> int:
	var data: Dictionary = context() if supplied.is_empty() else supplied
	if data.is_empty() or _applying:
		return 0
	var language: Object = host()._analyzer_language
	if language == null or not language.has_method("analyzer_request"):
		host()._set_status("Restart the editor to load asynchronous Rust analysis tools.")
		return 0
	cancel()
	var sources := buffers()
	if not documents_available:
		host()._set_status("Rust action rejected: open script/editor identities could not be matched safely.")
		return 0
	language.call("analyzer_open_buffers", JSON.stringify(sources))
	var id := int(language.call("analyzer_request", kind, data.path, data.code, argument, JSON.stringify(sources)))
	if id == 0:
		host()._set_status("Rust analysis request could not be queued; retry.")
		return 0
	_pending = {"id":id,"kind":kind,"context":data,"argument":argument}
	host()._set_status("Rust: %s queued…" % kind.replace("_", " "))
	return id

func cancel() -> void:
	if not _pending.is_empty() and host() != null and host()._analyzer_language != null:
		host()._analyzer_language.call("analyzer_cancel", _pending.id)
	_pending.clear()

func tick() -> void:
	track()
	if _format_thread != null and not _format_thread.is_alive():
		var result: Dictionary = _format_thread.wait_to_finish()
		_format_thread = null
		if current(_format_context):
			if result.has("error"):
				host()._set_status(result.error)
			else:
				var text := String(_format_context.source)
				var last := text.split("\n").size()-1
				var edit := {"path":_format_context.path,"line":0,"column":0,"end_line":last,"end_column":_utf16_column(text.split("\n")[last],text.split("\n")[last].trim_suffix("\r").length()),"new_text":result.text}
				host()._pending_rename = [edit]
				host()._pending_edit_sources = {_format_context.path:text}
				host()._pending_action_label = "Format Rust"
				host()._apply_rename()
		else:
			host()._set_status("Rust formatting discarded because the document/caret changed.")
		_format_context.clear()
	if _pending.is_empty():
		return
	if not current(_pending.context):
		cancel()
		host()._set_status("Rust analysis cancelled because the document/caret changed.")
		return
	var response = JSON.parse_string(host()._analyzer_language.call("analyzer_poll", _pending.id))
	if not response is Dictionary or response.get("status") == "pending":
		return
	var request := _pending.duplicate()
	_pending.clear()
	last_response = response
	if response.get("status") != "ready":
		host()._set_status("Rust: " + String(response.get("message", "analysis failed")))
		return
	last_response = response
	_deliver(request, response.data)

func _deliver(request: Dictionary, data: Dictionary) -> void:
	var owner := host()
	owner._set_status("Rust %s ready." % String(request.kind).replace("_", " "))
	match String(request.kind):
		"hover":
			var text := String(data.get("text", ""))
			if request.context.get("mouse_hover", false):
				if not text.is_empty():
					_hover_text.text = text
					_hover.popup(Rect2i(Vector2i(request.context.edit.get_global_mouse_position()), Vector2i(640,260)))
			else:
				owner._insight_dialog.title = "Rust documentation"
				owner._insight_dialog.dialog_text = text if not text.is_empty() else "No Rust documentation at this location."
				owner._insight_dialog.popup_centered()
		"definition":
			var locations: Array = data.get("locations", [])
			if locations.is_empty():
				owner._set_status("No Rust definition found in the project.")
			else:
				open_location(locations[0])
		"references":
			owner._references.clear()
			for location in data.get("locations", []):
				var item: int = owner._references.add_item("%s:%d:%d" % [location.path,int(location.line)+1,int(location.column)+1])
				owner._references.set_item_metadata(item,{"path":location.path,"line":int(location.line)+1,"column":int(location.column)+1,"utf16":true})
			owner._dock.open()
			owner._set_status("Rust references ready: %d result(s)." % owner._references.item_count)
		"rename":
			owner._pending_edit_disk = data.get("expected_disk",{})
			owner._pending_action_label = "Rename to " + request.argument
			owner._pending_rename = data.get("edits", [])
			owner._pending_edit_sources = data.get("expected_sources", {})
			owner._show_edit_preview()
		"code_actions":
			owner._pending_edit_disk = data.get("expected_disk",{})
			owner._actions = data.get("actions", [])
			owner._pending_edit_sources = data.get("expected_sources", {})
			owner._action_items.clear()
			for action in owner._actions:
				var index: int = owner._action_items.add_item(String(action.title))
				owner._action_items.set_item_disabled(index,action.has("disabled_reason"))
				if action.has("disabled_reason"):
					owner._action_items.set_item_tooltip(index,String(action.disabled_reason))
			if owner._actions.is_empty():
				owner._set_status("No Rust quick fix at this location.")
			else:
				owner._actions_dialog.popup_centered()

func open_location(location: Dictionary) -> void:
	var path := String(location.path)
	if not FileAccess.file_exists(path.get_slice("::",0)):
		host()._set_status("Rust navigation target was removed; request again.")
		return
	var script = host()._load_rust_script(path)
	if not script is Script:
		return
	var source := String(script.get_source_code())
	var docs := documents()
	if docs.has(path):
		source = docs[path].source
	var lines := source.split("\n")
	var line := clampi(int(location.line), 0, lines.size()-1)
	var column := WorkspaceEdit.utf16_index(lines[line], int(location.column))
	if column < 0:
		host()._set_status("Definition location is stale; request navigation again.")
		return
	host().get_editor_interface().edit_script(script, line, column)

func apply_edits(edits: Array, expected: Dictionary, title: String, expected_disk: Dictionary = {}) -> void:
	if _applying or edits.is_empty():
		host()._set_status("No Rust text edits to apply.")
		return
	_applying = true
	if edits.any(func(edit): return edit.get("kind","text") != "text"):
		var transaction = preload("res://addons/rust_scripting/rust_resource_edit.gd").new()
		_resource_transaction=transaction
		if not await transaction.setup(host(),edits,expected,expected_disk) or not await transaction.initial_apply():
			if host()!=null:host()._set_status("Rust file edit rejected: "+transaction.last_error)
			_resource_transaction=null
			_applying = false
			return
		_resource_transaction=null
		transaction.label = "Rust files: %s #%d" % [title,Time.get_ticks_usec()]
		var manager := host().get_undo_redo()
		manager.create_action(transaction.label,UndoRedo.MERGE_DISABLE,null,false,false)
		manager.add_do_method(transaction,"redo");manager.add_undo_method(transaction,"undo")
		manager.add_do_reference(transaction);manager.add_undo_reference(transaction)
		manager.commit_action(false)
		_last_transaction = transaction
		host()._pending_rename.clear();host()._pending_edit_sources.clear();host()._pending_edit_disk.clear()
		host()._set_status("Rust file transaction applied; files saved. Undo is available.")
		_applying = false
		return
	var groups := {}
	for edit in edits:
		var path := String(edit.path)
		if not WorkspaceEdit.safe_target(path) or not expected.has(path):
			host()._set_status("Rust edit rejected: unsafe target or missing source snapshot.")
			_applying = false
			return
		if not groups.has(path):
			groups[path] = []
		groups[path].append(edit)
	var docs := documents()
	if not documents_available:
		host()._set_status("Rust edit rejected: editor buffer identities are ambiguous.")
		_applying = false
		return
	var opened_now := {}
	# Validate all known buffers and disk sources before opening any new editor.
	for path in groups:
		var source: Variant
		if docs.has(path):
			source = docs[path].source
		elif WorkspaceEdit.embedded_target(path):
			var script: Script = host()._load_rust_script(path)
			source = script.get_source_code() if script != null else null
		else:
			source = FileAccess.get_file_as_string(path)
		if source == null or String(source) != String(expected[path]):
			host()._set_status("Rust edit rejected: source changed after analysis/preview: " + path)
			_applying = false
			return
	for path in groups:
		if not docs.has(path):
			opened_now[path] = true
			var script: Script = host()._load_rust_script(path)
			if script == null:
				host()._set_status("Rust edit could not resolve saved script: " + path)
				_applying = false
				return
			host().get_editor_interface().edit_script(script)
			await host().get_tree().process_frame
			docs = documents()
		if not docs.has(path):
			host()._set_status("Rust edit could not open target buffer: " + path)
			_applying = false
			return
	var transaction := WorkspaceEdit.new()
	for path in groups:
		var before := String(expected[path])
		if opened_now.has(path) and docs[path].editor.text == before.replace("\r\n", "\n"):
			before = before.replace("\r\n", "\n")
		var result := WorkspaceEdit.transform(before, groups[path])
		if result.has("error"):
			host()._set_status(String(result.error))
			_applying = false
			return
		transaction.entries.append({"path":path,"editor":docs[path].editor,"before":before,"after":String(result.text)})
	if not transaction.initial_apply():
		host()._set_status(transaction.last_error)
		_applying = false
		return
	transaction.label = "Rust: %s #%d" % [title,Time.get_ticks_usec()]
	var manager := host().get_undo_redo()
	manager.create_action(transaction.label, UndoRedo.MERGE_DISABLE, null, false, false)
	manager.add_do_method(transaction,"redo")
	manager.add_undo_method(transaction,"undo")
	manager.add_do_reference(transaction)
	manager.add_undo_reference(transaction)
	manager.commit_action(false)
	_last_transaction = transaction
	host()._pending_rename.clear()
	host()._pending_edit_sources.clear()
	host()._set_status("Rust edit applied in %d buffer(s). Save All to write files and build." % groups.size())
	_applying = false

func track() -> void:
	var owner := host()
	if owner == null:
		return
	var script_editor := owner.get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	var current_editor := script_editor.get_current_editor()
	var edit: CodeEdit = current_editor.get_base_editor() as CodeEdit if current_editor != null else null
	if not host()._is_rust_source(script):
		edit = null
	if edit == _tracked:
		return
	_untrack()
	_tracked = edit
	_tracked_path = String(script.resource_path) if script != null else ""
	if edit != null:
		edit.symbol_lookup.connect(_lookup)
		edit.symbol_validate.connect(_validate_symbol)
		edit.symbol_hovered.connect(_hover_symbol)
		edit.gui_input.connect(_shortcut)
		edit.mouse_exited.connect(_hide_hover)

func _untrack() -> void:
	if is_instance_valid(_tracked):
		for connection in [["symbol_lookup",_lookup],["symbol_validate",_validate_symbol],["symbol_hovered",_hover_symbol],["gui_input",_shortcut],["mouse_exited",_hide_hover]]:
			if _tracked.is_connected(connection[0], connection[1]):
				_tracked.disconnect(connection[0], connection[1])
	_tracked = null

func _validate_symbol(_symbol: String) -> void:
	if is_instance_valid(_tracked):
		_tracked.set_symbol_lookup_word_as_valid(true)

func _lookup(_symbol: String, line: int, column: int) -> void:
	var data := context()
	if data.get("path", "") != _tracked_path:
		return
	if not data.is_empty():
		start("definition", "", _context_at(data.edit,data.path,line,column))

func _hover_symbol(_symbol: String, line: int, column: int) -> void:
	if not _pending.is_empty() or _applying:
		return
	var data := context()
	if not data.is_empty():
		data = _context_at(data.edit,data.path,line,column)
		data["mouse_hover"] = true
		start("hover", "", data)

func _hide_hover() -> void:
	_hover.hide()
	if not _pending.is_empty() and _pending.context.get("mouse_hover", false):
		cancel()

func _shortcut(event: InputEvent) -> void:
	if not event is InputEventKey or not event.pressed or event.echo or not event.is_command_or_control_pressed() or event.keycode != KEY_Z:
		return
	if _last_transaction == null:
		return
	var history := host().get_undo_redo().get_history_undo_redo(0)
	if history == null:
		return
	if not event.shift_pressed and history.get_current_action_name() == _last_transaction.label and _last_transaction.matches(false):
		history.undo()
		_tracked.accept_event()
	elif event.shift_pressed and not _last_transaction.applied and _last_transaction.matches(true) and history.has_redo():
		history.redo()
		_tracked.accept_event()

static func _utf16_column(line: String, column: int) -> int:
	var units := 0
	for index in range(mini(column,line.length())):
		units += 2 if line.unicode_at(index) > 0xffff else 1
	return units

func format_current() -> void:
	if _applying:
		host()._set_status("A Rust edit transaction is already in progress.")
		return
	if _format_thread != null:
		host()._set_status("Rust formatter is already running.")
		return
	var data := context()
	if data.is_empty():
		return
	cancel()
	_format_context = data
	# Prefer the rustup toolchain: CARGO_HOME, else ~/.cargo (USERPROFILE on Windows).
	var cargo_home := OS.get_environment("CARGO_HOME")
	if cargo_home.is_empty():
		var home := OS.get_environment("USERPROFILE" if OS.get_name() == "Windows" else "HOME")
		cargo_home = home.path_join(".cargo") if not home.is_empty() else ""
	var rustfmt := cargo_home.path_join("bin/rustfmt" + (".exe" if OS.get_name() == "Windows" else "")) if not cargo_home.is_empty() else ""
	if rustfmt.is_empty() or not FileAccess.file_exists(rustfmt):
		rustfmt = "rustfmt"
	var path := ProjectSettings.globalize_path("user://rust-format-%d.rs" % Time.get_ticks_usec())
	var executable := "py" if OS.get_name() == "Windows" else "python3"
	var arguments := PackedStringArray([ProjectSettings.globalize_path("res://addons/rust_scripting/tools/format_buffer.py"),"--input",path,"--rustfmt",rustfmt,"--source-path",ProjectSettings.globalize_path(data.path),"--project-root",ProjectSettings.globalize_path("res://")])
	if host()._needs_steam_host_toolchain():
		arguments = PackedStringArray(["PATH="+OS.get_environment("HOME").path_join(".cargo/bin")+":/run/host/usr/bin:"+OS.get_environment("PATH"),"LD_LIBRARY_PATH=/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu:"+OS.get_environment("LD_LIBRARY_PATH"),"/run/host/usr/bin/python3"])+arguments
		executable = "/usr/bin/env"
	_format_thread = Thread.new()
	_format_thread.start(_format_source.bind(String(data.source),path,executable,arguments))
	host()._set_status("Rust formatter running…")

static func _format_source(source: String, path: String, executable: String, arguments: PackedStringArray) -> Dictionary:
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		return {"error":"Could not create Rust formatting input."}
	file.store_string(source)
	file.close()
	var output: Array = []
	var status := OS.execute(executable,arguments,output,true)
	var decoded = JSON.parse_string("\n".join(output))
	var result: Dictionary = decoded if decoded is Dictionary else {"error":"Rust format helper failed (exit %d)." % status}
	DirAccess.remove_absolute(path)
	return result

func cancel_file_operation() -> void:
	if _resource_transaction!=null:_resource_transaction.cancel()

func shutdown() -> void:
	if _resource_transaction!=null:_resource_transaction.shutdown()
	cancel()
	_untrack()
	if _format_thread != null:
		_format_thread.wait_to_finish()
		_format_thread = null
	if is_instance_valid(_hover):
		_hover.queue_free()
