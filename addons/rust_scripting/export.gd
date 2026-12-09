@tool
extends EditorExportPlugin

var _owner: EditorPlugin


func _init(owner: EditorPlugin) -> void:
	_owner = owner


func _get_name() -> String:
	return "Rust Scripts"


func _export_begin(features: PackedStringArray, is_debug: bool, _path: String, _flags: int) -> void:
	if features.has("rust_transactional"):
		# The custom platform resolves its ordinary native preset and prepares
		# Rust in the child transaction, before publishing any output.
		return
	var ready: bool = _owner.prepare_rust_export(features, is_debug)
	var receipt_path := OS.get_environment("RUST_EXPORT_STATUS_FILE")
	if not receipt_path.is_empty():
		var receipt := FileAccess.open(receipt_path, FileAccess.WRITE)
		if receipt != null:
			receipt.store_string(JSON.stringify({"schema": 1, "rust_ready": ready, "debug": is_debug}))
			receipt.close()
	if not ready:
		get_export_platform().add_message(EditorExportPlatform.EXPORT_MESSAGE_ERROR, "Rust build", "Rust preparation failed. This native export callback cannot cancel output; use Rust > Tools > Export Rust bundle for guarded publication.")


func _export_file(path: String, _type: String, _features: PackedStringArray) -> void:
	if not path.ends_with(".rs") or not FileAccess.file_exists(path):
		return
	if FileAccess.get_file_as_string(path).get_slice("\n", 0).strip_edges() != "// godot-rust-script":
		return
	add_file(path, FileAccess.get_file_as_bytes(path), false)
	skip()
