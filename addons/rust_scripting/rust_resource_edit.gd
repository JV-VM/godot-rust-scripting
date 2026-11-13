@tool
extends RefCounted
## Previewed resource operations write disk and buffers as one guarded action.
const TextEditTransaction = preload("res://addons/rust_scripting/rust_workspace_edit.gd")
var plugin: EditorPlugin
var plan := {}
var identity := ""
var label := ""
var last_error := ""
var applied := false
var renamed: Array[Dictionary] = []
var editor_before := {}
var editor_after := {}
var native_backend := false
var moves := {}

func setup(host: EditorPlugin, edits: Array, expected: Dictionary, disk: Dictionary) -> bool:
	plugin = host
	if expected.is_empty() or expected.keys().size() != disk.keys().size():
		last_error = "Resource operations require pre-request disk and buffer snapshots."
		return false
	var documents: Dictionary = plugin.get("_editor_actions").documents()
	for path in expected:
		if not disk.has(path) or (documents.has(path) and documents[path].source != expected[path]):
			last_error = "Rust buffer changed after analysis: "+path
			return false
		if documents.has(path):
			editor_before[path] = String(documents[path].source)
	plan = {"before":disk.duplicate(true),"after":expected.duplicate(true)}
	var index := 0
	while index < edits.size():
		var edit: Dictionary = edits[index]
		var kind := String(edit.get("kind","text"))
		var path := String(edit.path)
		if not plan.after.has(path):
			last_error = "Missing resource snapshot: "+path
			return false
		if kind == "text":
			if plan.after[path] == null:
				last_error = "Text edit follows an absent/deleted resource."
				return false
			var group: Array = []
			var document := int(edit.get("document",-1))
			while index < edits.size() and edits[index].get("kind","text") == "text" and edits[index].path == path and int(edits[index].get("document",-1)) == document:
				group.append(edits[index]);index += 1
			var transformed := TextEditTransaction.transform(String(plan.after[path]),group)
			if transformed.has("error"):
				last_error = String(transformed.error)
				return false
			plan.after[path] = transformed.text
			continue
		var options: Dictionary = edit.get("options",{})
		if kind == "create":
			if plan.after[path] == null:
				plan.after[path] = ""
			elif not options.get("ignoreIfExists",false):
				last_error = "Create destination already exists: "+path
				return false
		elif kind == "rename":
			var old := String(edit.old_path)
			if not plan.after.has(old) or plan.after[old] == null:
				last_error = "Rename source is absent: "+old
				return false
			if plan.after[path] != null:
				if not options.get("ignoreIfExists",false):
					last_error = "Rename destination already exists: "+path
					return false
			else:
				plan.after[path] = plan.after[old]
				plan.after[old] = null
				moves[old] = path
				for tracked in renamed:
					if tracked.after == old:
						tracked.after = path
				var cached := ResourceLoader.get_cached_ref(old)
				if cached is Script:
					renamed.append({"script":cached,"before":old,"after":path})
				for script in plugin.get_editor_interface().get_script_editor().get_open_scripts():
					if script.resource_path == old and not renamed.any(func(entry): return entry.script == script):
						renamed.append({"script":script,"before":old,"after":path})
		elif kind == "delete":
			if documents.has(path) or renamed.any(func(entry): return entry.after == path):
				last_error = "Close the tab before deleting its Rust file: "+path
				return false
			if plan.after[path] == null and not options.get("ignoreIfNotExists",false):
				last_error = "Delete source is absent: "+path
				return false
			plan.after[path] = null
		else:
			last_error = "Unknown resource operation."
			return false
		index += 1
	# File operations have an explicit disk-writing preview. Unsaved text is
	# rejected rather than implicitly saved as part of a structural refactor.
	for path in expected:
		if expected[path] != disk[path]:
			last_error = "Save All before applying Rust file operations: "+path
			return false
	if not moves.is_empty() and ClassDB.class_has_method("ScriptExtension","get_native_resource_operations") and ClassDB.class_call_static("ScriptExtension","get_native_resource_operations")==1:
		if not _prepare_native():return false
	return true

func _helper(action: String) -> bool:
	if not is_instance_valid(plugin):
		last_error = "Rust editor plugin is no longer active."
		return false
	var arguments := PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action",action])
	if native_backend:arguments.append_array(["--native","--godot",OS.get_executable_path()])
	var request := ""
	if action == "apply":
		var folder := "res://.godot/rust_scripting/workspace-requests"
		DirAccess.make_dir_recursive_absolute(folder)
		request = folder.path_join("%d-%d.json" % [OS.get_process_id(),Time.get_ticks_usec()])
		var file := FileAccess.open(request,FileAccess.WRITE)
		if file == null:
			last_error = "Cannot write workspace request."
			return false
		file.store_string(JSON.stringify(plan));file.close()
		arguments.append_array(["--request",ProjectSettings.globalize_path(request)])
	else:
		arguments.append_array(["--transaction",identity])
	var response: Dictionary = plugin._run_editor_builder(ProjectSettings.globalize_path("res://addons/rust_scripting/rust/workspace_transaction.py"),arguments)
	if not request.is_empty():
		DirAccess.remove_absolute(request)
	var data = JSON.parse_string(String(response.output).strip_edges())
	if int(response.status) != 0 or not data is Dictionary or data.get("status") != "ok":
		last_error = String(data.get("error",response.output)) if data is Dictionary else String(response.output)
		return false
	if action == "apply":
		identity = String(data.transaction)
	return true

