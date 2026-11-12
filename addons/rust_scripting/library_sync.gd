@tool
extends RefCounted

const RUST_ROOT := "res://addons/rust_scripting/rust"
const MANIFEST := RUST_ROOT + "/Cargo.toml"
const PROJECT_BEGIN := "# BEGIN PROJECT RUST LIBRARIES\n"
const PROJECT_END := "# END PROJECT RUST LIBRARIES\n"
const AUTO_BEGIN := "# BEGIN AUTO-DISCOVERED RUST LIBRARIES\n"
const AUTO_END := "# END AUTO-DISCOVERED RUST LIBRARIES\n"


static func _helper(list_only: bool = false, unlink_path: String = "") -> Dictionary:
	var executable := "py" if OS.get_name() == "Windows" else "python3"
	var arguments := PackedStringArray([ProjectSettings.globalize_path(RUST_ROOT.path_join("sync_libraries.py")), "--project", ProjectSettings.globalize_path("res://")])
	if list_only:
		arguments.append("--list")
	if not unlink_path.is_empty():
		arguments.append_array(PackedStringArray(["--unlink", unlink_path]))
	var output: Array = []
	var status := OS.execute(executable, arguments, output, true)
	var result = null
	# Python writes exactly one JSON result; lock progress messages may precede it.
	var lines := "\n".join(output).strip_edges().split("\n")
	if not lines.is_empty():
		result = JSON.parse_string(lines[-1])
	if not result is Dictionary:
		return {"error": "Rust library synchronization requires Python 3.11+: " + "\n".join(output)}
	if status != 0 and not result.has("error"):
		return {"error": "Rust library synchronization failed: " + str(result)}
	return result


static func libraries() -> Dictionary:
	return _helper(true)


static func unlink_removed_library(path: String) -> Dictionary:
	return _helper(false, path)


static func restore_manifest(content: String) -> Dictionary:
	return _write_manifest(content)


static func synchronize() -> Dictionary:
	return _helper()


static func _write_manifest(updated: String) -> Dictionary:
	var temporary := ProjectSettings.globalize_path(MANIFEST) + ".rust-sync.tmp"
	var file := FileAccess.open(temporary, FileAccess.WRITE)
	if file == null:
		return {"error": "Could not write a temporary Cargo.toml: " + error_string(FileAccess.get_open_error())}
	file.store_string(updated)
	file.flush()
	file.close()
	var result := DirAccess.rename_absolute(temporary, ProjectSettings.globalize_path(MANIFEST))
	if result != OK:
		DirAccess.remove_absolute(temporary)
		return {"error": "Could not replace Cargo.toml: " + error_string(result)}
	return {"changed": true}
