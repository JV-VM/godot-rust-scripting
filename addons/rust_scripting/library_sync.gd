@tool
extends RefCounted

const RUST_ROOT := "res://addons/rust_scripting/rust"
const MANIFEST := RUST_ROOT + "/Cargo.toml"
const PROJECT_BEGIN := "# BEGIN PROJECT RUST LIBRARIES\n"
const PROJECT_END := "# END PROJECT RUST LIBRARIES\n"
const AUTO_BEGIN := "# BEGIN AUTO-DISCOVERED RUST LIBRARIES\n"
const AUTO_END := "# END AUTO-DISCOVERED RUST LIBRARIES\n"


static func libraries() -> Dictionary:
	var crates := {}
	var duplicate_names := []
	_discover_crates("res://", crates, duplicate_names)
	if not duplicate_names.is_empty():
		return {"error": "Multiple project crates use the same package name: " + ", ".join(duplicate_names)}
	var names := crates.keys()
	names.sort()
	var items: Array[Dictionary] = []
	for name in names:
		items.append({"name": name, "path": crates[name]})
	return {"items": items}


static func unlink_removed_library(path: String) -> Dictionary:
	if not FileAccess.file_exists(MANIFEST):
		return {"error": "The Rust add-on Cargo.toml is missing."}
	var original := FileAccess.get_file_as_string(MANIFEST)
	var lines := original.split("\n", true)
	var project_section := false
	var section := ""
	var changed := false
	var kept: PackedStringArray = []
	var path_pattern := RegEx.create_from_string("\\bpath\\s*=\\s*[\"']([^\"']+)[\"']")
	var selected_absolute := ProjectSettings.globalize_path(path).replace("\\", "/").simplify_path()
	for line in lines:
		if line == PROJECT_BEGIN.trim_suffix("\n"):
			project_section = true
		elif line == PROJECT_END.trim_suffix("\n"):
			project_section = false
		var code := line.split("#", true, 1)[0].strip_edges()
		if code.begins_with("["):
			section = code
		var match_result := path_pattern.search(code)
		var configured_path := match_result.get_string(1) if match_result != null else ""
		var dependency_absolute := configured_path if configured_path.is_absolute_path() else ProjectSettings.globalize_path(RUST_ROOT).path_join(configured_path)
		if match_result != null and dependency_absolute.replace("\\", "/").simplify_path() == selected_absolute:
			var key := code.split("=", true, 1)[0].strip_edges()
			if not project_section or section != "[dependencies]" or key == "path":
				return {"error": "The library has a path dependency outside the managed project section. Remove that entry manually before deleting the crate."}
			changed = true
			continue
		kept.append(line)
	if not changed:
		return {"original": original, "changed": false}
	var updated := "\n".join(kept)
	var result := _write_manifest(updated)
	if result.has("error"):
		return result
	return {"original": original, "changed": true}


static func restore_manifest(content: String) -> Dictionary:
	return _write_manifest(content)


static func synchronize() -> Dictionary:
	if not FileAccess.file_exists(MANIFEST):
		return {"error": "The Rust add-on Cargo.toml is missing."}
	var original := FileAccess.get_file_as_string(MANIFEST)
	var project_start := original.find(PROJECT_BEGIN)
	var project_end := original.find(PROJECT_END)
	var auto_start := original.find(AUTO_BEGIN)
	var auto_end := original.find(AUTO_END)
	if (project_start < 0) != (project_end < 0) or (auto_start < 0) != (auto_end < 0):
		return {"error": "Cargo.toml has an incomplete Rust library marker block."}
	if project_start >= 0 and (project_end <= project_start or original.find(PROJECT_BEGIN, project_start + 1) >= 0 or original.find(PROJECT_END, project_end + 1) >= 0):
		return {"error": "Cargo.toml has duplicate or misplaced project library markers."}
	if auto_start >= 0 and (project_start < 0 or auto_start <= project_start or auto_end <= auto_start or auto_end >= project_end or original.find(AUTO_BEGIN, auto_start + 1) >= 0 or original.find(AUTO_END, auto_end + 1) >= 0):
		return {"error": "Cargo.toml has duplicate or misplaced auto-discovered library markers."}

	var crates := {}
	var duplicate_names := []
	_discover_crates("res://", crates, duplicate_names)
	if not duplicate_names.is_empty():
		return {"error": "Multiple project crates use the same package name: " + ", ".join(duplicate_names)}
	if crates.has("godot_rust_scripting"):
		return {"error": "A project crate cannot use the add-on package name godot_rust_scripting."}

	var without_auto := original
	if auto_start >= 0:
		without_auto = original.substr(0, auto_start) + original.substr(auto_end + AUTO_END.length())
	var existing := _existing_dependencies(without_auto)
	var names := crates.keys()
	names.sort()
	var additions: PackedStringArray = []
	for name in names:
		var folder: String = crates[name]
		var relative := folder.trim_prefix("res://")
		var cargo_path := "../../../" + relative
		if existing.names.has(name) or existing.paths.has(RUST_ROOT.path_join(cargo_path).simplify_path()):
			continue
		additions.append("%s = { path = %s }" % [name, JSON.stringify(cargo_path)])

	var auto_block := AUTO_BEGIN + ("\n".join(additions) + "\n" if not additions.is_empty() else "") + AUTO_END
	var updated := original
	if auto_start >= 0:
		updated = original.substr(0, auto_start) + auto_block + original.substr(auto_end + AUTO_END.length())
	elif not additions.is_empty() and project_start >= 0:
		updated = original.substr(0, project_end) + auto_block + original.substr(project_end)
	elif not additions.is_empty():
		var section := PROJECT_BEGIN + auto_block + PROJECT_END
		var insert_at := _dependencies_end(original)
		if insert_at < 0:
			return {"error": "Cargo.toml has no [dependencies] section."}
		updated = original.substr(0, insert_at) + section + "\n" + original.substr(insert_at)

	if updated == original:
		return {"changed": false, "found": crates.size(), "added": 0}
	var write_result := _write_manifest(updated)
	if write_result.has("error"):
		return write_result
	return {"changed": true, "found": crates.size(), "added": additions.size()}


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


