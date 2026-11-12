extends SceneTree

# Measures automatic _process dispatch, including Godot's normal frame loop.
const COUNTS := [100, 1000]
const FRAMES := 120
const WARMUP_FRAMES := 10
const REPEATS := 3


class FrameState:
	extends RefCounted
	var started_usec := 0
	var samples: Array[int] = []


class StartMarker:
	extends Node
	var frame_state: FrameState

	func _process(_delta: float) -> void:
		frame_state.started_usec = Time.get_ticks_usec()


class EndMarker:
	extends Node
	var frame_state: FrameState

	func _process(_delta: float) -> void:
		frame_state.samples.append(Time.get_ticks_usec() - frame_state.started_usec)


func _initialize() -> void:
	Engine.max_fps = 0
	ProjectSettings.set_setting("rust_scripting/batch_callbacks", false)
	call_deferred("_benchmark")


func _benchmark() -> void:
	var rust_script: Script = load("res://attached.rs")
	var gd_script: Script = load("res://gd_process.gd")
	if rust_script == null or gd_script == null:
		push_error("Frame benchmark scripts did not load")
		quit(1)
		return
	var results := []
	for count in COUNTS:
		var rust_samples: Array[float] = []
		var gd_samples: Array[float] = []
		for repeat in range(REPEATS):
			if repeat % 2 == 0:
				rust_samples.append(await _sample(rust_script, count))
				gd_samples.append(await _sample(gd_script, count))
			else:
				gd_samples.append(await _sample(gd_script, count))
				rust_samples.append(await _sample(rust_script, count))
		rust_samples.sort()
		gd_samples.sort()
		results.append({
			"nodes": count,
			"frames_per_sample": FRAMES,
			"rust_us_per_frame": rust_samples[1],
			"gdscript_us_per_frame": gd_samples[1],
			"rust_samples": rust_samples,
			"gdscript_samples": gd_samples,
		})
	print("RUST_FRAME_BENCH_JSON:" + JSON.stringify(results))
	quit(0)


func _sample(script: Script, count: int) -> float:
	var frame_state := FrameState.new()
	var start_marker := StartMarker.new()
	start_marker.frame_state = frame_state
	start_marker.process_priority = -10000
	var parent := Node.new()
	var end_marker := EndMarker.new()
	end_marker.frame_state = frame_state
	end_marker.process_priority = 10000
	root.add_child(start_marker)
	root.add_child(parent)
	root.add_child(end_marker)
	for _index in range(count):
		var node := Node.new()
		node.set_script(script)
		parent.add_child(node)
	for _index in range(WARMUP_FRAMES + 1):
		await process_frame
	frame_state.samples.clear()
	# process_frame is emitted before Node._process; each await records the preceding frame.
	for _index in range(FRAMES):
		await process_frame
	var samples := frame_state.samples.duplicate()
	if samples.size() != FRAMES:
		push_error("Frame benchmark recorded %d of %d expected frames" % [samples.size(), FRAMES])
		quit(1)
		return 0.0
	samples.sort()
	start_marker.queue_free()
	parent.queue_free()
	end_marker.queue_free()
	await process_frame
	return float(samples[int(samples.size() / 2)])
