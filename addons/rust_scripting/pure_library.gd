@tool
extends RefCounted

const LibrarySync = preload("res://addons/rust_scripting/library_sync.gd")


static func create(package_name: String, parent: String) -> Dictionary:
	var name := package_name.strip_edges()
	var name_pattern := RegEx.create_from_string("^[A-Za-z_][A-Za-z0-9_]*$")
	if name_pattern.search(name) == null or name in ["self", "Self", "super", "crate"]:
		return {"error": "Use a Rust crate name with letters, digits, and underscores, starting with a letter or underscore."}
	var folder := parent.strip_edges()
	if folder != "res://":
		folder = folder.trim_suffix("/")
	if not folder.begins_with("res://") or folder.contains("\\") or folder.contains("..") or folder.substr(6).contains(":"):
		return {"error": "Choose an existing folder inside the Godot project (res://...)."}
	if folder == "res://addons/rust_scripting" or folder.begins_with("res://addons/rust_scripting/"):
		return {"error": "Create project libraries outside the Rust add-on."}
	var root_path := ProjectSettings.globalize_path("res://").replace("\\", "/").simplify_path()
	var parent_path := ProjectSettings.globalize_path(folder).replace("\\", "/").simplify_path()
	if parent_path != root_path and not parent_path.begins_with(root_path + "/"):
		return {"error": "The library folder must stay inside the Godot project."}
	if not DirAccess.dir_exists_absolute(parent_path):
		return {"error": "The parent folder does not exist: " + folder}
	var crate_path := parent_path.path_join(name)
	if DirAccess.dir_exists_absolute(crate_path) or FileAccess.file_exists(crate_path):
		return {"error": "A file or folder already exists at " + folder.path_join(name)}
	var created_dirs: Array[String] = []
	var created_files: Array[String] = []
	for path in [crate_path, crate_path.path_join("src"), crate_path.path_join("target")]:
		var directory_error := DirAccess.make_dir_absolute(path)
		if directory_error != OK:
			_undo(created_files, created_dirs)
			return {"error": "Could not create the Rust library folder: " + error_string(directory_error)}
		created_dirs.append(path)
	var manifest := "[package]\nname = %s\nversion = \"0.1.0\"\nedition = \"2024\"\n\n[lib]\npath = \"src/lib.rs\"\n\n[dependencies]\n" % JSON.stringify(name)
	var library_source := "//! Pure Rust code shared with Godot scripts.\n// Declare public modules here with `pub mod module_name;`.\n"
	for entry in [
		{"path": crate_path.path_join("Cargo.toml"), "text": manifest},
		{"path": crate_path.path_join("src/lib.rs"), "text": library_source},
		{"path": crate_path.path_join("target/.gdignore"), "text": ""},
	]:
		var file := FileAccess.open(entry.path, FileAccess.WRITE)
		if file == null:
			_undo(created_files, created_dirs)
			return {"error": "Could not write %s: %s" % [entry.path, error_string(FileAccess.get_open_error())]}
		created_files.append(entry.path)
		file.store_string(entry.text)
		file.flush()
		var write_error := file.get_error()
		file.close()
		if write_error != OK:
			_undo(created_files, created_dirs)
			return {"error": "Could not write %s: %s" % [entry.path, error_string(write_error)]}
	return {"path": folder.path_join(name), "name": name}


static func _undo(files: Array[String], directories: Array[String]) -> void:
	for path in files:
		DirAccess.remove_absolute(path)
	for index in range(directories.size() - 1, -1, -1):
		DirAccess.remove_absolute(directories[index])


static func remove(package_name: String, path: String) -> Dictionary:
	var discovered: Dictionary = LibrarySync.libraries()
	if discovered.has("error"):
		return discovered
	var selected := false
	for item in discovered.items:
		if item.name == package_name and item.path == path:
			selected = true
			break
	if not selected or not path.begins_with("res://"):
		return {"error": "The selected Rust library is no longer in the project."}
	var root := ProjectSettings.globalize_path("res://").replace("\\", "/").simplify_path()
	var absolute := ProjectSettings.globalize_path(path).replace("\\", "/").simplify_path()
	if not absolute.begins_with(root + "/") or path.begins_with("res://addons/rust_scripting/"):
		return {"error": "Only project Cargo libraries can be removed."}
	var staging_root := ProjectSettings.globalize_path("res://.godot").replace("\\", "/")
	if not DirAccess.dir_exists_absolute(staging_root):
		var make_error := DirAccess.make_dir_absolute(staging_root)
		if make_error != OK:
			return {"error": "Could not prepare library removal: " + error_string(make_error)}
	var staging := staging_root.path_join("%s_removed_%d_%d" % [package_name, OS.get_process_id(), Time.get_ticks_msec()])
	var move_error := DirAccess.rename_absolute(absolute, staging)
	if move_error != OK:
		return {"error": "Could not move the library for removal: " + error_string(move_error)}
	var unlinked: Dictionary = LibrarySync.unlink_removed_library(path)
	if unlinked.has("error"):
		var restore_error := DirAccess.rename_absolute(staging, absolute)
		if restore_error != OK:
			return {"error": "%s The library remains at %s because moving it back failed: %s" % [unlinked.error, staging, error_string(restore_error)]}
		return unlinked
	var synced: Dictionary = LibrarySync.synchronize()
	if synced.has("error"):
		return _restore_failed_removal(absolute, staging, String(unlinked.original), String(synced.error))
	var archive_root := root.get_base_dir().path_join(root.get_file() + "-rust-library-archive")
	if not DirAccess.dir_exists_absolute(archive_root):
		var archive_error := DirAccess.make_dir_absolute(archive_root)
		if archive_error != OK:
			return _restore_failed_removal(absolute, staging, String(unlinked.original), "Could not create the library archive: " + error_string(archive_error))
	var archive := archive_root.path_join("%s_%d_%d" % [package_name, OS.get_process_id(), Time.get_ticks_msec()])
	var archive_error := DirAccess.rename_absolute(staging, archive)
	if archive_error != OK:
		return _restore_failed_removal(absolute, staging, String(unlinked.original), "Could not archive the library: " + error_string(archive_error))
	return {"path": path, "name": package_name, "archive": archive}


static func _restore_failed_removal(absolute: String, staging: String, original_manifest: String, reason: String) -> Dictionary:
	var manifest_result: Dictionary = LibrarySync.restore_manifest(original_manifest)
	var move_error := DirAccess.rename_absolute(staging, absolute)
	if manifest_result.has("error") or move_error != OK:
		return {"error": "%s Recovery failed; library remains at %s. Manifest: %s. Folder: %s." % [reason, staging, str(manifest_result), error_string(move_error)]}
	return {"error": reason}
