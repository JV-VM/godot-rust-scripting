extends SceneTree

# Headless, disposable fixture: measures the same compiled Rust scripts with
# direct behavior dispatch and manager dispatch with per-node no-op callbacks.
const COUNTS := [0, 100, 1000]
const FRAMES := 120
const WARMUP := 10
const REPEATS := 3
const PINGS := 50000

class FrameState:
	extends RefCounted
	var started := 0
	var samples: Array[int] = []

class StartMarker:
	extends Node
	var state: FrameState
	func _process(_delta: float) -> void:
		state.started = Time.get_ticks_usec()

class EndMarker:
	extends Node
	var state: FrameState
	func _process(_delta: float) -> void:
		state.samples.append(Time.get_ticks_usec() - state.started)

func _initialize() -> void:
	Engine.max_fps = 0
	ProjectSettings.set_setting("rust_scripting/batch_callbacks", OS.get_environment("RUST_BATCH_MODE") == "batch")
	call_deferred("_benchmark")

func _benchmark() -> void:
	var script: Script = load("res://batch_attached.rs")
	var counter: Script = load("res://batch_counter.rs")
	if script == null or counter == null:
		push_error("Rust benchmark scripts did not load")
		quit(1)
		return
	var batch := OS.get_environment("RUST_BATCH_MODE") == "batch"
	var proof := Node.new()
	proof.set_script(counter)
	root.add_child(proof)
	for _index in range(4):
		await process_frame
	for _index in range(2):
		await physics_frame
	if proof.get("frames") < 1 or proof.get("physics_ticks") < 1:
		push_error("Compiled Rust callbacks did not execute in %s mode" % ["batch" if batch else "direct"])
		quit(1)
		return
	if not proof.is_processing():
		push_error("Rust process flag was unexpectedly disabled in %s mode" % ["batch" if batch else "direct"])
		quit(1)
		return
	proof.queue_free()
	await process_frame
	# A script attached to an already active node must also join the schedule.
	var late := Node.new()
	root.add_child(late)
	late.set_script(counter)
	for _index in range(3):
		await process_frame
	if late.get("frames") < 1:
		push_error("Late Rust script attachment did not process")
		quit(1)
		return
	var before_remove: int = late.get("frames")
	root.remove_child(late)
	await process_frame
	if late.get("frames") != before_remove:
		push_error("Detached Rust node continued processing")
		quit(1)
		return
	root.add_child(late)
	for _index in range(3):
		await process_frame
	if late.get("frames") <= before_remove:
		push_error("Reattached Rust node did not resume")
		quit(1)
		return
	late.queue_free()
	await process_frame
	# The manager runs during pause, while each participant keeps its own mode.
	var always := Node.new()
	always.process_mode = Node.PROCESS_MODE_ALWAYS
	always.set_script(counter)
	root.add_child(always)
	await process_frame
	var before_pause: int = always.get("frames")
	paused = true
	for _index in range(3):
		await process_frame
	paused = false
	if always.get("frames") <= before_pause:
		push_error("Always-processing Rust node stopped while paused")
		quit(1)
		return
	always.queue_free()
	await process_frame
	var results := []
	for count in COUNTS:
		var samples: Array[float] = []
		for _repeat in range(REPEATS):
			samples.append(await _sample(script, count, batch))
		samples.sort()
		results.append({"nodes": count, "frames_per_sample": FRAMES,
			"median_us_per_frame": samples[1], "samples": samples})
	var ping_us := -1.0
	if batch:
		var manager := root.get_node_or_null("RustBatchRuntime")
		if manager == null:
			push_error("Batch runtime manager is missing")
			quit(1)
			return
		for _index in range(5000):
			manager.call("benchmark_ping")
		var ping_samples: Array[float] = []
		for _repeat in range(REPEATS):
			var started := Time.get_ticks_usec()
			for _index in range(PINGS):
				manager.call("benchmark_ping")
			ping_samples.append(float(Time.get_ticks_usec() - started) / float(PINGS))
		ping_samples.sort()
		ping_us = ping_samples[1]
	print("RUST_BATCH_FRAME_JSON:" + JSON.stringify({"mode": "batch" if batch else "direct",
		"results": results, "native_call_roundtrip_us": ping_us}))
	quit(0)

func _sample(script: Script, count: int, batch: bool) -> float:
	var state := FrameState.new()
	var start := StartMarker.new()
	start.state = state
	start.process_priority = -10000
	var parent := Node.new()
	var finish := EndMarker.new()
	finish.state = state
	finish.process_priority = 10000
	root.add_child(start)
	root.add_child(parent)
	root.add_child(finish)
	for _index in range(count):
		var node := Node.new()
		node.set_script(script)
		parent.add_child(node)
	if count > 0 and not parent.get_child(0).is_processing():
		push_error("Per-node process flag was unexpectedly disabled")
		quit(1)
		return 0.0
	for _index in range(WARMUP + 1):
		await process_frame
	state.samples.clear()
	for _index in range(FRAMES):
		await process_frame
	if count > 0 and (parent.get_child(0).get("calls") < FRAMES or parent.get_child(count - 1).get("calls") < FRAMES):
		push_error("Rust process callbacks stopped during the frame sample")
		quit(1)
		return -1.0
	if state.samples.size() != FRAMES:
		push_error("Expected %d samples, got %d" % [FRAMES, state.samples.size()])
		quit(1)
		return 0.0
	state.samples.sort()
	var median := float(state.samples[int(FRAMES / 2)])
	start.queue_free()
	parent.queue_free()
	finish.queue_free()
	await process_frame
	return median
