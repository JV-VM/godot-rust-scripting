extends SceneTree


func _initialize() -> void:
	call_deferred("_check")


func _check() -> void:
	if not EngineDebugger.is_active():
		push_error("Godot debugger was not active under --debug")
		quit(1)
		return
	var script: Script = load("res://debug_probe.rs")
	if script == null:
		push_error("Rust debugger probe did not load")
		quit(1)
		return
	var node := Node.new()
	node.set_script(script)
	root.add_child(node)
	node.call("_process", 0.016)
	if node.get("depth") != 1:
		push_error("Rust debugger frame was not active inside _process")
		quit(1)
		return
	print("RUST_DEBUG_CALLBACK_JSON:" + JSON.stringify({"active": true, "depth": node.get("depth")}))
	quit(0)
