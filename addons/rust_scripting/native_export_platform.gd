@tool
extends EditorExportPlatformExtension
## Public Project > Export platform. Delegates a configured native preset into
## the existing transactional exporter; publication is one atomic ZIP rename.
const PLATFORM_NAME := "Rust (transactional)"
var plugin: EditorPlugin
var logo: Texture2D

func setup(owner_plugin: EditorPlugin, icon: Texture2D) -> void:
	plugin = owner_plugin
	logo = icon

func _get_name() -> String:
	return PLATFORM_NAME

func _get_os_name() -> String:
	return "Rust"

func _get_logo() -> Texture2D:
	return logo

func _get_platform_features() -> PackedStringArray:
	return PackedStringArray(["rust_transactional"])

func _get_preset_features(_preset: EditorExportPreset) -> PackedStringArray:
	return PackedStringArray(["rust_transactional"])

func _get_binary_extensions(_preset: EditorExportPreset) -> PackedStringArray:
	return PackedStringArray(["zip"])

func _get_export_options() -> Array[Dictionary]:
	return [{"name":"rust/native_preset","type":TYPE_STRING,"default_value":""}]

func _native_config(preset: EditorExportPreset) -> Dictionary:
	var requested := String(preset.get("rust/native_preset")).strip_edges()
	if requested.is_empty():
		return {"error":"Set Rust > Native Preset to the name of an ordinary export preset."}
	var config := ConfigFile.new()
	if config.load("res://export_presets.cfg") != OK:
		return {"error":"Cannot read export_presets.cfg."}
	var platforms := {"Linux":"linux","Windows Desktop":"windows","macOS":"macos","Android":"android","iOS":"ios"}
	for section in config.get_sections():
		if not section.begins_with("preset.") or section.ends_with(".options"):
			continue
		if String(config.get_value(section,"name","")) != requested:
			continue
		var platform := String(config.get_value(section,"platform",""))
		if not platforms.has(platform):
			return {"error":"Choose an ordinary native preset, not another Rust wrapper."}
		var os_name: String = platforms[platform]
		var arch := String(config.get_value(section+".options","binary_format/architecture","arm64" if os_name in ["android","ios"] else "x86_64"))
		if arch == "universal" and os_name == "macos":
			return {"error":"Choose an explicit macOS architecture; the transactional wrapper does not prepare universal binaries."}
		return {"preset":requested,"os":os_name,"arch":arch}
	return {"error":"Native export preset not found: "+requested}

func _has_valid_export_configuration(preset: EditorExportPreset, _debug: bool) -> bool:
	var config := _native_config(preset)
	set_config_error(String(config.get("error","")))
	set_config_missing_templates(false)
	return not config.has("error")

func _has_valid_project_configuration(preset: EditorExportPreset) -> bool:
	return not _native_config(preset).has("error")

func _can_export(preset: EditorExportPreset, debug: bool) -> bool:
	return _has_valid_export_configuration(preset,debug) and _has_valid_project_configuration(preset)

func _export_project(preset: EditorExportPreset, debug: bool, path: String, flags: int) -> Error:
	if flags != 0:
		add_message(EXPORT_MESSAGE_ERROR,"Rust export","Run/deploy debug flags are not supported by the transactional bundle platform.")
		return ERR_UNAVAILABLE
	if not is_instance_valid(plugin) or plugin.get("_build_thread") != null:
		add_message(EXPORT_MESSAGE_ERROR,"Rust export","Wait for the current Rust build before exporting.")
		return ERR_BUSY
	var config := _native_config(preset)
	if config.has("error"):
		add_message(EXPORT_MESSAGE_ERROR,"Rust export",String(config.error))
		return ERR_INVALID_PARAMETER
	var output := ProjectSettings.globalize_path(path)
	if not output.is_absolute_path():
		output = ProjectSettings.globalize_path("res://").path_join(path).simplify_path()
	if not output.is_absolute_path() or not output.ends_with(".zip"):
		add_message(EXPORT_MESSAGE_ERROR,"Rust export","Choose an absolute .zip path outside the project.")
		return ERR_INVALID_PARAMETER
	# The exporter consumes disk snapshots. Never silently discard unsaved Rust.
	var actions = plugin.get("_editor_actions")
	if actions != null:
		for source_path in actions.documents():
			var document: Dictionary = actions.documents()[source_path]
			if document.source != FileAccess.get_file_as_string(source_path):
				add_message(EXPORT_MESSAGE_ERROR,"Rust export","Save All before exporting: "+source_path)
				return ERR_BUSY
	var args := PackedStringArray(["--godot",OS.get_executable_path(),"--project",ProjectSettings.globalize_path("res://"),"--os",config.os,"--arch",config.arch,"--preset",config.preset,"--output",output,"--bundle"])
	if debug:
		args.append("--debug")
	var result: Dictionary = plugin._run_editor_builder(ProjectSettings.globalize_path("res://addons/rust_scripting/tools/export_game.py"),args)
	if int(result.status) != 0:
		add_message(EXPORT_MESSAGE_ERROR,"Rust export","Export failed; previous bundle preserved.\n"+str(result.output).right(4000))
		return FAILED
	add_message(EXPORT_MESSAGE_INFO,"Rust export","Bundle published: "+output)
	return OK

func _export_pack(_preset: EditorExportPreset, _debug: bool, _path: String, _flags: int) -> Error:
	add_message(EXPORT_MESSAGE_ERROR,"Rust export","Use Export Project to publish a complete guarded bundle.")
	return ERR_UNAVAILABLE

func _export_zip(preset: EditorExportPreset, debug: bool, path: String, flags: int) -> Error:
	return _export_project(preset,debug,path,flags)