func _buffers_match(forward: bool) -> bool:
	var expected: Dictionary = editor_before if forward else editor_after
	var documents: Dictionary = plugin.get("_editor_actions").documents()
	for path in expected:
		if not documents.has(path) or documents[path].source != expected[path]:
			last_error = "Rust editor buffer changed or closed since file operation: "+path
			return false
	return true

func _sync(forward: bool) -> void:
	for entry in renamed:
		if is_instance_valid(entry.script):
			entry.script.take_over_path(entry.after if forward else entry.before)
			entry.script.set_path_cache(entry.script.resource_path)
	var state: Dictionary = plan.after if forward else plan.before
	var documents: Dictionary = plugin.get("_editor_actions").documents()
	for script in plugin.get_editor_interface().get_script_editor().get_open_scripts():
		if state.has(script.resource_path) and state[script.resource_path] != null:
			script.source_code = String(state[script.resource_path])
	var replace := TextEditTransaction.new()
	for path in state:
		if state[path] != null and documents.has(path):
			replace._replace(documents[path].editor,String(state[path]))
			documents[path].editor.tag_saved_version()
			if forward:
				editor_after[path] = String(documents[path].editor.text)
	if native_backend:
		for old in moves:
			var text = plan.uid_snapshots[old+".uid"]
			if text != null:
				var uid := ResourceUID.text_to_id(String(text).strip_edges())
				var destination := String(moves[old]) if forward else String(old)
				if ResourceUID.has_id(uid):ResourceUID.set_id(uid,destination)
				else:ResourceUID.add_id(uid,destination)
	var paths := PackedStringArray(plan.before.keys())
	if native_backend:paths.append_array(PackedStringArray(plan.dependencies.keys()))
	plugin._request_filesystem_scan(paths)

func initial_apply() -> bool:
	if not _buffers_match(true) or not _helper("apply"):
		return false
	_sync(true);applied = true
	return true

func undo() -> void:
	if not _buffers_match(false) or not _helper("undo"):
		plugin._set_status("Rust file undo blocked: "+last_error)
		return
	_sync(false);applied = false

func redo() -> void:
	if not _buffers_match(true) or not _helper("redo"):
		plugin._set_status("Rust file redo blocked: "+last_error)
		return
	_sync(true);applied = true

func _dependency_paths(directory: EditorFileSystemDirectory, paths: Array) -> bool:
	if directory.get_path().begins_with("res://addons/rust_scripting"):
		return true
	for index in range(directory.get_file_count()):
		var path := directory.get_file_path(index)
		if path.begins_with("res://.godot/"):continue
		paths.append(path)
		if paths.size()>8192:
			last_error="Native dependency catalog exceeds 8192 files; use Godot FileSystem."
			return false
	for index in range(directory.get_subdir_count()):
		if not _dependency_paths(directory.get_subdir(index),paths):return false
	return true

func _prepare_native() -> bool:
	var filesystem := plugin.get_editor_interface().get_resource_filesystem()
	if filesystem.is_scanning():
		last_error="Wait for the native filesystem scan before moving Rust resources."
		return false
	if moves.keys().any(func(path):return moves.values().has(path)):
		last_error="Request one final rename per file; chained/cyclic native moves are guarded."
		return false
	for property in ProjectSettings.get_property_list():
		if String(property.name).begins_with("autoload/") and moves.has(String(ProjectSettings.get_setting(property.name)).trim_prefix("*")):
			last_error="Autoload source moves require native Project Settings updates; use Godot FileSystem."
			return false
	var paths: Array = []
	if not _dependency_paths(filesystem.get_filesystem(),paths):return false
	var dependencies := {}
	var uids := {}
	for path in paths:
		var uid := ResourceLoader.get_resource_uid(path)
		if uid != ResourceUID.INVALID_ID:uids[path]=ResourceUID.id_to_text(uid)
		for dependency in ResourceLoader.get_dependencies(path):
			var parts := String(dependency).split("::")
			var target := parts[0]
			if target.begins_with("uid://"):
				var identifier := ResourceUID.text_to_id(target)
				target=ResourceUID.get_id_path(identifier) if ResourceUID.has_id(identifier) else (parts[2] if parts.size()>2 else "")
			if not target.begins_with("res://"):target=String(path).get_base_dir().path_join(target).simplify_path()
			if moves.has(target):
				if not String(path).get_extension() in ["tscn","tres","scn","res"]:
					last_error="Dependency requires another native loader or a Rust text edit: "+path
					return false
				dependencies[path]=FileAccess.get_sha256(path)
	var uid_snapshots := {}
	for old in moves:
		for path in [old,moves[old]]:
			var sidecar := String(path)+".uid"
			uid_snapshots[sidecar]=FileAccess.get_file_as_string(sidecar) if FileAccess.file_exists(sidecar) else null
		var text = uid_snapshots[old+".uid"]
		if text != null:
			var uid := ResourceUID.text_to_id(String(text).strip_edges())
			if ResourceUID.has_id(uid) and ResourceUID.get_id_path(uid)!=old:
				last_error="Rust UID identity is already assigned to another path."
				return false
	plan.merge({"moves":moves.duplicate(true),"dependencies":dependencies,"uids":uids,"uid_snapshots":uid_snapshots})
	native_backend=true
	return true
