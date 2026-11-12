@tool
extends EditorExportPlugin

var _owner: EditorPlugin


func _init(owner: EditorPlugin) -> void:
	_owner = owner


func _get_name() -> String:
	return "Rust Scripts"


func _export_begin(features: PackedStringArray, is_debug: bool, _path: String, _flags: int) -> void:
	_owner.prepare_rust_export(features, is_debug)


func _export_file(path: String, _type: String, _features: PackedStringArray) -> void:
	if not path.ends_with(".rs") or not FileAccess.file_exists(path):
		return
	if FileAccess.get_file_as_string(path).get_slice("\n", 0).strip_edges() != "// godot-rust-script":
		return
	add_file(path, FileAccess.get_file_as_bytes(path), false)
	skip()
