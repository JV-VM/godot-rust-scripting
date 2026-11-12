extends SceneTree

# Measures the dynamic ScriptInstance callback path in a disposable build fixture.
const ITERATIONS := 50000
const REPEATS := 3


func _initialize() -> void:
	ProjectSettings.set_setting("rust_scripting/batch_callbacks", false)
	call_deferred("_benchmark")


func _benchmark() -> void:
	var rust_script: Script = load("res://attached.rs")
	var gd_script: Script = load("res://gd_process.gd")
	var ready_script: Script = load("res://ready_only.rs")
	var inherited_script: Script = load("res://child.rs")
	if rust_script == null or gd_script == null or ready_script == null or inherited_script == null:
		push_error("Runtime benchmark scripts did not load")
		quit(1)
		return
	var rust_node := Node.new()
	var gd_node := Node.new()
	var ready_node := Node.new()
	var inherited_node := Node.new()
	rust_node.set_script(rust_script)
	gd_node.set_script(gd_script)
	ready_node.set_script(ready_script)
	inherited_node.set_script(inherited_script)
	root.add_child(rust_node)
	root.add_child(gd_node)
	root.add_child(ready_node)
	root.add_child(inherited_node)
	if rust_node.get_script() == null or gd_node.get_script() == null:
		push_error("Runtime benchmark scripts did not attach")
		quit(1)
		return
	await process_frame
	if ready_script.has_script_method("_process") or ready_node.is_processing():
		push_error("A ready-only Rust script was scheduled for _process")
		quit(1)
		return
	if not inherited_script.has_script_method("_process") or not inherited_node.is_processing():
		push_error("An inherited Rust _process callback was not scheduled (script method=%s, node processing=%s)" % [inherited_script.has_script_method("_process"), inherited_node.is_processing()])
		quit(1)
		return
	rust_node.set("value", 7)
	if rust_node.get("value") != 7 or rust_node.get("restored") != 0:
		push_error("Rust script state was not writable")
		quit(1)
		return
	rust_script.source_code += "\n// benchmark revision\n"
	rust_node.call("_process", 0.016)
	if rust_node.get("value") != 7 or rust_node.get("restored") != 1:
		push_error("Rust script did not refresh and preserve state after a source revision")
		quit(1)
		return
	# Warm method lookup and script instances before taking samples.
	_call_process(rust_node, 5000)
	_call_process(gd_node, 5000)
	var rust_samples: Array[float] = []
	var gd_samples: Array[float] = []
	for repeat in range(REPEATS):
		if repeat % 2 == 0:
			rust_samples.append(_time_process(rust_node))
			gd_samples.append(_time_process(gd_node))
		else:
			gd_samples.append(_time_process(gd_node))
			rust_samples.append(_time_process(rust_node))
	rust_samples.sort()
	gd_samples.sort()
	print("RUST_RUNTIME_BENCH_JSON:" + JSON.stringify({
		"calls_per_sample": ITERATIONS,
		"repetitions": REPEATS,
		"rust_us_per_call": rust_samples[1],
		"gdscript_us_per_call": gd_samples[1],
		"rust_samples": rust_samples,
		"gdscript_samples": gd_samples,
	}))
	quit(0)


func _call_process(node: Node, count: int) -> void:
	for _index in range(count):
		node.call("_process", 0.016)


func _time_process(node: Node) -> float:
	var started := Time.get_ticks_usec()
	_call_process(node, ITERATIONS)
	return float(Time.get_ticks_usec() - started) / float(ITERATIONS)
