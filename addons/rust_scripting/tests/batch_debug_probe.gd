extends SceneTree

func _initialize() -> void:
	ProjectSettings.set_setting("rust_scripting/batch_callbacks", true)
	call_deferred("_check")

func _check() -> void:
	if not EngineDebugger.is_active():
		push_error("Godot debugger was not active under --debug")
		quit(1)
		return
	var script: Script = load("res://debug_probe.rs")
	var node := Node.new()
	node.set_script(script)
	root.add_child(node)
	for _index in range(3):
		await process_frame
	if not node.is_processing() or node.get("depth") != 1:
		push_error("Batched Rust callback lost its debugger frame")
		quit(1)
		return
	print("RUST_BATCH_DEBUG_JSON:" + JSON.stringify({"active": true, "depth": node.get("depth")}))
	quit(0)
