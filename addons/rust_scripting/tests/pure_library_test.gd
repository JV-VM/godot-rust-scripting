extends SceneTree

const PureLibrary = preload("res://addons/rust_scripting/pure_library.gd")


func _initialize() -> void:
	var name := "rust_library_test_%d" % OS.get_process_id()
	var path := "res://" + name
	var result: Dictionary = PureLibrary.create(name, "res://")
	var ok := not result.has("error")
	if ok:
		ok = result.path == path
		ok = ok and FileAccess.file_exists(path.path_join("Cargo.toml"))
		ok = ok and FileAccess.file_exists(path.path_join("src/lib.rs"))
		ok = ok and FileAccess.file_exists(path.path_join("target/.gdignore"))
		ok = ok and PureLibrary.create(name, "res://").has("error")
		ok = ok and PureLibrary.create("bad-name", "res://").has("error")
		ok = ok and FileAccess.get_file_as_string(path.path_join("Cargo.toml")).contains("name = \"%s\"" % name)
		_cleanup(path)
	if not ok:
		push_error("Pure Rust library creation failed: " + str(result))
	quit(0 if ok else 1)


func _cleanup(path: String) -> void:
	var absolute := ProjectSettings.globalize_path(path)
	for file in ["Cargo.toml", "src/lib.rs", "target/.gdignore"]:
		DirAccess.remove_absolute(absolute.path_join(file))
	for directory in ["target", "src", ""]:
		DirAccess.remove_absolute(absolute.path_join(directory))
