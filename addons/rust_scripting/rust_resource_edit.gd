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
var origins := {}
var deletes: Array = []
var dependent_buffers := {}
var dependent_after := {}
var text_updates := {}
var catalog_buffers := {}
var autoload_before := {}

func _autoloads() -> Dictionary:
	var result := {}
	for property in ProjectSettings.get_property_list():
		if String(property.name).begins_with("autoload/"):result[property.name]=ProjectSettings.get_setting(property.name)
	return result
var deleted_resources := {}
var job: RefCounted
var cancelled := false
var journal_native := false
var preparation_usec := 0
var commit_usec := 0

func setup(host: EditorPlugin, edits: Array, expected: Dictionary, disk: Dictionary) -> bool:
	plugin = host
	if expected.is_empty() or expected.keys().size() != disk.keys().size():
		last_error = "Resource operations require pre-request disk and buffer snapshots."
		return false
	var documents: Dictionary = plugin.get("_editor_actions").documents()
	if not plugin.get("_editor_actions").documents_available:
		last_error="Editor buffer identities are ambiguous.";return false
	for path in expected:
		if not disk.has(path) or (documents.has(path) and documents[path].source != expected[path]):
			last_error = "Rust buffer changed after analysis: "+path
			return false
		if documents.has(path):
			editor_before[path] = String(documents[path].source)
	plan = {"before":disk.duplicate(true),"after":expected.duplicate(true)}
	for path in expected:
		if expected[path]!=null:origins[path]=path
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
				if origins.has(old):
					var original=origins[old];origins.erase(old);origins[path]=original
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
			origins.erase(path)
		else:
			last_error = "Unknown resource operation."
			return false
		index += 1
	for current in origins:
		if origins[current]!=current:moves[origins[current]]=current
	for path in expected:
		if expected[path]!=null and not path in origins.values():deletes.append(path)
	# File operations have an explicit disk-writing preview. Unsaved text is
	# rejected rather than implicitly saved as part of a structural refactor.
	for path in expected:
		if expected[path] != disk[path]:
			last_error = "Save All before applying Rust file operations: "+path
			return false
	if (not moves.is_empty() or not deletes.is_empty()) and ClassDB.class_has_method("ScriptExtension","get_native_resource_operations") and ClassDB.class_call_static("ScriptExtension","get_native_resource_operations")==1:
		if not await _prepare_native():return false
	return true

func _helper(action: String) -> bool:
	if not is_instance_valid(plugin):
		last_error = "Rust editor plugin is no longer active."
		return false
	var arguments := PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action",action])
	if native_backend or journal_native:arguments.append_array(["--native","--godot",OS.get_executable_path()])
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
	if not plugin.get("_editor_actions").documents_available:
		last_error="Editor buffer identities are ambiguous.";return false
	for path in expected:
		if not documents.has(path) or documents[path].source != expected[path]:
			last_error = "Rust editor buffer changed or closed since file operation: "+path
			return false
	if native_backend:
		if forward and identity.is_empty():
			if _autoloads()!=autoload_before:
				last_error="Autoloads changed during preparation.";return false
			var current: Dictionary=plugin.get("_editor_actions").all_documents()
			if not plugin.get("_editor_actions").documents_available:
				last_error="Editor buffer identities are ambiguous.";return false
			for path in current:
				if String(path).begins_with("res://addons/rust_scripting/"):continue
				if not path in catalog_buffers or current[path].source!=catalog_buffers[path]:
					last_error="Script buffer changed during preparation: "+path
					return false
		if forward and not _live_deletion_guard():return false
		var all_docs: Dictionary=plugin.get("_editor_actions").all_documents()
		if not plugin.get("_editor_actions").documents_available:
			last_error="Editor buffer identities are ambiguous.";return false
		for path in dependent_buffers:
			if all_docs.has(path) and all_docs[path].source!=(dependent_buffers[path] if forward else dependent_after.get(path,dependent_buffers[path])):
				last_error="Dependent editor buffer changed during preparation: "+path
				return false
		for name in plan.settings:
			var wanted=plan.settings[name].before if forward else plan.settings[name].after
			if ProjectSettings.get_setting("autoload/"+name,null)!=wanted:
				last_error="Autoload settings changed during preparation: "+name
				return false
	return true

