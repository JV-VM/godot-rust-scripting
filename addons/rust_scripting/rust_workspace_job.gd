@tool
extends RefCounted
## The thread sees command strings only. All editor objects stay on the main thread.
var thread: Thread
var request := ""
var cancel_file := ""
var identity := ""
var request_hash := ""
var cancelled := false
var response := {}

static func _execute(command: Dictionary) -> Dictionary:
	var output: Array = []
	var status := OS.execute(command.executable,command.arguments,output,true)
	return {"status":status,"output":"\n".join(output)}

func start(host: EditorPlugin, payload: Dictionary) -> bool:
	identity=Crypto.new().generate_random_bytes(16).hex_encode()
	var folder := "res://.godot/rust_scripting/workspace-requests"
	DirAccess.make_dir_recursive_absolute(folder)
	request=folder.path_join(identity+".json")
	cancel_file=folder.path_join(identity+".cancel")
	var file := FileAccess.open(request,FileAccess.WRITE)
	if file==null:return false
	file.store_string(JSON.stringify(payload));file.close();request_hash=FileAccess.get_sha256(request)
	var args := PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action","prepare","--request",ProjectSettings.globalize_path(request),"--identity",identity,"--godot",OS.get_executable_path(),"--cancel-file",ProjectSettings.globalize_path(cancel_file),"--owner-pid",str(OS.get_process_id())])
	var command: Dictionary=host._editor_builder_command(ProjectSettings.globalize_path("res://addons/rust_scripting/rust/workspace_async.py"),args)
	if not command.has("executable"):cleanup();return false
	thread=Thread.new()
	if thread.start(_execute.bind(command))!=OK:thread=null;cleanup();return false
	return true

func cancel() -> void:
	cancelled=true
	if not cancel_file.is_empty():
		var file := FileAccess.open(cancel_file,FileAccess.WRITE)
		if file!=null:file.store_string("cancel");file.close()

func poll() -> bool:
	if thread==null:return true
	if thread.is_alive():return false
	response=thread.wait_to_finish();thread=null
	return true

func shutdown() -> void:
	cancel()
	if thread!=null:
		response=thread.wait_to_finish();thread=null
	cleanup()

func cleanup() -> void:
	if not request.is_empty():DirAccess.remove_absolute(request)
	if not cancel_file.is_empty():DirAccess.remove_absolute(cancel_file)
