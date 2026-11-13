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
				for tracked in renamed:
					if tracked.after == old:
						tracked.after = path
				for script in plugin.get_editor_interface().get_script_editor().get_open_scripts():
					if script.resource_path == old:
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
	return true

func _helper(action: String) -> bool:
	if not is_instance_valid(plugin):
		last_error = "Rust editor plugin is no longer active."
		return false
	var arguments := PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action",action])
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
	plugin.get_editor_interface().get_resource_filesystem().scan()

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