func _sync(forward: bool) -> void:
	for path in deleted_resources:
		var resource=deleted_resources[path]
		if forward:resource.set_path("")
		else:resource.take_over_path(path)
		resource.set_path_cache(resource.resource_path)
	for entry in renamed:
		if is_instance_valid(entry.script):
			entry.script.take_over_path(entry.after if forward else entry.before)
			entry.script.set_path_cache(entry.script.resource_path)
	var state: Dictionary = (plan.after if forward else plan.before).duplicate(true)
	if forward:
		state.merge(text_updates,true)
		for path in dependent_buffers:dependent_after[path]=state.get(path,dependent_buffers[path])
	elif native_backend:
		for path in text_updates:
			if FileAccess.file_exists(path):state[path]=FileAccess.get_file_as_string(path)
	var documents: Dictionary = plugin.get("_editor_actions").all_documents()
	for path in state:
		var cached=ResourceLoader.get_cached_ref(path)
		if cached is Script and state[path]!=null:cached.source_code=String(state[path])
	for script in plugin.get_editor_interface().get_script_editor().get_open_scripts():
		if state.has(script.resource_path) and state[script.resource_path] != null:
			script.source_code = String(state[script.resource_path])
	var replace := TextEditTransaction.new()
	for path in state:
		if state[path] != null and documents.has(path):
			replace._replace(documents[path].editor,String(state[path]))
			documents[path].editor.tag_saved_version()
			if forward:
				if path.ends_with(".rs"):editor_after[path] = String(documents[path].editor.text)
				if dependent_buffers.has(path):dependent_after[path]=String(documents[path].editor.text)
	if native_backend:
		for name in plan.settings:
			ProjectSettings.set_setting("autoload/"+name,plan.settings[name].after if forward else plan.settings[name].before)
		for old in moves:
			var text = plan.uid_snapshots[old+".uid"]
			if text != null:
				var uid := ResourceUID.text_to_id(String(text).strip_edges())
				var destination := String(moves[old]) if forward else String(old)
				if ResourceUID.has_id(uid):ResourceUID.set_id(uid,destination)
				else:ResourceUID.add_id(uid,destination)
	var paths := PackedStringArray(plan.before.keys())
	if native_backend:paths.append_array(PackedStringArray(plan.dependencies.keys()))
	var bindings := {}
	if native_backend:
		for sidecar in plan.uid_snapshots:
			var old = plan.uid_snapshots[sidecar]
			if old!=null:bindings[ResourceUID.text_to_id(String(old).strip_edges())]=null
		for sidecar in plan.uid_snapshots:
			if FileAccess.file_exists(sidecar):
				var uid := ResourceUID.text_to_id(FileAccess.get_file_as_string(sidecar).strip_edges())
				bindings[uid]=String(sidecar).trim_suffix(".uid")
	plugin._request_filesystem_scan(paths,bindings)

func cancel() -> void:
	cancelled=true
	if job!=null:job.cancel()

func shutdown() -> void:
	cancel()
	if job!=null:
		job.shutdown()
		_prepared_action("discard")

func _prepared_action(action: String) -> bool:
	if not is_instance_valid(plugin):return false
	var args := PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action",action,"--identity",job.identity,"--request-sha256",job.request_hash])
	var response: Dictionary=plugin._run_editor_builder(ProjectSettings.globalize_path("res://addons/rust_scripting/rust/workspace_async.py"),args)
	var data=JSON.parse_string(String(response.output).strip_edges())
	if int(response.status)!=0 or not data is Dictionary or data.get("status")!="ok":
		last_error=String(data.get("error",response.output)) if data is Dictionary else String(response.output)
		return false
	if action=="commit":
		text_updates=data.get("text_updates",{})
		for path in data.get("text_before",{}):
			if not plan.before.has(path) and data.text_before[path]!=null:dependent_buffers[path]=data.text_before[path]
	return true

