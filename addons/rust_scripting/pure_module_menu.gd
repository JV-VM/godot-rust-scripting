@tool
extends EditorContextMenuPlugin

var create_module: Callable
var rust_icon: Texture2D


func _popup_menu(_paths: PackedStringArray) -> void:
	add_context_menu_item("Pure Rust Module...", create_module, rust_icon)
