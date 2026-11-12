@tool
extends SceneTree

# Run only in a temporary Godot project created by tools/benchmark_plugin.py.
class CountingAnalyzer:
	extends RefCounted
	var sync_count := 0

	func analyzer_sync(_path: String, _source: String) -> void:
		sync_count += 1

	func analyzer_restart() -> void:
		pass

	func analyzer_status() -> String:
		return "benchmark stub"

	func analyzer_diagnostics(_path: String, _source: String) -> Array:
		return []

	func analyzer_semantic_tokens(_path: String, _source: String) -> Array:
		return []


func _initialize() -> void:
	call_deferred("_benchmark")


func _benchmark() -> void:
	await create_timer(0.5).timeout
	var plugin: EditorPlugin
	for candidate in root.find_children("*", "EditorPlugin", true, false):
		var script: Script = candidate.get_script()
		if script != null and script.resource_path == "res://addons/rust_scripting/plugin.gd":
			plugin = candidate as EditorPlugin
			break
	if plugin == null:
		push_error("Rust editor plugin did not load")
		quit(1)
		return
	# Control the polling explicitly so an automatic refresh cannot enter a sample.
	plugin.set_process(false)
	if plugin.get("_build_thread") != null:
		push_error("An automatic Cargo build started during the benchmark")
		quit(1)
		return
	plugin.set("_build_pending", false)
	var count := int(OS.get_environment("RUST_BENCH_COUNT"))
	var paths: Array[String] = []
	for index in range(count):
		paths.append("res://bench_sources/module_%04d.rs" % index)
	var result := {
		"godot": String(Engine.get_version_info().get("string", "unknown")),
		"sample_files": count,
	}
	var fingerprints: Dictionary = plugin.get("_source_fingerprints")
	fingerprints.clear()
	result["source_scan_cold"] = _measure(func(): plugin.call("_current_signature", true), 1)
	result["source_scan_warm"] = _measure(func(): plugin.call("_current_signature", false), 25)
	result["source_scan_force_hash"] = _measure(func(): plugin.call("_current_signature", true), 3)
	plugin.set("_source_inventory_dirty", false)
	plugin.set("_source_inventory_scanned_at", Time.get_ticks_msec())
	result["source_periodic_check"] = _measure(func(): plugin.call("_check_sources"), 25)
	var icons: Dictionary = plugin.get("_rust_icon_cache")
	icons.clear()
	result["icon_classify_cold"] = _measure(func(): _classify_icons(plugin, paths), 1)
	result["icon_classify_warm"] = _measure(func(): _classify_icons(plugin, paths), 10)
	result["icon_refresh_warm"] = _measure(func(): plugin.call("_refresh_rust_file_icons"), 10)
	result["icon_cache_entries"] = icons.size()
	var fake := CountingAnalyzer.new()
	plugin.set("_analyzer_language", fake)
	var resource: Script = load("res://bench.rs")
	if resource == null:
		push_error("Benchmark Rust file could not be loaded")
		quit(1)
		return
	EditorInterface.edit_script(resource)
	await create_timer(0.5).timeout
	plugin.call("_restart_analyzer")
	var before := fake.sync_count
	result["buffer_sync_first"] = _measure(func(): plugin.call("_sync_open_rust_buffers"), 1)
	result["buffer_sync_first_calls"] = fake.sync_count - before
	result["buffer_sync_warm"] = _measure(func(): plugin.call("_sync_open_rust_buffers"), 30)
	result["buffer_sync_warm_calls"] = fake.sync_count - before - int(result.buffer_sync_first_calls)
	if result.buffer_sync_first_calls < 1 or result.buffer_sync_warm_calls != 0:
		push_error("Unexpected analyzer sync count for unchanged Rust buffers")
		quit(1)
		return
	result["stub_analyzer_refresh_warm"] = _measure(func(): plugin.call("_refresh_analyzer"), 10)
	if OS.get_environment("RUST_BENCH_LSP") == "1":
		var native: Object = plugin.call("_find_rust_language")
		if native != null:
			plugin.set("_analyzer_language", native)
			plugin.call("_restart_analyzer")
			plugin.call("_sync_open_rust_buffers")
			var started := Time.get_ticks_msec()
			var status := ""
			while Time.get_ticks_msec() - started < 30000:
				status = String(native.call("analyzer_status"))
				if status == "rust-analyzer ready" or status.begins_with("rust-analyzer unavailable") or status == "rust-analyzer initialization failed":
					break
				await create_timer(0.1).timeout
			result["analyzer_start_ms"] = Time.get_ticks_msec() - started
			result["analyzer_status"] = status
			if status == "rust-analyzer ready":
				await create_timer(1.0).timeout
				result["native_analyzer_refresh_warm"] = _measure(func(): plugin.call("_refresh_analyzer"), 10)
			plugin.call("_restart_analyzer")
	print("RUST_PLUGIN_BENCH_JSON:" + JSON.stringify(result))
	quit(0)


func _classify_icons(plugin: EditorPlugin, paths: Array[String]) -> void:
	for path in paths:
		plugin.call("_rust_file_icon", path)


func _measure(action: Callable, repetitions: int) -> Dictionary:
	var samples: Array[int] = []
	for _index in range(repetitions):
		var started := Time.get_ticks_usec()
		action.call()
		samples.append(Time.get_ticks_usec() - started)
	samples.sort()
	return {
		"median_us": samples[int(samples.size() / 2)],
		"p95_us": samples[mini(samples.size() - 1, ceili(samples.size() * 0.95) - 1)],
		"min_us": samples[0],
		"max_us": samples.back(),
		"repetitions": repetitions,
	}
