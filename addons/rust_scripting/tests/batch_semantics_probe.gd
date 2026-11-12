extends SceneTree

# Run in a disposable project containing batch_counter.rs and batch_panic.rs.

func _initialize() -> void:
	call_deferred("_run")


func _fail(message: String) -> void:
	push_error(message)
	quit(1)


func _run() -> void:
	var counter_script: Script = load("res://batch_counter.rs")
	var panic_script: Script = load("res://batch_panic.rs")
	if counter_script == null or panic_script == null:
		_fail("Batch regression scripts did not load")
		return
	var default_direct := Node.new()
	default_direct.set_script(counter_script)
	root.add_child(default_direct)
	for _index in range(3):
		await process_frame
	if default_direct.get("calls") < 1 or root.has_node("RustBatchRuntime"):
		_fail("Default dispatch was not per-node")
		return
	default_direct.queue_free()
	await process_frame
	ProjectSettings.set_setting("rust_scripting/batch_callbacks", true)
	var counter := Node.new()
	counter.set_script(counter_script)
	root.add_child(counter)
	for _index in range(4):
		await process_frame
	if counter.get("calls") < 2 or not counter.is_processing():
		_fail("Batched node did not preserve its native processing flag")
		return

	counter.set_process(false)
	var stopped: int = counter.get("calls")
	for _index in range(4):
		await process_frame
	if counter.get("calls") != stopped:
		_fail("set_process(false) did not stop batched callbacks")
		return
	counter.set_process(true)
	for _index in range(3):
		await process_frame
	if counter.get("calls") <= stopped:
		_fail("set_process(true) did not resume batched callbacks")
		return

	for _index in range(3):
		await physics_frame
	counter.set_physics_process(false)
	var physics_stopped: int = counter.get("physics_ticks")
	for _index in range(4):
		await physics_frame
	if counter.get("physics_ticks") != physics_stopped:
		_fail("set_physics_process(false) did not stop batched callbacks")
		return
	counter.set_physics_process(true)
	for _index in range(3):
		await physics_frame
	if counter.get("physics_ticks") <= physics_stopped:
		_fail("set_physics_process(true) did not resume batched callbacks")
		return

	counter_script.source_code += "\n// regression revision\n"
	for _index in range(3):
		await process_frame
	if counter.get("restored") != 1:
		_fail("Batch callback did not refresh the script revision")
		return

	var panicking := Node.new()
	panicking.set_script(panic_script)
	root.add_child(panicking)
	var before_panic: int = counter.get("calls")
	for _index in range(4):
		await process_frame
	if panicking.get("calls") != 1 or counter.get("calls") <= before_panic:
		_fail("A panic lost behavior state or disabled the batch scheduler")
		return

	ProjectSettings.set_setting("rust_scripting/batch_callbacks", false)
	var direct := Node.new()
	direct.set_script(panic_script)
	root.add_child(direct)
	for _index in range(4):
		await process_frame
	if direct.get("calls") < 2:
		_fail("Individual callback did not restore behavior after panic")
		return
	print("RUST_BATCH_SEMANTICS_PASS")
	quit(0)