func initial_apply() -> bool:
	var started := Time.get_ticks_usec()
	if cancelled or not is_instance_valid(plugin) or plugin.get("_exiting"):
		last_error="Rust file operation cancelled; sources unchanged.";return false
	if not _buffers_match(true):return false
	job=preload("res://addons/rust_scripting/rust_workspace_job.gd").new()
	if not job.start(plugin,{"native":native_backend,"plan":plan,"moves":moves}):
		last_error="Cannot start workspace preparation worker."
		return false
	plugin._set_status("Preparing Rust file operation… Tools → Cancel File Operation to cancel.")
	var tree := plugin.get_tree()
	while not job.poll():
		if cancelled or not is_instance_valid(plugin) or plugin.get("_exiting"):job.cancel()
		await tree.process_frame
	var response=JSON.parse_string(String(job.response.get("output","")).strip_edges())
	job.cleanup()
	if cancelled or job.cancelled or not is_instance_valid(plugin) or plugin.get("_exiting"):
		_prepared_action("discard");last_error="Rust file operation cancelled; sources unchanged."
		return false
	if int(job.response.get("status",1))!=0 or not response is Dictionary or response.get("status")!="ok":
		_prepared_action("discard")
		last_error=String(response.get("error",job.response.get("output","Preparation failed"))) if response is Dictionary else String(job.response.get("output","Preparation failed"))
		return false
	# This check and the short commit run in one main-thread event. The worker
	# never writes authored files, so edited buffers can safely reject its plan.
	if not _buffers_match(true):
		_prepared_action("discard");return false
	preparation_usec=Time.get_ticks_usec()-started
	var commit_started := Time.get_ticks_usec()
	if not _prepared_action("commit"):
		_prepared_action("discard");return false
	commit_usec=Time.get_ticks_usec()-commit_started
	identity=job.identity;journal_native=true
	_sync(true);applied=true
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
	if not _live_deletion_guard():return false
	for path in deletes:
		var cached := ResourceLoader.get_cached_ref(path)
		if cached!=null:deleted_resources[path]=cached
	autoload_before=_autoloads()
	var project_sha256 := FileAccess.get_sha256("res://project.godot")
	var settings := {}
	for property in ProjectSettings.get_property_list():
		if not String(property.name).begins_with("autoload/"):continue
		var value=ProjectSettings.get_setting(property.name)
		var path=String(value).trim_prefix("*")
		if moves.has(path) or path in deletes:
			settings[String(property.name).trim_prefix("autoload/")]={"before":value,"after":("*" if String(value).begins_with("*") else "")+String(moves[path]) if moves.has(path) else null}
	var paths: Array = []
	if not _dependency_paths(filesystem.get_filesystem(),paths):return false
	var dependencies := {}
	var uids := {}
	var referrers := {}
	var catalog := {}
	var processed := 0
	for path in paths:
		if cancelled or not is_instance_valid(plugin) or plugin.get("_exiting"):
			last_error="Rust file operation cancelled; sources unchanged.";return false
		processed+=1
		if processed%4==0:await plugin.get_tree().process_frame
		if String(path).get_extension() in ["rs","gd","tscn","tres","scn","res","gdshader","gdshaderinc","rustgraph"]:
			var measured=FileAccess.open(path,FileAccess.READ)
			if measured==null or measured.get_length()>4*1024*1024:
				last_error="Reference file exceeds the 4 MiB refactor budget: "+path;return false
			measured.close()
		if String(path).get_extension() in ["rs","gd","tscn","tres","scn","res","gdshader","gdshaderinc","rustgraph"]:catalog[path]=FileAccess.get_sha256(path)
		var uid := ResourceLoader.get_resource_uid(path)
		if uid != ResourceUID.INVALID_ID:uids[path]=ResourceUID.id_to_text(uid)
		var references := ResourceLoader.get_dependencies(path)
		if String(path).ends_with(".rs"):
			for line in FileAccess.get_file_as_string(path).split("\n"):
				if line.strip_edges().begins_with("// godot-rust-extends:"):references.append(line.strip_edges().trim_prefix("// godot-rust-extends:").strip_edges())
		for dependency in references:
			var parts := String(dependency).split("::")
			var target := parts[0]
			if target.begins_with("uid://"):
				var identifier := ResourceUID.text_to_id(target)
				target=ResourceUID.get_id_path(identifier) if ResourceUID.has_id(identifier) else (parts[2] if parts.size()>2 else "")
			if not target.begins_with("res://"):target=String(path).get_base_dir().path_join(target).simplify_path()
			if moves.has(target) or target in deletes:
				if not referrers.has(path):referrers[path]=[]
				referrers[path].append(target)
				if path in deletes:continue
				if target in deletes:
					last_error="Cannot delete a referenced Rust source: "+path
					return false
				if not String(path).get_extension() in ["tscn","tres","scn","res","gd","rs","gdshader","gdshaderinc","rustgraph"]:
					last_error="Dependency requires another native loader or a Rust text edit: "+path
					return false
				dependencies[path]=FileAccess.get_sha256(path)
	var uid_snapshots := {}
	var uid_paths: Array=moves.keys()+moves.values()+deletes
	for path in uid_paths:
		var sidecar := String(path)+".uid"
		uid_snapshots[sidecar]=FileAccess.get_file_as_string(sidecar) if FileAccess.file_exists(sidecar) else null
	for old in moves:
		var text = uid_snapshots[old+".uid"]
		if text != null:
			var uid := ResourceUID.text_to_id(String(text).strip_edges())
			if ResourceUID.has_id(uid) and ResourceUID.get_id_path(uid)!=old:
				last_error="Rust UID identity is already assigned to another path."
				return false
	var all_docs: Dictionary=plugin.get("_editor_actions").all_documents()
	if not plugin.get("_editor_actions").documents_available:
		last_error="Editor buffer identities are ambiguous.";return false
	for path in all_docs:
		if String(path).begins_with("res://addons/rust_scripting/"):continue
		catalog_buffers[path]=String(all_docs[path].source)
		if String(path).get_extension() in ["gd","rs"] and FileAccess.file_exists(path) and all_docs[path].source!=FileAccess.get_file_as_string(path):
			last_error="Save All before a structural Rust refactor: "+path
			return false
	for path in dependencies:
		if all_docs.has(path):
			var text=String(all_docs[path].source)
			if text!=FileAccess.get_file_as_string(path):
				last_error="Save the dependent script before refactoring: "+path
				return false
			dependent_buffers[path]=text
	plan.merge({"moves":moves.duplicate(true),"dependencies":dependencies,"uids":uids,"uid_snapshots":uid_snapshots,"deletes":deletes,"settings":settings,"catalog":catalog,"referrers":referrers,"project_sha256":project_sha256})
	native_backend=true
	return true

func _live_deletion_guard() -> bool:
	for path in deletes:
		var resource := ResourceLoader.get_cached_ref(path)
		if resource!=null and resource.has_method("_rust_has_live_instances") and resource.call("_rust_has_live_instances"):
			last_error="Rust source still has attached instances: "+path
			return false
	return true