static func _discover_crates(folder: String, crates: Dictionary, duplicate_names: Array) -> void:
	if FileAccess.file_exists(folder.path_join("Cargo.toml")) and folder != RUST_ROOT:
		var manifest := FileAccess.get_file_as_string(folder.path_join("Cargo.toml"))
		var name := _package_name(manifest)
		if not name.is_empty() and (FileAccess.file_exists(folder.path_join("src/lib.rs")) or manifest.contains("[lib]")):
			if crates.has(name):
				if not duplicate_names.has(name):
					duplicate_names.append(name)
			else:
				crates[name] = folder
	for directory in DirAccess.get_directories_at(folder):
		if directory in ["target", ".godot", ".codex", ".git", "dist", "build"]:
			continue
		if folder == "res://addons" and (directory == "rust_scripting" or directory.begins_with(".rust_scripting.")):
			continue
		var child := folder.path_join(directory)
		if FileAccess.file_exists(child.path_join(".gdignore")):
			continue
		_discover_crates(child, crates, duplicate_names)


static func _package_name(manifest: String) -> String:
	var section := ""
	var pattern := RegEx.create_from_string("^name\\s*=\\s*[\"']([A-Za-z0-9_-]+)[\"']")
	for line in manifest.split("\n"):
		var value := line.split("#", true, 1)[0].strip_edges()
		if value.begins_with("["):
			section = value
		elif section == "[package]":
			var match_result := pattern.search(value)
			if match_result != null:
				return match_result.get_string(1)
	return ""


static func _existing_dependencies(manifest: String) -> Dictionary:
	var names := {}
	var paths := {}
	var section := ""
	var key_pattern := RegEx.create_from_string("^(?:([A-Za-z0-9_-]+)|[\"']([A-Za-z0-9_-]+)[\"'])\\s*=")
	var path_pattern := RegEx.create_from_string("\\bpath\\s*=\\s*[\"']([^\"']+)[\"']")
	var package_pattern := RegEx.create_from_string("\\bpackage\\s*=\\s*[\"']([^\"']+)[\"']")
	for line in manifest.split("\n"):
		var value := line.strip_edges()
		if value.begins_with("["):
			section = value.trim_prefix("[").trim_suffix("]")
			if section.begins_with("dependencies."):
				var dependency_name := section.trim_prefix("dependencies.").trim_prefix('"').trim_suffix('"').trim_prefix("'").trim_suffix("'")
				names[dependency_name] = true
			continue
		if section != "dependencies" and not section.contains(".dependencies"):
			continue
		var key_match := key_pattern.search(value)
		if key_match == null:
			continue
		var key := key_match.get_string(1) if not key_match.get_string(1).is_empty() else key_match.get_string(2)
		names[key] = true
		var package_match := package_pattern.search(value)
		if package_match != null:
			names[package_match.get_string(1)] = true
		var path_match := path_pattern.search(value)
		if path_match != null:
			paths[RUST_ROOT.path_join(path_match.get_string(1)).simplify_path()] = true
	return {"names": names, "paths": paths}


static func _dependencies_end(manifest: String) -> int:
	var offset := 0
	var in_dependencies := false
	for line in manifest.split("\n", true):
		var value := line.strip_edges()
		if value == "[dependencies]":
			in_dependencies = true
		elif in_dependencies and value.begins_with("["):
			return offset
		offset += line.length() + 1
	return manifest.length() if in_dependencies else -1
