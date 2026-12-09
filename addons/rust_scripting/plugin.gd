@tool
extends EditorPlugin

const MENU_NAME := "Build Rust Scripts"
const PURE_MODULE_MENU_NAME := "New Pure Rust Module..."
const PURE_LIBRARY_MENU_NAME := "New Pure Rust Library..."
const RUST_ROOT := "res://addons/rust_scripting/rust"
const EXTENSION_DESCRIPTOR := "res://addons/rust_scripting/rust_scripting.gdextension"
const EXTENSION_TEMPLATE := "res://addons/rust_scripting/rust_scripting.gdextension.template"
const BUILD_VERSION_PATH := "res://addons/rust_scripting/rust/staged/debug/.plugin-version"
const PURE_MODULE_TEMPLATE := "res://addons/rust_scripting/templates/pure_module.rs.template"
const TEXTFILE_EXTENSIONS_SETTING := "docks/filesystem/textfile_extensions"
const FORMAT_MENU_NAME := "Format Current Rust Script"
const RESTART_MENU_NAME := "Restart Editor for Rust"
const DIAGNOSTIC_GUTTER := "Rust diagnostics"
const ANALYZER_GUTTER := "rust-analyzer diagnostics"
const SOURCE_POLL_BATCH := 64
const SOURCE_HASH_AUDIT_BATCH := 16
const SOURCE_EVENT_AUDIT_BATCH := 16
const SOURCE_INVENTORY_INTERVAL_MS := 30000
const SOURCE_EVENT_DEBOUNCE_MS := 400
const SOURCE_READ_CHUNK := 256 * 1024
const RUST_SCENE_MARKER := 'type="RustScript"'
const RustExportPlugin = preload("res://addons/rust_scripting/export.gd")
const RustSyntaxHighlighter = preload("res://addons/rust_scripting/rust_highlighter.gd")
const PureModuleMenu = preload("res://addons/rust_scripting/pure_module_menu.gd")
const PureLibrary = preload("res://addons/rust_scripting/pure_library.gd")
const LibrarySync = preload("res://addons/rust_scripting/library_sync.gd")
const PURE_RUST_ICON_PATH := "res://addons/rust_scripting/pure-rust.svg"
const GODOT_RUST_ICON_PATH := "res://addons/rust_scripting/gd-rust.svg"
const TOOL_NEW_PURE := 1
const TOOL_FORMAT := 2
const TOOL_DOCS := 3
const TOOL_REFERENCES := 4
const TOOL_RENAME := 5
const TOOL_QUICK_FIX := 6
const TOOL_ROLLBACK := 7
const TOOL_NEW_RESOURCE := 8
const TOOL_NEW_REFCOUNTED := 9
const TOOL_EXPORT_BUNDLE := 10
var _guarded_export:ConfirmationDialog

var _new_rust_base := ""

var _build_thread: Thread
var _build_pending := false
var _editor_build_pending := false
var _active_build_kind := ""
var _bootstrap_build := false
var _running_signature := ""
var _source_signature := ""
var _cached_source_signature := ""
var _source_fingerprints: Dictionary = {}
var _source_directory_entries: Dictionary = {}
var _source_paths := PackedStringArray()
var _source_poll_cursor := 0
var _source_audit_cursor := 0
var _source_event_audit_remaining := 0
var _source_inventory_ready := false
var _source_inventory_dirty := false
var _source_inventory_changed_at := 0
var _source_inventory_scanned_at := 0
var _scan_elapsed := 0.0
var _icon_elapsed := 0.0
var _build_queued_at := 0
var _loaded_library_hash := ""
var _dock: EditorDock
var _status: Label
var _diagnostics: ItemList
var _analyzer_diagnostics: ItemList
var _references: ItemList
var _analyzer_status: Label
var _insight_dialog: AcceptDialog
var _pure_module_dialog: FileDialog
var _pure_library_dialog: ConfirmationDialog
var _pure_library_name: LineEdit
var _pure_library_parent: LineEdit
var _library_manager: AcceptDialog
var _library_picker: OptionButton
var _managed_libraries: Array[Dictionary] = []
var _library_dependencies: ItemList
var _dependency_spec: LineEdit
var _dependency_features: LineEdit
var _dependency_kind: OptionButton
var _dependency_add_button: Button
var _dependency_remove_button: Button
var _remove_library_button: Button
var _library_manager_status: Label
var _remove_library_dialog: ConfirmationDialog
var _dependency_thread: Thread
var _dependency_task: Dictionary = {}
var _pure_module_menu: EditorContextMenuPlugin
var _pure_file_types_checked := false
var _file_error_dialog: AcceptDialog
var _rename_dialog: ConfirmationDialog
var _rename_name: LineEdit
var _rename_preview: ConfirmationDialog
var _pending_rename: Array = []
var _pending_edit_disk: Dictionary = {}
var _pending_action_label := "Rename"
var _actions_dialog: ConfirmationDialog
var _action_items: ItemList
var _actions: Array = []
var _completion_elapsed := 0.0
var _editor_actions: RefCounted
var _pending_edit_sources := {}
var _rename_context := {}
var _action_open_signature := 0
var _analyzer_language: Object
var _synced_buffers: Dictionary = {}
var _script_map_hash := ""
var _analyzer_render_key := ""
var _analyzer_marked_edit: CodeEdit
var _analyzer_gutter := -1
var _highlighted_edit: CodeEdit
var _previous_highlighter: SyntaxHighlighter
var _previous_completion_prefixes: PackedStringArray
var _registered_highlighter: EditorSyntaxHighlighter
var _restart_button: Button
var _editor_build_button: Button
var _rollback_ready := false
var _annotations: Dictionary = {}
var _annotations_revision := 0
var _embedded_annotation_sources: Variant
var _marked_edit: CodeEdit
var _marked_gutter := -1
var _rendered_markers := ""
var _export_plugin: EditorExportPlugin
var _native_export_platform: EditorExportPlatformExtension
var _filesystem_tree: Tree
var _filesystem_list: ItemList
var _pure_rust_icon: Texture2D
var _exiting := false
var _workspace_recovery_error := ""
var _filesystem_scan_requested := false
var _filesystem_scan_scheduled := false
var _filesystem_update_paths := {}
var _filesystem_uid_bindings := {}
var _godot_rust_icon: Texture2D
var _rust_icon_cache: Dictionary = {}
var _script_dialog_hooks: Array[Dictionary] = []


func _enter_tree() -> void:
	_pure_rust_icon = _read_svg_icon(PURE_RUST_ICON_PATH)
	_godot_rust_icon = _read_svg_icon(GODOT_RUST_ICON_PATH)
	_register_pure_rust_text_files()
	_create_dock()
	_recover_workspace_transactions()
	_pure_module_menu = PureModuleMenu.new()
	_pure_module_menu.create_module = _show_new_pure_module_from_filesystem
	_pure_module_menu.rust_icon = _pure_rust_icon
	add_context_menu_plugin(EditorContextMenuPlugin.CONTEXT_SLOT_FILESYSTEM_CREATE, _pure_module_menu)
	_export_plugin = RustExportPlugin.new(self)
	add_export_plugin(_export_plugin)
	_native_export_platform = preload("res://addons/rust_scripting/native_export_platform.gd").new()
	_native_export_platform.setup(self,_godot_rust_icon)
	add_export_platform(_native_export_platform)
	add_tool_menu_item(MENU_NAME, _queue_build)
	add_tool_menu_item(PURE_MODULE_MENU_NAME, _show_new_pure_module)
	add_tool_menu_item(PURE_LIBRARY_MENU_NAME, _show_new_pure_library)
	add_tool_menu_item(FORMAT_MENU_NAME, _format_current_rust)
	add_tool_menu_item(RESTART_MENU_NAME, _restart_editor)
	get_editor_interface().get_resource_filesystem().filesystem_changed.connect(_on_filesystem_changed)
	get_editor_interface().get_resource_filesystem().filesystem_changed.connect(_refresh_pure_file_types)
	get_editor_interface().get_script_editor().editor_script_changed.connect(_on_editor_script_changed)
	_registered_highlighter = RustSyntaxHighlighter.new()
	get_editor_interface().get_script_editor().register_syntax_highlighter(_registered_highlighter)
	_source_signature = _current_signature(true)
	_loaded_library_hash = _library_hash()
	_analyzer_language = _find_rust_language()
	_editor_actions = preload("res://addons/rust_scripting/rust_editor_actions.gd").new()
	_editor_actions.setup(self)
	_script_map_hash = _current_script_map_hash()
	_set_status("Ready. Save a Rust script or press Build Rust." if _workspace_recovery_error.is_empty() else "Rust workspace recovery blocked: "+_workspace_recovery_error)
	call_deferred("_refresh_current_markers")
	call_deferred("_refresh_analyzer")
	call_deferred("_refresh_pure_file_types")
	call_deferred("_refresh_rust_file_icons")
	call_deferred("_refresh_rust_script_editor_icons")
	call_deferred("_setup_script_dialogs")
	if not _workspace_recovery_error.is_empty():
		return
	if _loaded_library_hash.is_empty() or not FileAccess.file_exists(EXTENSION_DESCRIPTOR) or _staged_plugin_version() != _plugin_version():
		_bootstrap_build = true
		_queue_build()
		_set_status("Building the Rust editor integration automatically…")
	elif _analyzer_language == null:
		_restart_button.visible = true
		_set_status("Rust library is staged, but the language is not loaded. Restart the editor to enable Attach Script.")


func _recover_workspace_transactions() -> void:
	# No helper process on the normal startup path without transaction history.
	var pending := false
	for folder in ["res://.godot/rust_scripting/workspace-transactions","res://.godot/rust_scripting/native-workspace-transactions"]:
		if not DirAccess.dir_exists_absolute(folder):continue
		for name in DirAccess.get_files_at(folder):
			if not name.ends_with(".json"):continue
			var record = JSON.parse_string(FileAccess.get_file_as_string(folder.path_join(name)))
			if not record is Dictionary or record.get("state","") not in ["applied","undone"]:
				pending = true
				break
	if not pending:
		return
	var response := _run_editor_builder(ProjectSettings.globalize_path(RUST_ROOT.path_join("workspace_transaction.py")),PackedStringArray(["--project",ProjectSettings.globalize_path("res://"),"--action","recover"]))
	var result = JSON.parse_string(String(response.output).strip_edges())
	if int(response.status) != 0 or not result is Dictionary or result.get("status") != "ok":
		_workspace_recovery_error = String(result.get("error",response.output)) if result is Dictionary else String(response.output)
	else:
		_request_filesystem_scan(PackedStringArray(result.get("updated_paths",[])))


func _request_filesystem_scan(paths: PackedStringArray = PackedStringArray(), uid_bindings: Dictionary = {}) -> void:
	if _exiting or not is_inside_tree():
		return
	for uid in uid_bindings:_filesystem_uid_bindings[uid]=uid_bindings[uid]
	for path in paths:
		_filesystem_update_paths[path]=true
	_filesystem_scan_requested = true
	if not _filesystem_scan_scheduled:
		_filesystem_scan_scheduled = true
		# A deferred callback may be flushed inside editor initialization or a
		# progress dialog. Use a future frame, independent of plugin processing.
		get_tree().process_frame.connect(_flush_filesystem_scan, CONNECT_ONE_SHOT)


func _flush_filesystem_scan() -> void:
	_filesystem_scan_scheduled = false
	if _exiting or not is_inside_tree() or not _filesystem_scan_requested:
		return
	var filesystem := get_editor_interface().get_resource_filesystem()
	# is_scanning includes the engine's first scan. Imports can run nested
	# main-loop iterations; their process_frame signal is not a safe scan point.
	if filesystem.is_scanning() or filesystem.is_importing():
		_request_filesystem_scan()
		return
	_filesystem_scan_requested = false
	# A full scan replaces EditorFileSystem's directory tree. Godot's startup
	# documentation loader can still traverse that tree after is_scanning clears.
	# Incremental source scanning keeps the root alive and coalesces native work.
	var paths := _filesystem_update_paths.keys()
	var bindings := _filesystem_uid_bindings.duplicate()
	_filesystem_update_paths.clear();_filesystem_uid_bindings.clear()
	# Remove stale identities before adding their renamed destinations. Source
	# scanning alone does not discover every newly created file in Godot 4.7.2.
	for exists in [false,true]:
		for path in paths:
			if FileAccess.file_exists(path)==exists:filesystem.update_file(path)
	for uid in bindings:
		var destination=bindings[uid]
		if destination==null:
			if ResourceUID.has_id(uid):ResourceUID.remove_id(uid)
		elif FileAccess.file_exists(destination):
			if ResourceUID.has_id(uid):ResourceUID.set_id(uid,destination)
			else:ResourceUID.add_id(uid,destination)
	filesystem.scan_sources()


func _exit_tree() -> void:
	_exiting = true
	_filesystem_scan_requested = false
	_filesystem_update_paths.clear();_filesystem_uid_bindings.clear()
	if _filesystem_scan_scheduled and get_tree().process_frame.is_connected(_flush_filesystem_scan):
		get_tree().process_frame.disconnect(_flush_filesystem_scan)
	_filesystem_scan_scheduled = false
	_build_pending = false
	_editor_build_pending = false
	set_process(false)
	if _editor_actions != null:
		_editor_actions.shutdown()
		_editor_actions = null
	for hook in _script_dialog_hooks:
		if is_instance_valid(hook.language) and hook.language.item_selected.is_connected(hook.language_callback):
			hook.language.item_selected.disconnect(hook.language_callback)
		if is_instance_valid(hook.dialog) and hook.dialog.visibility_changed.is_connected(hook.visibility_callback):
			hook.dialog.visibility_changed.disconnect(hook.visibility_callback)
	_script_dialog_hooks.clear()
	remove_context_menu_plugin(_pure_module_menu)
	_pure_module_menu = null
	remove_export_plugin(_export_plugin)
	_export_plugin = null
	if _native_export_platform != null:
		remove_export_platform(_native_export_platform)
		_native_export_platform = null
	remove_tool_menu_item(MENU_NAME)
	remove_tool_menu_item(PURE_MODULE_MENU_NAME)
	remove_tool_menu_item(PURE_LIBRARY_MENU_NAME)
	remove_tool_menu_item(FORMAT_MENU_NAME)
	remove_tool_menu_item(RESTART_MENU_NAME)
	get_editor_interface().get_resource_filesystem().filesystem_changed.disconnect(_on_filesystem_changed)
	get_editor_interface().get_resource_filesystem().filesystem_changed.disconnect(_refresh_pure_file_types)
	get_editor_interface().get_script_editor().editor_script_changed.disconnect(_on_editor_script_changed)
	_clear_markers()
	_clear_analyzer_marks()
	_restore_highlighter()
	get_editor_interface().get_script_editor().unregister_syntax_highlighter(_registered_highlighter)
	_registered_highlighter = null
	if _build_thread != null:
		_build_thread.wait_to_finish()
		_build_thread = null
	if _dependency_thread != null:
		_dependency_thread.wait_to_finish()
		_dependency_thread = null
	remove_dock(_dock)
	_dock.queue_free()


func _setup_script_dialogs() -> void:
	var rust_language_index := -1
	for index in range(Engine.get_script_language_count()):
		var language := Engine.get_script_language(index)
		if language != null and language.has_method("analyzer_sync"):
			rust_language_index = index
			break
	if rust_language_index < 0:
		return
	for candidate in get_tree().root.find_children("*", "ScriptCreateDialog", true, false):
		var dialog := candidate as ScriptCreateDialog
		var language_menu: OptionButton
		var use_template: CheckBox
		for control in dialog.find_children("*", "OptionButton", true, false):
			var option := control as OptionButton
			if option.item_count > 0 and option.get_item_text(0) == "GDScript":
				language_menu = option
				break
		if language_menu == null:
			continue
		# On a project's first scan, Godot can construct this menu before
		# GDExtension languages register and leave its choices out of date.
		if language_menu.item_count == rust_language_index:
			language_menu.add_item("Rust")
		if rust_language_index >= language_menu.item_count or language_menu.get_item_text(rust_language_index) != "Rust":
			continue
		var checks := dialog.find_children("*", "CheckBox", true, false)
		if not checks.is_empty():
			use_template = checks[0] as CheckBox
		if language_menu == null or use_template == null:
			continue
		var language_callback := _on_attach_language_selected.bind(language_menu, use_template)
		var visibility_callback := _on_attach_dialog_visibility.bind(dialog, language_menu, use_template)
		language_menu.item_selected.connect(language_callback, CONNECT_DEFERRED)
		dialog.visibility_changed.connect(visibility_callback, CONNECT_DEFERRED)
		_script_dialog_hooks.append({
			"dialog": dialog,
			"language": language_menu,
			"language_callback": language_callback,
			"visibility_callback": visibility_callback,
		})


func _on_attach_language_selected(_index: int, language_menu: OptionButton, use_template: CheckBox) -> void:
	_ensure_rust_attach_template(language_menu, use_template)


func _on_attach_dialog_visibility(dialog: ScriptCreateDialog, language_menu: OptionButton, use_template: CheckBox) -> void:
	if dialog.visible:
		_ensure_rust_attach_template(language_menu, use_template)


func _ensure_rust_attach_template(language_menu: OptionButton, use_template: CheckBox) -> void:
	if language_menu.selected < 0 or language_menu.get_item_text(language_menu.selected) != "Rust" or use_template.button_pressed:
		return
	use_template.set_pressed(true)
	use_template.pressed.emit()


func _create_dock() -> void:
	_dock = EditorDock.new()
	_dock.title = "Rust"
	_dock.default_slot = EditorDock.DOCK_SLOT_BOTTOM
	_dock.custom_minimum_size = Vector2(400, 180)
	var content := VBoxContainer.new()
	_dock.add_child(content)
	_status = Label.new()
	content.add_child(_status)
	var toolbar := HBoxContainer.new()
	content.add_child(toolbar)
	var build_button := Button.new()
	build_button.text = "Build Rust"
	build_button.pressed.connect(_queue_build)
	toolbar.add_child(build_button)
	_editor_build_button = Button.new()
	_editor_build_button.text = "Build Editor"
	_editor_build_button.tooltip_text = "Run rust/build_editor.py and stage the Rust language library for this Godot editor"
	_editor_build_button.pressed.connect(_queue_editor_build)
	toolbar.add_child(_editor_build_button)
	var library_button := Button.new()
	library_button.text = "New Library"
	library_button.tooltip_text = "Create and connect a pure Rust Cargo library"
	library_button.pressed.connect(_show_new_pure_library)
	toolbar.add_child(library_button)
	var manage_button := Button.new()
	manage_button.text = "Libraries"
	manage_button.tooltip_text = "Remove project Rust libraries and manage their dependencies"
	manage_button.pressed.connect(_show_library_manager)
	toolbar.add_child(manage_button)
	var sync_button := Button.new()
	sync_button.text = "Sync Libraries"
	sync_button.tooltip_text = "Find project Cargo libraries and add missing Rust path dependencies"
	sync_button.pressed.connect(_sync_project_libraries)
	toolbar.add_child(sync_button)
	var tools_button := MenuButton.new()
	tools_button.text = "Tools"
	toolbar.add_child(tools_button)
	var tools_menu := tools_button.get_popup()
	tools_menu.add_item("New Pure Module...", TOOL_NEW_PURE)
	tools_menu.add_item("New Rust Resource...", TOOL_NEW_RESOURCE)
	tools_menu.add_item("New Rust RefCounted...", TOOL_NEW_REFCOUNTED)
	tools_menu.add_separator()
	tools_menu.add_item("Format Rust", TOOL_FORMAT)
	tools_menu.add_item("Docs at Caret", TOOL_DOCS)
	tools_menu.add_item("Find References", TOOL_REFERENCES)
	tools_menu.add_item("Rename Symbol", TOOL_RENAME)
	tools_menu.add_item("Quick Fix", TOOL_QUICK_FIX)
	tools_menu.add_item("Cancel File Operation", 1001)
	tools_menu.add_separator()
	tools_menu.add_item("Rollback Rust", TOOL_ROLLBACK)
	tools_menu.add_item("Export Rust bundle…", TOOL_EXPORT_BUNDLE)
	tools_menu.id_pressed.connect(_on_rust_tool_selected)
	_restart_button = Button.new()
	_restart_button.text = "Restart editor to load Rust"
	_restart_button.visible = false
	_restart_button.pressed.connect(_restart_editor)
	toolbar.add_child(_restart_button)
	_diagnostics = ItemList.new()
	_diagnostics.name = "Cargo"
	_diagnostics.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_diagnostics.item_activated.connect(_open_diagnostic)
	_analyzer_diagnostics = ItemList.new()
	_analyzer_diagnostics.name = "rust-analyzer"
	_analyzer_diagnostics.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_analyzer_diagnostics.item_activated.connect(_open_analyzer_diagnostic)
	_references = ItemList.new()
	_references.name = "References"
	_references.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_references.item_activated.connect(_open_reference)
	var tabs := TabContainer.new()
	tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	tabs.add_child(_diagnostics)
	tabs.add_child(_analyzer_diagnostics)
	tabs.add_child(_references)
	var native_debugger := preload("res://addons/rust_scripting/native_debugger.gd").new()
	native_debugger.setup(self)
	tabs.add_child(native_debugger)
	content.add_child(tabs)
	_analyzer_status = Label.new()
	_analyzer_status.text = "rust-analyzer has not started"
	content.add_child(_analyzer_status)
	_insight_dialog = AcceptDialog.new()
	_insight_dialog.title = "Rust symbol"
	_insight_dialog.min_size = Vector2i(650, 240)
	_dock.add_child(_insight_dialog)
	_guarded_export=preload("res://addons/rust_scripting/guarded_export.gd").new()
	_guarded_export.setup(self)
	_dock.add_child(_guarded_export)
	_pure_module_dialog = FileDialog.new()
	_pure_module_dialog.access = FileDialog.ACCESS_RESOURCES
	_pure_module_dialog.file_mode = FileDialog.FILE_MODE_SAVE_FILE
	_pure_module_dialog.mode_overrides_title = false
	_pure_module_dialog.title = "Create Pure Rust Module"
	_pure_module_dialog.add_filter("*.rs", "Rust source")
	_pure_module_dialog.file_selected.connect(_create_pure_module)
	_dock.add_child(_pure_module_dialog)
	_pure_library_dialog = ConfirmationDialog.new()
	_pure_library_dialog.title = "Create Pure Rust Library"
	_pure_library_dialog.min_size = Vector2i(460, 160)
	var library_fields := VBoxContainer.new()
	var name_label := Label.new()
	name_label.text = "Crate name"
	library_fields.add_child(name_label)
	_pure_library_name = LineEdit.new()
	_pure_library_name.placeholder_text = "my_rust_lib"
	library_fields.add_child(_pure_library_name)
	var parent_label := Label.new()
	parent_label.text = "Parent folder in project"
	library_fields.add_child(parent_label)
	_pure_library_parent = LineEdit.new()
	_pure_library_parent.placeholder_text = "res://core"
	library_fields.add_child(_pure_library_parent)
	_pure_library_dialog.add_child(library_fields)
	_pure_library_dialog.confirmed.connect(_create_pure_library)
	_dock.add_child(_pure_library_dialog)
	_create_library_manager()
	_file_error_dialog = AcceptDialog.new()
	_file_error_dialog.title = "Pure Rust module"
	_dock.add_child(_file_error_dialog)
	_rename_dialog = ConfirmationDialog.new()
	_rename_dialog.title = "Rename Rust symbol"
	_rename_name = LineEdit.new()
	_rename_name.placeholder_text = "New Rust identifier"
	_rename_dialog.add_child(_rename_name)
	_rename_dialog.confirmed.connect(_preview_rename)
	_dock.add_child(_rename_dialog)
	_rename_preview = ConfirmationDialog.new()
	_rename_preview.title = "Review Rust rename"
	_rename_preview.min_size = Vector2i(700, 280)
	_rename_preview.confirmed.connect(_apply_rename)
	_dock.add_child(_rename_preview)
	_actions_dialog = ConfirmationDialog.new()
	_actions_dialog.title = "Rust code actions"
	_actions_dialog.min_size = Vector2i(600, 300)
	_action_items = ItemList.new()
	_action_items.custom_minimum_size = Vector2(560, 220)
	_actions_dialog.add_child(_action_items)
	_actions_dialog.confirmed.connect(_preview_code_action)
	_dock.add_child(_actions_dialog)
	add_dock(_dock)


func _create_library_manager() -> void:
	_library_manager = AcceptDialog.new()
	_library_manager.title = "Manage Pure Rust Libraries"
	_library_manager.min_size = Vector2i(680, 490)
	var content := VBoxContainer.new()
	_library_manager.add_child(content)
	var select_row := HBoxContainer.new()
	content.add_child(select_row)
	var select_label := Label.new()
	select_label.text = "Library"
	select_row.add_child(select_label)
	_library_picker = OptionButton.new()
	_library_picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_library_picker.fit_to_longest_item = false
	_library_picker.item_selected.connect(_on_library_selected)
	select_row.add_child(_library_picker)
	var refresh_button := Button.new()
	refresh_button.text = "Refresh"
	refresh_button.pressed.connect(_refresh_library_list)
	select_row.add_child(refresh_button)
	_remove_library_button = Button.new()
	_remove_library_button.text = "Remove Selected Library…"
	_remove_library_button.disabled = true
	_remove_library_button.pressed.connect(_confirm_remove_library)
	content.add_child(_remove_library_button)
	var dependencies_label := Label.new()
	dependencies_label.text = "Direct dependencies"
	content.add_child(dependencies_label)
	_library_dependencies = ItemList.new()
	_library_dependencies.custom_minimum_size = Vector2(600, 180)
	_library_dependencies.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_library_dependencies.item_selected.connect(_on_dependency_selected)
	content.add_child(_library_dependencies)
	var add_row := HBoxContainer.new()
	content.add_child(add_row)
	_dependency_spec = LineEdit.new()
	_dependency_spec.placeholder_text = "crate@version or res://path/to/local_crate"
	_dependency_spec.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_row.add_child(_dependency_spec)
	_dependency_kind = OptionButton.new()
	for kind in ["Normal", "Dev", "Build"]:
		_dependency_kind.add_item(kind)
	add_row.add_child(_dependency_kind)
	_dependency_add_button = Button.new()
	_dependency_add_button.text = "Add Dependency"
	_dependency_add_button.disabled = true
	_dependency_add_button.pressed.connect(_add_library_dependency)
	add_row.add_child(_dependency_add_button)
	var features_row := HBoxContainer.new()
	content.add_child(features_row)
	var features_label := Label.new()
	features_label.text = "Features (optional)"
	features_row.add_child(features_label)
	_dependency_features = LineEdit.new()
	_dependency_features.placeholder_text = "derive, std"
	_dependency_features.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	features_row.add_child(_dependency_features)
	_dependency_remove_button = Button.new()
	_dependency_remove_button.text = "Remove Selected Dependency"
	_dependency_remove_button.disabled = true
	_dependency_remove_button.pressed.connect(_remove_library_dependency)
	content.add_child(_dependency_remove_button)
	_library_manager_status = Label.new()
	_library_manager_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(_library_manager_status)
	_dock.add_child(_library_manager)
	_remove_library_dialog = ConfirmationDialog.new()
	_remove_library_dialog.title = "Remove Pure Rust Library"
	_remove_library_dialog.confirmed.connect(_remove_selected_library)
	_dock.add_child(_remove_library_dialog)


func _on_rust_tool_selected(id: int) -> void:
	match id:
		1001:
			if _editor_actions!=null:_editor_actions.cancel_file_operation()
		TOOL_NEW_RESOURCE:
			_show_new_object_script("Resource")
		TOOL_EXPORT_BUNDLE:
			_guarded_export.popup_centered()
		TOOL_NEW_REFCOUNTED:
			_show_new_object_script("RefCounted")
		TOOL_NEW_PURE:
			_show_new_pure_module()
		TOOL_FORMAT:
			_format_current_rust()
		TOOL_DOCS:
			_show_hover()
		TOOL_REFERENCES:
			_show_references()
		TOOL_RENAME:
			_request_rename()
		TOOL_QUICK_FIX:
			_show_code_actions()
		TOOL_ROLLBACK:
			_rollback_library()


func _show_new_pure_module(folder: String = "res://") -> void:
	_new_rust_base = ""
	_pure_module_dialog.title = "Create Pure Rust Module"
	_pure_module_dialog.current_dir = folder
	_pure_module_dialog.current_file = "module.rs"
	_pure_module_dialog.popup_centered_ratio(0.6)


func _show_new_object_script(base: String) -> void:
	_new_rust_base = base
	_pure_module_dialog.title = "Create Rust " + base
	_pure_module_dialog.current_dir = "res://"
	_pure_module_dialog.current_file = base.to_snake_case() + ".rs"
	_pure_module_dialog.popup_centered_ratio(0.6)


func _show_new_pure_library() -> void:
	_pure_library_name.text = ""
	_pure_library_parent.text = "res://core" if DirAccess.dir_exists_absolute(ProjectSettings.globalize_path("res://core")) else "res://"
	_pure_library_dialog.popup_centered()
	_pure_library_name.grab_focus()


func _create_pure_library() -> void:
	var result: Dictionary = PureLibrary.create(_pure_library_name.text, _pure_library_parent.text)
	if result.has("error"):
		_show_file_error(String(result.error))
		return
	var sync_result: Dictionary = LibrarySync.synchronize()
	_request_filesystem_scan()
	if sync_result.has("error"):
		_show_file_error("Created %s, but could not connect it: %s" % [result.path, sync_result.error])
		return
	_restart_analyzer()
	_source_fingerprints.clear()
	_source_signature = _current_signature(true)
	_queue_build()
	_set_status("Created and connected pure Rust library %s. Build queued." % result.path)


func _show_library_manager() -> void:
	_refresh_library_list()
	_library_manager.popup_centered()


func _refresh_library_list(preferred_path: String = "") -> void:
	if preferred_path.is_empty() and _library_picker.selected >= 0 and _library_picker.selected < _managed_libraries.size():
		preferred_path = String(_managed_libraries[_library_picker.selected].path)
	var discovered: Dictionary = LibrarySync.libraries()
	_managed_libraries.clear()
	_library_picker.clear()
	_library_dependencies.clear()
	if discovered.has("error"):
		_library_manager_status.text = String(discovered.error)
		_set_library_manager_busy(_dependency_thread != null)
		return
	for item in discovered.items:
		var index := _library_picker.item_count
		_managed_libraries.append(item)
		_library_picker.add_item("%s — %s" % [item.name, item.path])
		if item.path == preferred_path:
			_library_picker.select(index)
	if _library_picker.selected < 0 and not _managed_libraries.is_empty():
		_library_picker.select(0)
	if _managed_libraries.is_empty():
		_library_manager_status.text = "No project Cargo libraries found. Use New Library to create one."
	else:
		_refresh_library_dependencies()
	_set_library_manager_busy(_dependency_thread != null)


func _selected_library() -> Dictionary:
	var index := _library_picker.selected
	return _managed_libraries[index] if index >= 0 and index < _managed_libraries.size() else {}


func _on_library_selected(_index: int) -> void:
	_refresh_library_dependencies()


func _refresh_library_dependencies() -> void:
	_library_dependencies.clear()
	var selected := _selected_library()
	if selected.is_empty():
		_dependency_remove_button.disabled = true
		return
	var output: Array = []
	var manifest := ProjectSettings.globalize_path(String(selected.path).path_join("Cargo.toml"))
	var status := OS.execute(_cargo_path(), PackedStringArray(["read-manifest", "--manifest-path", manifest]), output, false)
	if status != 0:
		_library_manager_status.text = "Could not read this library's Cargo manifest."
		return
	var metadata = JSON.parse_string("\n".join(output))
	if not metadata is Dictionary:
		_library_manager_status.text = "Cargo returned invalid library metadata."
		return
	for dependency in metadata.get("dependencies", []):
		var alias_value: Variant = dependency.get("rename")
		var key := String(alias_value) if alias_value != null else String(dependency.get("name", ""))
		var kind_value: Variant = dependency.get("kind")
		var kind := String(kind_value) if kind_value != null else "normal"
		var target_value: Variant = dependency.get("target")
		var target := String(target_value) if target_value != null else ""
		var label := "%s  %s" % [key, String(dependency.get("req", ""))]
		if kind != "normal":
			label += "  (%s)" % kind
		if not target.is_empty():
			label += "  [%s]" % target
		var index := _library_dependencies.add_item(label)
		_library_dependencies.set_item_metadata(index, {"name": key, "kind": kind, "target": target})
	_library_manager_status.text = "%d direct dependencies in %s." % [_library_dependencies.item_count, selected.name]
	_dependency_remove_button.disabled = true


func _on_dependency_selected(_index: int) -> void:
	_dependency_remove_button.disabled = _dependency_thread != null


func _set_library_manager_busy(busy: bool) -> void:
	var selected := not _selected_library().is_empty()
	_library_picker.disabled = busy or not selected
	_dependency_add_button.disabled = busy or not selected
	_dependency_remove_button.disabled = busy or not selected or _library_dependencies.get_selected_items().is_empty()
	_remove_library_button.disabled = busy or not selected


func _add_library_dependency() -> void:
	var selected := _selected_library()
	if selected.is_empty() or _dependency_thread != null:
		return
	var spec := _dependency_spec.text.strip_edges()
	if spec.is_empty() or spec.begins_with("-") or spec.contains(" ") or spec.contains("\n"):
		_show_file_error("Enter a crate name, crate@version, or res:// path.")
		return
	var arguments := PackedStringArray(["add", "--manifest-path", ProjectSettings.globalize_path(String(selected.path).path_join("Cargo.toml"))])
	if spec.begins_with("res://"):
		if spec.contains("..") or not FileAccess.file_exists(spec.path_join("Cargo.toml")):
			_show_file_error("Choose a local crate folder inside the project with a Cargo.toml.")
			return
		arguments.append_array(PackedStringArray(["--path", ProjectSettings.globalize_path(spec)]))
	else:
		arguments.append(spec)
	match _dependency_kind.selected:
		1: arguments.append("--dev")
		2: arguments.append("--build")
	var features := _dependency_features.text.strip_edges()
	if not features.is_empty():
		arguments.append_array(PackedStringArray(["--features", features]))
	_start_dependency_command(arguments, "Add %s to %s" % [spec, selected.name], String(selected.path))


func _remove_library_dependency() -> void:
	var selected := _selected_library()
	var selected_items := _library_dependencies.get_selected_items()
	if selected.is_empty() or selected_items.is_empty() or _dependency_thread != null:
		return
	var dependency: Dictionary = _library_dependencies.get_item_metadata(selected_items[0])
	var arguments := PackedStringArray(["rm", String(dependency.name), "--manifest-path", ProjectSettings.globalize_path(String(selected.path).path_join("Cargo.toml"))])
	match String(dependency.kind):
		"dev": arguments.append("--dev")
		"build": arguments.append("--build")
	if not String(dependency.target).is_empty():
		arguments.append_array(PackedStringArray(["--target", String(dependency.target)]))
	_start_dependency_command(arguments, "Remove %s from %s" % [dependency.name, selected.name], String(selected.path))


func _start_dependency_command(arguments: PackedStringArray, description: String, path: String) -> void:
	_dependency_task = {"description": description, "path": path}
	_dependency_thread = Thread.new()
	var error := _dependency_thread.start(_run_cargo.bind(_cargo_path(), arguments))
	if error != OK:
		_dependency_thread = null
		_show_file_error("Could not start Cargo: " + error_string(error))
		return
	_library_manager_status.text = description + "…"
	_set_library_manager_busy(true)


func _finish_dependency_command(result: Dictionary) -> void:
	var task := _dependency_task
	_dependency_task = {}
	if int(result.status) != 0:
		var message := "%s failed: %s" % [task.description, _plain_output(String(result.output))]
		_library_manager_status.text = message
		_show_file_error(message)
		_set_library_manager_busy(false)
		return
	_refresh_library_list(String(task.path))
	_dependency_spec.clear()
	_dependency_features.clear()
	_request_filesystem_scan()
	_restart_analyzer()
	_source_fingerprints.clear()
	_source_signature = _current_signature(true)
	_queue_build()
	_library_manager_status.text = task.description + ". Build queued."


func _confirm_remove_library() -> void:
	var selected := _selected_library()
	if selected.is_empty() or _dependency_thread != null:
		return
	_remove_library_dialog.dialog_text = "Remove %s (%s) from the project and disconnect it from the Rust bridge? Its files will be moved to a sibling archive folder for recovery.\n\nOther crates that use it may need their dependencies updated." % [selected.name, selected.path]
	_remove_library_dialog.popup_centered()


func _remove_selected_library() -> void:
	var selected := _selected_library()
	if selected.is_empty() or _dependency_thread != null:
		return
	if _build_thread != null and _build_thread.is_alive():
		_show_file_error("Wait for the current Rust build to finish before removing a library.")
		return
	var result: Dictionary = PureLibrary.remove(String(selected.name), String(selected.path))
	if result.has("error"):
		_show_file_error(String(result.error))
		return
	_refresh_library_list()
	_request_filesystem_scan()
	_restart_analyzer()
	_source_fingerprints.clear()
	_source_signature = _current_signature(true)
	_queue_build()
	_library_manager_status.text = "Removed %s. Archived at %s. Build queued." % [selected.name, result.archive]


func _register_pure_rust_text_files() -> void:
	var settings := get_editor_interface().get_editor_settings()
	if not settings.has_setting(TEXTFILE_EXTENSIONS_SETTING):
		return
	var extensions := String(settings.get_setting(TEXTFILE_EXTENSIONS_SETTING)).split(",", false)
	if not extensions.has("rs"):
		extensions.append("rs")
		settings.set_setting(TEXTFILE_EXTENSIONS_SETTING, ",".join(extensions))


func _refresh_pure_file_types() -> void:
	if _pure_file_types_checked:
		return
	var filesystem := get_editor_interface().get_resource_filesystem()
	if filesystem.is_scanning():
		return
	var root := filesystem.get_filesystem()
	if root == null or (root.get_file_count() == 0 and root.get_subdir_count() == 0):
		return
	_pure_file_types_checked = true
	_refresh_pure_file_types_in(root, filesystem)


func _refresh_pure_file_types_in(directory: EditorFileSystemDirectory, filesystem: EditorFileSystem) -> void:
	for index in range(directory.get_file_count()):
		var path := directory.get_file_path(index)
		if path.ends_with(".rs") and directory.get_file_type(index) == &"":
			filesystem.update_file(path)
	for index in range(directory.get_subdir_count()):
		_refresh_pure_file_types_in(directory.get_subdir(index), filesystem)


func _refresh_rust_file_icons() -> void:
	# The FileSystem dock only exposes icons by resource type. Both kinds of Rust
	# source have the same extension, so choose their visible icons by the marker.
	if not is_instance_valid(_filesystem_tree) or not is_instance_valid(_filesystem_list):
		var file_dock := get_editor_interface().get_file_system_dock()
		var trees := file_dock.find_children("*", "Tree", true, false)
		var lists := file_dock.find_children("*", "ItemList", true, false)
		if trees.is_empty() or lists.is_empty():
			return
		_filesystem_tree = trees[0] as Tree
		_filesystem_list = lists[0] as ItemList
	_refresh_rust_tree_icons(_filesystem_tree.get_root())
	for index in range(_filesystem_list.item_count):
		var path: Variant = _filesystem_list.get_item_metadata(index)
		if path is String and path.begins_with("res://") and path.ends_with(".rs"):
			var icon := _rust_file_icon(path)
			if _filesystem_list.icon_mode == ItemList.ICON_MODE_TOP:
				if _filesystem_list.get_item_tag_icon(index) != icon:
					_filesystem_list.set_item_tag_icon(index, icon)
			elif _filesystem_list.get_item_icon(index) != icon:
				_filesystem_list.set_item_icon(index, icon)


func _refresh_rust_script_editor_icons() -> void:
	# Godot's script list uses the edited resource path as each item's tooltip.
	# Its numeric metadata is a tab index, and the list may be sorted or filtered.
	var script_editor := get_editor_interface().get_script_editor()
	for list in script_editor.find_children("*", "ItemList", true, false):
		var item_list := list as ItemList
		for index in range(item_list.item_count):
			var path: String = item_list.get_item_tooltip(index)
			if path.begins_with("res://") and path.ends_with(".rs"):
				var icon := _rust_file_icon(path)
				if item_list.get_item_icon(index) != icon:
					item_list.set_item_icon(index, icon)


func _refresh_rust_tree_icons(item: TreeItem) -> void:
	while item != null:
		var path: Variant = item.get_metadata(0)
		if path is String and path.begins_with("res://") and path.ends_with(".rs"):
			var icon := _rust_file_icon(path)
			if item.get_icon(0) != icon:
				item.set_icon(0, icon)
		_refresh_rust_tree_icons(item.get_first_child())
		item = item.get_next()


func _rust_file_icon(path: String) -> Texture2D:
	var modified := FileAccess.get_modified_time(path)
	var cached: Dictionary = _rust_icon_cache.get(path, {})
	var now := Time.get_ticks_msec()
	if cached.get("modified", -1) == modified and now - int(cached.get("checked_at", 0)) < 15000:
		return cached.icon
	var source := FileAccess.open(path, FileAccess.READ)
	var icon := _godot_rust_icon if source != null and source.get_line().strip_edges() == "// godot-rust-script" else _pure_rust_icon
	_rust_icon_cache[path] = {"modified": modified, "checked_at": now, "icon": icon}
	return icon


func _read_svg_icon(path: String) -> Texture2D:
	# A newly installed plugin can load before Godot imports its SVG resources.
	var image := Image.new()
	if image.load_svg_from_buffer(FileAccess.get_file_as_bytes(path)) != OK:
		return null
	var stock := get_editor_interface().get_base_control().get_theme_icon("Script", "EditorIcons")
	if stock != null:
		image.resize(stock.get_width(), stock.get_height(), Image.INTERPOLATE_LANCZOS)
	return ImageTexture.create_from_image(image)


func _show_new_pure_module_from_filesystem(paths: Array) -> void:
	var folder := "res://"
	if not paths.is_empty() and str(paths[0]).begins_with("res://"):
		folder = str(paths[0])
	_show_new_pure_module(folder)


func _create_pure_module(path: String) -> void:
	if not path.begins_with("res://") or not path.ends_with(".rs") or path.contains(".."):
		_show_file_error("Choose a .rs path inside the Godot project.")
		return
	if path.begins_with(RUST_ROOT.path_join("src/bridge/scripts") + "/"):
		_show_file_error("Choose a path outside the generated bridge scripts directory.")
		return
	if FileAccess.file_exists(path):
		_show_file_error("The Rust file already exists: " + path)
		return
	var template := PURE_MODULE_TEMPLATE if _new_rust_base.is_empty() else "res://addons/rust_scripting/templates/godot_%s.rs.template" % _new_rust_base.to_lower()
	if not FileAccess.file_exists(template):
		_show_file_error("The pure Rust template is missing from the add-on.")
		return
	var source := FileAccess.get_file_as_string(template).replace("{{INHERITANCE}}", "// godot-rust-base: " + _new_rust_base)
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		_show_file_error("Could not create %s (Godot error %d)." % [path, FileAccess.get_open_error()])
		return
	file.store_string(source)
	file.flush()
	file = null
	_request_filesystem_scan()
	_set_status("Created pure Rust module: %s. Add it to Cargo to compile it." % path if _new_rust_base.is_empty() else "Created Rust %s script: %s. Build Rust to compile it." % [_new_rust_base, path])


func _show_file_error(message: String) -> void:
	_set_status(message)
	_file_error_dialog.dialog_text = message
	_file_error_dialog.popup_centered()


func _save_external_data() -> void:
	_queue_build()


func _build() -> bool:
	return _run_build_now()


func _process(delta: float) -> void:
	_completion_elapsed += delta
	if _completion_elapsed >= 0.1:
		_completion_elapsed = 0.0
		_refresh_analyzer_completion()
	if _source_inventory_dirty and Time.get_ticks_msec() - _source_inventory_changed_at >= SOURCE_EVENT_DEBOUNCE_MS:
		_refresh_source_event()
	if _source_event_audit_remaining > 0 and not _source_inventory_dirty:
		_audit_source_event()
	_scan_elapsed += delta
	_icon_elapsed += delta
	if _scan_elapsed >= 1.0:
		_scan_elapsed = 0.0
		_check_sources()
		_refresh_current_markers()
		_refresh_analyzer()
	if _icon_elapsed >= 2.0:
		_icon_elapsed = 0.0
		_refresh_rust_file_icons()
		_refresh_rust_script_editor_icons()
	if _build_thread != null:
		if _build_thread.is_alive():
			return
		var result: Dictionary = _build_thread.wait_to_finish()
		_build_thread = null
		if _active_build_kind == "editor":
			_apply_editor_build_result(result)
		else:
			_apply_result(result, _running_signature)
		_active_build_kind = ""
	if _dependency_thread != null:
		if _dependency_thread.is_alive():
			return
		var dependency_result: Dictionary = _dependency_thread.wait_to_finish()
		_dependency_thread = null
		_finish_dependency_command(dependency_result)
	if _editor_build_pending:
		_start_editor_build()
	elif _build_pending and Time.get_ticks_msec() - _build_queued_at >= 400:
		_start_background_build()


func _start_background_build() -> void:
	_build_pending = false
	_running_signature = _current_signature(true)
	_set_status("Building Rust scripts…")
	_build_thread = Thread.new()
	_active_build_kind = "scripts"
	var error := _build_thread.start(_run_cargo.bind(_cargo_path(), _cargo_arguments()))
	if error != OK:
		_build_thread = null
		_active_build_kind = ""
		_set_status("Could not start the Rust build thread.")
		push_error("Could not start the Rust build thread: %s" % error_string(error))


func _queue_editor_build() -> void:
	_editor_build_pending = true
	_build_pending = false
	_bootstrap_build = false
	_set_status("Rust editor build queued…")


func _start_editor_build() -> void:
	_editor_build_pending = false
	_editor_build_button.disabled = true
	_diagnostics.clear()
	_set_status("Building the Rust editor integration…")
	_build_thread = Thread.new()
	_active_build_kind = "editor"
	var script_path := ProjectSettings.globalize_path(RUST_ROOT.path_join("build_editor.py"))
	var error := _build_thread.start(_run_editor_builder.bind(script_path))
	if error != OK:
		_build_thread = null
		_active_build_kind = ""
		_editor_build_button.disabled = false
		_set_status("Could not start the Rust editor build thread.")
		push_error("Could not start the Rust editor build thread: %s" % error_string(error))


func _editor_builder_command(script_path: String, extra_arguments: PackedStringArray = PackedStringArray()) -> Dictionary:
	if not FileAccess.file_exists(script_path):
		return {"status": 1, "output": "Missing Rust editor build helper: " + script_path}
	var executable := "py" if OS.get_name() == "Windows" else "python3"
	var arguments := PackedStringArray([script_path])
	if _needs_steam_host_toolchain():
		var host_libraries := "/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu"
		var existing_libraries := OS.get_environment("LD_LIBRARY_PATH")
		if not existing_libraries.is_empty():
			host_libraries += ":" + existing_libraries
		var rust_flags := OS.get_environment("RUSTFLAGS")
		if script_path.get_file() == "build_editor.py":
			rust_flags += " -Clinker=/run/host/usr/bin/gcc -Clink-arg=--sysroot=/run/host"
		arguments = PackedStringArray([
			"PATH=" + OS.get_environment("HOME").path_join(".cargo/bin") + ":/run/host/usr/bin:" + OS.get_environment("PATH"),
			"LD_LIBRARY_PATH=" + host_libraries,
			"RUSTFLAGS=" + rust_flags.strip_edges(),
			"/run/host/usr/bin/python3",
			script_path,
		])
		executable = "/usr/bin/env"
	if script_path.get_file() == "build_editor.py":
		arguments.append_array(PackedStringArray(["--godot", OS.get_executable_path(), "--activate"]))
	arguments.append_array(extra_arguments)
	return {"executable":executable,"arguments":arguments}


func _run_editor_builder(script_path: String, extra_arguments: PackedStringArray = PackedStringArray()) -> Dictionary:
	var command := _editor_builder_command(script_path,extra_arguments)
	if not command.has("executable"):return command
	var output: Array = []
	var status := OS.execute(command.executable,command.arguments,output,true)
	return {"status":status,"output":"\n".join(output)}


func _apply_editor_build_result(result: Dictionary) -> bool:
	_editor_build_button.disabled = false
	var lines := String(result.output).split("\n", false)
	for index in range(maxi(0, lines.size() - 100), lines.size()):
		var line := lines[index].strip_edges()
		if not line.is_empty():
			_add_plain_message(line.left(500))
	if result.status != 0:
		var message := "Rust editor build failed: %s" % _plain_output(result.output)
		_set_status(message)
		push_error(message)
		return false
	var extension_error := _activate_extension()
	if extension_error != OK:
		var extension_message := "Rust editor library built, but its descriptor could not be installed: %s" % error_string(extension_error)
		_set_status(extension_message)
		push_error(extension_message)
		return false
	_source_signature = _current_signature(true)
	_restart_button.visible = _analyzer_language == null or _library_hash() != _loaded_library_hash
	if _restart_button.visible:
		_set_status("Rust editor integration built. Restart the editor to enable the Rust language.")
	else:
		_set_status("Rust editor integration is current.")
	return true


func _run_cargo(cargo_path: String, arguments: PackedStringArray) -> Dictionary:
	if not arguments.is_empty() and arguments[0] == "build":
		var helper := ProjectSettings.globalize_path(RUST_ROOT.path_join("build_editor.py"))
		var result := _run_editor_builder(helper, PackedStringArray(["--json", "--cargo", cargo_path]))
		result.stage_complete = result.status == 0
		return result
	return _run_cargo_command(cargo_path, arguments)


func _run_cargo_command(cargo_path: String, arguments: PackedStringArray) -> Dictionary:
	var output: Array = []
	var executable := cargo_path
	var command_arguments := arguments
	# Steam's Linux container exposes the host toolchain under /run/host but has no cc.
	if _needs_steam_host_toolchain():
		var host_libraries := "/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu"
		var existing_libraries := OS.get_environment("LD_LIBRARY_PATH")
		if not existing_libraries.is_empty():
			host_libraries += ":" + existing_libraries
		var rust_flags := OS.get_environment("RUSTFLAGS")
		rust_flags += " -Clinker=/run/host/usr/bin/gcc -Clink-arg=--sysroot=/run/host"
		command_arguments = PackedStringArray([
			"PATH=" + OS.get_environment("HOME").path_join(".cargo/bin") + ":/run/host/usr/bin:" + OS.get_environment("PATH"),
			"LD_LIBRARY_PATH=" + host_libraries,
			"RUSTFLAGS=" + rust_flags.strip_edges(),
			cargo_path,
		])
		command_arguments.append_array(arguments)
		executable = "/usr/bin/env"
	if not arguments.is_empty() and arguments[0] == "build" and not arguments.has("--offline"):
		var offline_arguments := command_arguments.duplicate()
		offline_arguments.append("--offline")
		var offline_status := OS.execute(executable, offline_arguments, output, true)
		var offline_output := "\n".join(output)
		if offline_status == 0 or not _cargo_offline_cache_missing(offline_output):
			return {"status": offline_status, "output": offline_output}
		output.clear()
		var online_status := OS.execute(executable, command_arguments, output, true)
		return {"status": online_status, "output": "Cargo cache incomplete; retried with network.\n" + "\n".join(output)}
	var status := OS.execute(executable, command_arguments, output, true)
	return {"status": status, "output": "\n".join(output)}


func _cargo_offline_cache_missing(output: String) -> bool:
	var message := output.to_lower()
	return message.contains("no matching package named") \
		or message.contains("attempting to make an http request, but --offline was specified") \
		or (message.contains("failed to download") and message.contains("offline"))


func _needs_steam_host_toolchain() -> bool:
	return OS.get_name() == "Linux" \
		and not FileAccess.file_exists("/usr/bin/cc") \
		and FileAccess.file_exists("/run/host/usr/bin/gcc") \
		and DirAccess.dir_exists_absolute("/run/host/usr/lib/x86_64-linux-gnu")


func _run_build_now() -> bool:
	if _build_thread != null:
		var previous: Dictionary = _build_thread.wait_to_finish()
		_build_thread = null
		if _active_build_kind == "editor":
			_apply_editor_build_result(previous)
		else:
			_apply_result(previous, _running_signature)
		_active_build_kind = ""
	_build_pending = false
	var signature := _current_signature(true)
	_set_status("Building Rust scripts…")
	var result := _run_cargo(_cargo_path(), _cargo_arguments())
	return _apply_result(result, signature)


func _apply_result(result: Dictionary, signature: String) -> bool:
	var errors := 0
	var warnings := 0
	var first_error := ""
	_clear_markers()
	_annotations.clear()
	_embedded_annotation_sources = null
	_annotations_revision += 1
	_diagnostics.clear()
	for line in String(result.output).split("\n", false):
		if not line.begins_with("{"):
			continue
		var message = JSON.parse_string(line)
		if not message is Dictionary:
			continue
		if message.get("reason") != "compiler-message":
			continue
		var diagnostic: Dictionary = message.get("message", {})
		var level := String(diagnostic.get("level", ""))
		if level == "error":
			errors += 1
			if first_error.is_empty():
				first_error = String(diagnostic.get("message", ""))
		elif level == "warning":
			warnings += 1
		else:
			continue
		_add_diagnostic(diagnostic, level)
	var sources_changed := signature != _current_signature(true)
	if sources_changed:
		_annotations.clear()
		_embedded_annotation_sources = null
		_queue_build()
	_refresh_current_markers()
	var invalid_path := RUST_ROOT.path_join("invalid_scripts.json")
	if errors == 0 and FileAccess.file_exists(invalid_path):
		var invalid = JSON.parse_string(FileAccess.get_file_as_string(invalid_path))
		if invalid is Array and not invalid.is_empty():
			for item in invalid:
				_add_diagnostic({
					"level": "error",
					"message": "Rust syntax: " + String(item.get("message", "invalid source")),
					"spans": [{"file_name": String(item.get("path", "")), "line_start": int(item.get("line", 1)), "column_start": int(item.get("column", 1)), "is_primary": true}]
				}, "error")
			_set_status("Rust scripts contain %d syntax error(s). Open the Cargo tab." % invalid.size())
			push_error("Rust build blocked by invalid script syntax. Open the Rust dock for diagnostics.")
			return false
	if result.status != 0:
		_restart_button.visible = false
		if errors == 0:
			first_error = _plain_output(result.output)
			_add_plain_message("Cargo failed (exit %d). %s" % [result.status, first_error])
		_set_status("Build failed: %d error(s), %d warning(s)." % [errors, warnings])
		push_error("Rust build failed: %s (Cargo exit %d). See the Rust dock for details." % [first_error, result.status])
		return false
	_rollback_ready = false
	if not result.get("stage_complete", false):
		_set_status("Rust build did not complete validated staging; previous library preserved.")
		return false
	_restart_button.visible = _library_hash() != _loaded_library_hash or _analyzer_language == null
	var new_map_hash := _current_script_map_hash()
	if new_map_hash != _script_map_hash:
		_script_map_hash = new_map_hash
		_restart_analyzer()
		_analyzer_render_key = ""
	if sources_changed:
		_queue_build()
		_set_status("Sources changed during build; building again…")
	elif _bootstrap_build:
		_bootstrap_build = false
		_set_status("Rust editor integration built. Restarting the editor to load it…")
		call_deferred("_restart_after_bootstrap")
	elif _restart_button.visible:
		_set_status("Build passed: %d warning(s). Restart editor to load new Rust code." % warnings)
	else:
		_set_status("Build passed: %d warning(s). Rust library is current." % warnings)
	return true


func _restart_after_bootstrap() -> void:
	if DisplayServer.get_name() == "headless":
		_restart_button.visible = true
		_set_status("Rust editor integration built. Restart the editor to load the language.")
		return
	get_editor_interface().restart_editor(true)


func _add_diagnostic(diagnostic: Dictionary, level: String) -> void:
	var location := {"path": "", "line": 0, "column": 0}
	for span in diagnostic.get("spans", []):
		if span is Dictionary and span.get("is_primary", false):
			location = _location_from_span(span)
			break
	var code = diagnostic.get("code")
	var code_text := ""
	if code is Dictionary and not String(code.get("code", "")).is_empty():
		code_text = " [%s]" % code.code
	var place := String(location.path)
	if location.line > 0:
		place += ":%d:%d" % [location.line, location.column]
	var label := "%s%s %s" % [level.to_upper(), code_text, diagnostic.get("message", "")]
	if not place.is_empty():
		label = "%s — %s" % [place, label]
	var index := _diagnostics.add_item(label)
	_diagnostics.set_item_metadata(index, location)
	_diagnostics.set_item_tooltip(index, String(diagnostic.get("rendered", label)))
	if level == "error":
		_diagnostics.set_item_custom_fg_color(index, Color(1.0, 0.45, 0.4))
	var path := String(location.path)
	if location.line > 0:
		if not _annotations.has(path):
			var source: Variant
			if path.ends_with(".rs") and FileAccess.file_exists(path):
				source = FileAccess.get_file_as_string(path)
			else:
				if _embedded_annotation_sources == null:
					var file := FileAccess.open("res://.godot/rust_scripting/embedded_sources.json",FileAccess.READ)
					var parsed = JSON.parse_string(file.get_as_text()) if file != null and file.get_length() <= 32 * 1024 * 1024 else null
					_embedded_annotation_sources = parsed if parsed is Dictionary else {}
				source = _embedded_annotation_sources.get(path)
			if source is String:
				_annotations[path] = {"source":source,"items":[]}
		if _annotations.has(path):
			var items: Array = _annotations[path].items
			items.append({"line":location.line,"level":level,"dock_index":index})


func _on_editor_script_changed(_script: Script) -> void:
	call_deferred("_refresh_current_markers")
	call_deferred("_refresh_analyzer")
	call_deferred("_refresh_rust_script_editor_icons")


func _is_rust_source(script: Script) -> bool:
	return script != null and script.is_class("RustScript")


func _load_rust_script(path: String) -> Script:
	if not preload("res://addons/rust_scripting/rust_workspace_edit.gd").safe_target(path):
		return null
	var container := path.get_slice("::",0)
	if not FileAccess.file_exists(container):
		return null
	# Native subresource paths address the resource cache. Load and retain the
	# owning container before resolving a closed embedded script's identity.
	var resource = load(container)
	if container != path and not ResourceLoader.has_cached(path):
		return null
	var script = resource if container == path else load(path)
	return script as Script if script is Script and _is_rust_source(script) else null


func _find_rust_language() -> Object:
	for index in range(Engine.get_script_language_count()):
		var language := Engine.get_script_language(index)
		if language != null and language.has_method("analyzer_sync"):
			return language
	return null


func _restart_analyzer() -> void:
	if _editor_actions != null:
		_editor_actions.cancel()
	_action_open_signature = 0
	_synced_buffers.clear()
	if _analyzer_language != null:
		_analyzer_language.call("analyzer_restart")


# LSP reader threads only publish Rust data. Godot UI work stays here.
func _refresh_analyzer_completion() -> void:
	if _editor_actions != null:
		_editor_actions.tick()
	if _analyzer_language == null or not _analyzer_language.has_method("analyzer_completion_update"):
		return
	var script_editor := get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	var editor := script_editor.get_current_editor()
	if not _is_rust_source(script) or editor == null:
		return
	var code_edit := editor.get_base_editor() as CodeEdit
	if code_edit == null or not code_edit.has_focus():
		return
	var lines := code_edit.text.split("\n")
	var line := code_edit.get_caret_line()
	lines[line] = lines[line].insert(code_edit.get_caret_column(), String.chr(0xffff))
	var code := "\n".join(lines)
	if _analyzer_language.call("analyzer_completion_update", script.resource_path, code):
		code_edit.request_code_completion(true)


func _refresh_analyzer() -> void:
	if _analyzer_language == null:
		_analyzer_language = _find_rust_language()
	if _analyzer_language == null:
		return
	_sync_open_rust_buffers()
	var script_editor := get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	var editor := script_editor.get_current_editor()
	var code_edit: CodeEdit = editor.get_base_editor() as CodeEdit if editor != null else null
	var path := String(script.resource_path) if script != null else ""
	if not _is_rust_source(script) or code_edit == null:
		_clear_analyzer_marks()
		_restore_highlighter()
		_analyzer_diagnostics.clear()
		_analyzer_render_key = ""
		return
	_ensure_rust_highlighter(code_edit)
	_analyzer_status.text = _analyzer_language.call("analyzer_status")
	var tokens: Array = _analyzer_language.call("analyzer_semantic_tokens", path, code_edit.text) if _analyzer_language.has_method("analyzer_semantic_tokens") else []
	if code_edit.syntax_highlighter is RustSyntaxHighlighter:
		code_edit.syntax_highlighter.set_semantic_tokens(tokens, code_edit.text)
	var items: Array = _analyzer_language.call("analyzer_diagnostics", path, code_edit.text)
	var render_key := "%s|%s|%s" % [path, hash(code_edit.text), str(items)]
	if _analyzer_marked_edit == code_edit and _analyzer_render_key == render_key:
		return
	_clear_analyzer_marks()
	_analyzer_render_key = render_key
	_analyzer_diagnostics.clear()
	if items.is_empty():
		return
	_analyzer_marked_edit = code_edit
	_analyzer_gutter = _get_or_add_rust_gutter(code_edit, ANALYZER_GUTTER)
	code_edit.set_gutter_name(_analyzer_gutter, ANALYZER_GUTTER)
	code_edit.set_gutter_type(_analyzer_gutter, TextEdit.GUTTER_TYPE_STRING)
	code_edit.set_gutter_width(_analyzer_gutter, roundi(16 * get_editor_interface().get_editor_scale()))
	code_edit.set_gutter_draw(_analyzer_gutter, true)
	code_edit.gutter_clicked.connect(_on_analyzer_gutter_clicked)
	var marked_lines := {}
	for item in items:
		var level := "ERROR" if int(item.severity) == 1 else "WARNING" if int(item.severity) == 2 else "INFO"
		var location := {"path": path, "line": int(item.line), "column": int(item.column)}
		var index := _analyzer_diagnostics.add_item("%s:%d:%d — %s: %s" % [path, item.line, item.column, level, item.message])
		_analyzer_diagnostics.set_item_metadata(index, location)
		_analyzer_diagnostics.set_item_tooltip(index, String(item.message))
		if level == "ERROR":
			_analyzer_diagnostics.set_item_custom_fg_color(index, Color(1.0, 0.45, 0.4))
		var line := int(item.line) - 1
		if line < 0 or line >= code_edit.get_line_count() or marked_lines.has(line):
			continue
		marked_lines[line] = true
		code_edit.set_line_gutter_text(line, _analyzer_gutter, "●")
		code_edit.set_line_gutter_item_color(line, _analyzer_gutter, Color(1.0, 0.35, 0.3) if level == "ERROR" else Color(1.0, 0.72, 0.22))
		code_edit.set_line_gutter_metadata(line, _analyzer_gutter, index)
		code_edit.set_line_gutter_clickable(line, _analyzer_gutter, true)


func _sync_open_rust_buffers() -> void:
	var documents: Dictionary = _editor_actions.documents()
	if not _editor_actions.documents_available:
		return
	var open_paths := {}
	var open_sources := {}
	for path in documents:
		var code_edit: CodeEdit = documents[path].editor
		open_paths[path] = true
		var source := code_edit.text
		open_sources[path] = source
		var fingerprint := [code_edit.get_instance_id(), source.length(), hash(source)]
		if _synced_buffers.get(path, []) != fingerprint:
			var accepted: Variant = _analyzer_language.call("analyzer_sync", path, source)
			# Older editor binaries return null; a full new queue returns false.
			if typeof(accepted) != TYPE_BOOL or accepted:
				_synced_buffers[path] = fingerprint
	for path in _synced_buffers.keys():
		if not open_paths.has(path):
			_synced_buffers.erase(path)

	var signature := hash(_synced_buffers)
	if signature != _action_open_signature and _analyzer_language.has_method("analyzer_open_buffers"):
		_action_open_signature = signature
		_analyzer_language.call("analyzer_open_buffers", JSON.stringify(open_sources))


func _clear_analyzer_marks() -> void:
	if is_instance_valid(_analyzer_marked_edit) and _analyzer_gutter >= 0:
		if _analyzer_marked_edit.gutter_clicked.is_connected(_on_analyzer_gutter_clicked):
			_analyzer_marked_edit.gutter_clicked.disconnect(_on_analyzer_gutter_clicked)
		_hide_rust_gutter(_analyzer_marked_edit, ANALYZER_GUTTER)
	_analyzer_marked_edit = null
	_analyzer_gutter = -1
	_analyzer_render_key = ""


func _get_or_add_rust_gutter(code_edit: CodeEdit, name: String) -> int:
	var first := -1
	for index in range(code_edit.get_gutter_count()):
		if code_edit.get_gutter_name(index) == name:
			if first < 0:
				first = index
			else:
				code_edit.set_gutter_draw(index, false)
				code_edit.set_gutter_width(index, 0)
	if first >= 0:
		return first
	code_edit.add_gutter(-1)
	return code_edit.get_gutter_count() - 1


func _hide_rust_gutter(code_edit: CodeEdit, name: String) -> void:
	# Godot 4.7.2 can reject remove_gutter() when a short file has fewer
	# lines than the gutter index. Reuse this gutter when diagnostics return.
	for index in range(code_edit.get_gutter_count()):
		if code_edit.get_gutter_name(index) != name:
			continue
		for line in range(code_edit.get_line_count()):
			code_edit.set_line_gutter_text(line, index, "")
			code_edit.set_line_gutter_metadata(line, index, null)
			code_edit.set_line_gutter_clickable(line, index, false)
		code_edit.set_gutter_draw(index, false)
		code_edit.set_gutter_width(index, 0)


func _on_analyzer_gutter_clicked(line: int, gutter: int) -> void:
	if gutter != _analyzer_gutter or not is_instance_valid(_analyzer_marked_edit):
		return
	var metadata = _analyzer_marked_edit.get_line_gutter_metadata(line, gutter)
	if metadata is int and metadata >= 0 and metadata < _analyzer_diagnostics.item_count:
		_dock.open()
		_analyzer_diagnostics.select(metadata)
		_analyzer_diagnostics.ensure_current_is_visible()
		_insight_dialog.title = "Rust diagnostic"
		_insight_dialog.dialog_text = _analyzer_diagnostics.get_item_text(metadata)
		_insight_dialog.popup_centered()


func _open_analyzer_diagnostic(index: int) -> void:
	var location: Dictionary = _analyzer_diagnostics.get_item_metadata(index)
	_editor_actions.open_location({"path":location.path,"line":int(location.line)-1,"column":int(location.column)-1})


func _rust_cursor_context() -> Dictionary:
	var script_editor := get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	var editor := script_editor.get_current_editor()
	var code_edit: CodeEdit = editor.get_base_editor() as CodeEdit if editor != null else null
	if not _is_rust_source(script) or code_edit == null or _analyzer_language == null:
		_set_status("Open a Rust script to use rust-analyzer.")
		return {}
	var lines := code_edit.text.split("\n")
	var line := code_edit.get_caret_line()
	var column := code_edit.get_caret_column()
	var offset := 0
	for index in range(line):
		offset += lines[index].length() + 1
	offset += column
	var source := code_edit.text
	var marked := source.substr(0, offset) + "\uffff" + source.substr(offset)
	return {"path": String(script.resource_path), "code": marked, "edit": code_edit}


func _show_hover() -> void:
	_editor_actions.start("hover")


func _show_references() -> void:
	_editor_actions.start("references")


func _open_reference(index: int) -> void:
	var location: Dictionary = _references.get_item_metadata(index)
	_editor_actions.open_location({"path":location.path,"line":int(location.line)-1,"column":int(location.column)-1})


func _request_rename() -> void:
	_rename_context = _editor_actions.context()
	if _rename_context.is_empty():
		return
	_rename_name.text = ""
	_rename_dialog.popup_centered()
	_rename_name.grab_focus()


func _show_code_actions() -> void:
	_editor_actions.start("code_actions")


func _preview_code_action() -> void:
	var selected := _action_items.get_selected_items()
	if selected.is_empty():
		return
	var action: Dictionary = _actions[selected[0]]
	if action.has("disabled_reason"):
		_set_status(String(action.disabled_reason))
		return
	_pending_action_label = String(action.title)
	_pending_rename = action.edits
	_show_edit_preview()


func _preview_rename() -> void:
	var name := _rename_name.text.strip_edges()
	if name.is_empty():
		_set_status("Enter a Rust identifier.")
		return
	if _rename_context.is_empty() or not _editor_actions.current(_rename_context):
		_set_status("Rename context changed; request rename again.")
		return
	_editor_actions.start("rename", name, _rename_context)


func _show_edit_preview() -> void:
	if _pending_rename.is_empty():
		_set_status("No editable Rust references found.")
		return
	var preview: PackedStringArray = []
	var resource_operations := false
	for item in _pending_rename:
		if item.get("kind","text") != "text":
			resource_operations = true
			preview.append("%s: %s%s" % [String(item.kind).capitalize(),String(item.get("old_path",""))+" → " if item.has("old_path") else "",item.path])
		else:
			preview.append("%s:%d:%d → %s" % [item.path, int(item.line) + 1, int(item.column) + 1, item.new_text])
	_rename_preview.dialog_text = "%s: %d edit(s) in original Rust sources:\n\n%s" % [_pending_action_label, _pending_rename.size(), "\n".join(preview.slice(0, 20))]
	if resource_operations:
		_rename_preview.dialog_text += "\n\nThis operation creates/moves/deletes files and writes text to disk immediately, with one guarded undo action. Save All first."
		if ClassDB.class_has_method("ScriptExtension","get_native_resource_operations"):
			_rename_preview.dialog_text += " Native moves also update supported scene/resource dependencies and UID sidecars in the same undo action."
	_rename_preview.popup_centered()


func _utf16_column_to_index(line: String, column: int) -> int:
	var units := 0
	for index in range(line.length()):
		if units >= column:
			return index
		units += 2 if line.unicode_at(index) > 0xffff else 1
	return line.length() if units == column else -1


func _apply_rename() -> void:
	_editor_actions.apply_edits(_pending_rename.duplicate(true), _pending_edit_sources.duplicate(true), _pending_action_label, _pending_edit_disk.duplicate(true))


func _ensure_rust_highlighter(code_edit: CodeEdit) -> void:
	if _highlighted_edit == code_edit:
		return
	_restore_highlighter()
	_highlighted_edit = code_edit
	_previous_highlighter = code_edit.syntax_highlighter
	_previous_completion_prefixes = code_edit.code_completion_prefixes
	var prefixes := _previous_completion_prefixes.duplicate()
	for prefix in [".", ":"]:
		if not prefixes.has(prefix):
			prefixes.append(prefix)
	code_edit.code_completion_prefixes = prefixes
	_highlighted_edit.syntax_highlighter = RustSyntaxHighlighter.new()


func _restore_highlighter() -> void:
	if is_instance_valid(_highlighted_edit):
		_highlighted_edit.syntax_highlighter = _previous_highlighter
		_highlighted_edit.code_completion_prefixes = _previous_completion_prefixes
	_highlighted_edit = null
	_previous_highlighter = null
	_previous_completion_prefixes = PackedStringArray()


func _refresh_current_markers() -> void:
	var script_editor := get_editor_interface().get_script_editor()
	var script := script_editor.get_current_script()
	var editor := script_editor.get_current_editor()
	var code_edit: CodeEdit = editor.get_base_editor() as CodeEdit if editor != null else null
	var path := String(script.resource_path) if script != null else ""
	var entry: Dictionary = _annotations.get(path, {})
	var matching_source: bool = not entry.is_empty() and code_edit != null and code_edit.text == entry.source
	var render_key := "%s|%d|%s" % [path, _annotations_revision, str(matching_source)]
	if _marked_edit == code_edit and _rendered_markers == render_key:
		return
	_clear_markers()
	_rendered_markers = render_key
	if not matching_source:
		return
	_marked_edit = code_edit
	_marked_gutter = _get_or_add_rust_gutter(code_edit, DIAGNOSTIC_GUTTER)
	code_edit.set_gutter_name(_marked_gutter, DIAGNOSTIC_GUTTER)
	code_edit.set_gutter_type(_marked_gutter, TextEdit.GUTTER_TYPE_STRING)
	code_edit.set_gutter_width(_marked_gutter, roundi(16 * get_editor_interface().get_editor_scale()))
	code_edit.set_gutter_draw(_marked_gutter, true)
	code_edit.gutter_clicked.connect(_on_gutter_clicked)
	var marked_lines := {}
	for item in entry.items:
		var line := int(item.line) - 1
		if line < 0 or line >= code_edit.get_line_count():
			continue
		if marked_lines.has(line) and item.level != "error":
			continue
		marked_lines[line] = true
		code_edit.set_line_gutter_text(line, _marked_gutter, "●")
		code_edit.set_line_gutter_item_color(line, _marked_gutter, Color(1.0, 0.35, 0.3) if item.level == "error" else Color(1.0, 0.72, 0.22))
		code_edit.set_line_gutter_metadata(line, _marked_gutter, item.dock_index)
		code_edit.set_line_gutter_clickable(line, _marked_gutter, true)


func _clear_markers() -> void:
	if is_instance_valid(_marked_edit) and _marked_gutter >= 0:
		if _marked_edit.gutter_clicked.is_connected(_on_gutter_clicked):
			_marked_edit.gutter_clicked.disconnect(_on_gutter_clicked)
		_hide_rust_gutter(_marked_edit, DIAGNOSTIC_GUTTER)
	_marked_edit = null
	_marked_gutter = -1
	_rendered_markers = ""


func _on_gutter_clicked(line: int, gutter: int) -> void:
	if gutter != _marked_gutter or not is_instance_valid(_marked_edit):
		return
	var metadata = _marked_edit.get_line_gutter_metadata(line, gutter)
	if not metadata is int:
		return
	var index: int = metadata
	if index < 0 or index >= _diagnostics.item_count:
		return
	_dock.open()
	_diagnostics.select(index)
	_diagnostics.ensure_current_is_visible()
	_insight_dialog.title = "Cargo diagnostic"
	_insight_dialog.dialog_text = _diagnostics.get_item_tooltip(index)
	_insight_dialog.popup_centered()


func _location_from_span(span: Dictionary) -> Dictionary:
	var path := String(span.get("file_name", "")).replace("\\", "/")
	var root := ProjectSettings.globalize_path("res://").replace("\\", "/").trim_suffix("/")
	var rust_root := ProjectSettings.globalize_path(RUST_ROOT).replace("\\", "/")
	if path.begins_with(root + "/"):
		path = "res://" + path.substr(root.length() + 1)
	elif not path.is_absolute_path() and FileAccess.file_exists(rust_root.path_join(path)):
		path = RUST_ROOT + "/" + path
	path = _source_for_mirror(path)
	return {"path": path, "line": int(span.get("line_start", 0)), "column": int(span.get("column_start", 0))}


func _current_script_map_hash() -> String:
	var map_path := RUST_ROOT.path_join("script_map.json")
	return FileAccess.get_sha256(map_path) if FileAccess.file_exists(map_path) else ""


func _source_for_mirror(path: String) -> String:
	if not path.begins_with(RUST_ROOT.path_join("src/bridge/scripts") + "/"):
		return path
	var mapping = JSON.parse_string(FileAccess.get_file_as_string(RUST_ROOT.path_join("script_map.json")))
	if mapping is Dictionary:
		for source in mapping:
			if String(mapping[source]) == path:
				return String(source)
	return path


func _open_diagnostic(index: int) -> void:
	var location: Dictionary = _diagnostics.get_item_metadata(index)
	var path := String(location.get("path", ""))
	if not path.begins_with("res://"):
		return
	var script := _load_rust_script(path)
	if script is Script:
		get_editor_interface().edit_script(script, maxi(0, location.line - 1), maxi(0, location.column - 1))


func _add_plain_message(message: String) -> void:
	var index := _diagnostics.add_item(message)
	_diagnostics.set_item_metadata(index, {"path": "", "line": 0, "column": 0})


func _plain_output(output: String) -> String:
	var last_message := ""
	for line in output.strip_edges().split("\n", false):
		if line.begins_with("{") or line.strip_edges().is_empty():
			continue
		if line.contains("error:") or line.contains("error["):
			return line.strip_edges().left(300)
		last_message = line.strip_edges()
	return last_message.left(300) if not last_message.is_empty() else "Check the Cargo output."


func _set_status(message: String) -> void:
	_status.text = message
	print("Rust: " + message)


func _queue_build() -> void:
	if _exiting or not is_inside_tree():
		return
	_build_pending = true
	_build_queued_at = Time.get_ticks_msec()
	if _build_thread == null:
		_set_status("Rust build queued…")


func _sync_project_libraries() -> void:
	var result: Dictionary = LibrarySync.synchronize()
	if result.has("error"):
		_show_file_error(String(result.error))
		return
	if not result.changed:
		_set_status("Rust libraries already synchronized (%d found)." % result.found)
		return
	_restart_analyzer()
	_source_fingerprints.clear()
	_source_signature = _current_signature(true)
	_queue_build()
	_set_status("Synchronized %d Rust libraries; added %d dependencies. Build queued." % [result.found, result.added])


func _on_filesystem_changed() -> void:
	_source_inventory_dirty = true
	_source_inventory_changed_at = Time.get_ticks_msec()
	_rust_icon_cache.clear()
	call_deferred("_refresh_rust_file_icons")


func _check_sources() -> void:
	var now := Time.get_ticks_msec()
	if _source_inventory_dirty:
		if now - _source_inventory_changed_at >= SOURCE_EVENT_DEBOUNCE_MS:
			_refresh_source_event()
		return
	if _source_event_audit_remaining > 0:
		return
	elif now - _source_inventory_scanned_at >= SOURCE_INVENTORY_INTERVAL_MS:
		# Compare source names without hashing known files. This also catches
		# additions whose directory timestamp has only one-second precision.
		if _source_directories_changed():
			_current_signature(false, true)
		else:
			_source_inventory_scanned_at = now
			_poll_source_changes()
	else:
		_poll_source_changes()
	var signature := _current_signature()
	if signature != _source_signature:
		_source_signature = signature
		_queue_build()


func _current_signature(force_hash: bool = false, refresh_inventory: bool = false) -> String:
	if _source_inventory_ready and not force_hash and not refresh_inventory:
		return _cached_source_signature
	var pieces: PackedStringArray = []
	var seen := {}
	var directory_entries := {}
	_collect_sources("res://", pieces, seen, directory_entries, force_hash)
	var plugin_manifest := RUST_ROOT.path_join("Cargo.toml")
	if FileAccess.file_exists(plugin_manifest):
		seen[plugin_manifest] = true
		pieces.append(plugin_manifest + ":" + _source_hash(plugin_manifest, force_hash))
	for path in _source_fingerprints.keys():
		if not seen.has(path):
			_source_fingerprints.erase(path)
	pieces.sort()
	var previous_poll_cursor := _source_poll_cursor
	var previous_audit_cursor := _source_audit_cursor
	_source_paths.clear()
	for path in seen.keys():
		_source_paths.append(String(path))
	_source_paths.sort()
	_source_poll_cursor = previous_poll_cursor % _source_paths.size() if not _source_paths.is_empty() else 0
	_source_audit_cursor = previous_audit_cursor % _source_paths.size() if not _source_paths.is_empty() else 0
	_cached_source_signature = "|".join(pieces)
	_source_directory_entries = directory_entries
	_source_inventory_ready = true
	_source_inventory_dirty = false
	if force_hash:
		_source_event_audit_remaining = 0
	_source_inventory_scanned_at = Time.get_ticks_msec()
	return _cached_source_signature


func _source_directories_changed() -> bool:
	if _source_directory_entries.is_empty():
		return true
	for folder in _source_directory_entries.keys():
		if not DirAccess.dir_exists_absolute(ProjectSettings.globalize_path(folder)):
			return true
		if _current_source_directory_entries(folder) != String(_source_directory_entries[folder]):
			return true
	return false


func _current_source_directory_entries(folder: String) -> String:
	var entries: PackedStringArray = []
	for file_name in DirAccess.get_files_at(folder):
		if _is_rust_build_input(file_name):
			entries.append("f:" + file_name)
	for directory in DirAccess.get_directories_at(folder):
		if _scan_source_directory(folder, directory):
			entries.append("d:" + directory)
	entries.sort()
	return "|".join(entries)


func _scan_source_directory(folder: String, directory: String) -> bool:
	if directory == "target":
		return false
	if folder == "res://" and directory in [".godot", ".codex", ".git", "dist", "build"]:
		return false
	if folder == "res://addons" and (directory == "rust_scripting" or directory.begins_with(".rust_scripting.")):
		return false
	return not FileAccess.file_exists(folder.path_join(directory).path_join(".gdignore"))


func _refresh_source_event() -> void:
	if _source_directories_changed():
		_current_signature(false, true)
	else:
		_source_inventory_dirty = false
		_source_inventory_scanned_at = Time.get_ticks_msec()
	_source_event_audit_remaining = _source_paths.size()
	if _source_event_audit_remaining == 0:
		_finish_source_event_audit()


func _audit_source_event() -> void:
	for _index in range(mini(SOURCE_EVENT_AUDIT_BATCH, _source_event_audit_remaining)):
		var path := _source_paths[_source_audit_cursor]
		_source_audit_cursor = (_source_audit_cursor + 1) % _source_paths.size()
		if not FileAccess.file_exists(path):
			_source_inventory_dirty = true
			_source_inventory_changed_at = Time.get_ticks_msec()
			_source_event_audit_remaining = 0
			return
		_refresh_source_hash(path)
		if _source_inventory_dirty:
			_source_event_audit_remaining = 0
			return
		_source_event_audit_remaining -= 1
	if _source_event_audit_remaining == 0:
		_finish_source_event_audit()


func _finish_source_event_audit() -> void:
	_rebuild_cached_source_signature()
	if _cached_source_signature != _source_signature:
		_source_signature = _cached_source_signature
		_queue_build()


func _poll_source_changes() -> void:
	if _source_paths.is_empty():
		return
	var changed := false
	for _index in range(mini(SOURCE_POLL_BATCH, _source_paths.size())):
		var path := _source_paths[_source_poll_cursor]
		_source_poll_cursor = (_source_poll_cursor + 1) % _source_paths.size()
		if not FileAccess.file_exists(path):
			_source_inventory_dirty = true
			_source_inventory_changed_at = Time.get_ticks_msec()
			return
		var previous_entry: Dictionary = _source_fingerprints.get(path, {})
		if FileAccess.get_modified_time(path) != int(previous_entry.get("modified_time", 0)) and _refresh_source_hash(path):
			changed = true
		if _source_inventory_dirty:
			return
	for _index in range(mini(SOURCE_HASH_AUDIT_BATCH, _source_paths.size())):
		var path := _source_paths[_source_audit_cursor]
		_source_audit_cursor = (_source_audit_cursor + 1) % _source_paths.size()
		if not FileAccess.file_exists(path):
			_source_inventory_dirty = true
			_source_inventory_changed_at = Time.get_ticks_msec()
			return
		if _refresh_source_hash(path):
			changed = true
		if _source_inventory_dirty:
			return
	if changed:
		_rebuild_cached_source_signature()


func _rebuild_cached_source_signature() -> void:
	var pieces: PackedStringArray = []
	for path in _source_paths:
		var fingerprint := String(_source_fingerprints.get(path, {}).get("hash", ""))
		if fingerprint != "container:plain":
			pieces.append(path + ":" + fingerprint)
	_cached_source_signature = "|".join(pieces)


func _refresh_source_hash(path: String) -> bool:
	var previous := String(_source_fingerprints.get(path, {}).get("hash", ""))
	var current := _source_hash(path, true)
	if current.is_empty():
		_source_inventory_dirty = true
		_source_inventory_changed_at = Time.get_ticks_msec()
		return false
	return current != previous


func _collect_sources(folder: String, pieces: PackedStringArray, seen: Dictionary, directory_entries: Dictionary, force_hash: bool) -> void:
	var entries: PackedStringArray = []
	for file_name in DirAccess.get_files_at(folder):
		if _is_rust_build_input(file_name):
			entries.append("f:" + file_name)
			var path := folder.path_join(file_name)
			seen[path] = true
			var fingerprint := _source_hash(path, force_hash)
			if fingerprint != "container:plain":
				pieces.append(path + ":" + fingerprint)
	for directory in DirAccess.get_directories_at(folder):
		if not _scan_source_directory(folder, directory):
			continue
		entries.append("d:" + directory)
		var child := folder.path_join(directory)
		_collect_sources(child, pieces, seen, directory_entries, force_hash)
	entries.sort()
	directory_entries[folder] = "|".join(entries)


func _is_rust_build_input(file_name: String) -> bool:
	return file_name.ends_with(".rs") or file_name.get_extension() in ["tscn", "tres", "scn", "res"] or file_name == "Cargo.toml"

func _source_hash(path: String, force_hash: bool) -> String:
	var cached: Dictionary = _source_fingerprints.get(path, {})
	if not force_hash and not cached.is_empty():
		return String(cached.get("hash", ""))
	var metadata := _source_metadata(path)
	if metadata.is_empty():
		return ""
	var digest := _text_container_hash(path) if path.ends_with(".tscn") or path.ends_with(".tres") else FileAccess.get_sha256(path)
	_source_fingerprints[path] = {"metadata": metadata, "modified_time": FileAccess.get_modified_time(path), "hash": digest}
	return digest


func _text_container_hash(path: String) -> String:
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		return ""
	var context := HashingContext.new()
	if context.start(HashingContext.HASH_SHA256) != OK:
		return ""
	var remaining := file.get_length()
	var found_marker := false
	var tail := ""
	while remaining > 0:
		var count := mini(remaining, SOURCE_READ_CHUNK)
		var bytes := file.get_buffer(count)
		if bytes.size() != count or context.update(bytes) != OK:
			return ""
		remaining -= count
		if not found_marker:
			# Search for the ASCII marker without decoding the entire UTF-8 scene.
			var text := tail + bytes.get_string_from_ascii()
			found_marker = text.contains(RUST_SCENE_MARKER)
			tail = text.right(RUST_SCENE_MARKER.length() - 1)
	return context.finish().hex_encode() if found_marker else "container:plain"


func _source_metadata(path: String) -> String:
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		return ""
	var metadata := "%d:%d" % [FileAccess.get_modified_time(path), file.get_length()]
	return metadata


func _library_hash() -> String:
	var path := ProjectSettings.globalize_path(_staged_debug_path())
	return FileAccess.get_sha256(path) if FileAccess.file_exists(path) else ""


func _native_library_name() -> String:
	var name := "libgodot_rust_scripting.so"
	if OS.get_name() == "Windows":
		name = "godot_rust_scripting.dll"
	elif OS.get_name() == "macOS":
		name = "libgodot_rust_scripting.dylib"
	return name


func _staged_debug_path() -> String:
	return RUST_ROOT.path_join("staged/debug").path_join(_native_library_name())


func _plugin_version() -> String:
	var config := ConfigFile.new()
	if config.load("res://addons/rust_scripting/plugin.cfg") != OK:
		return ""
	return String(config.get_value("plugin", "version", ""))


func _staged_plugin_version() -> String:
	return FileAccess.get_file_as_string(BUILD_VERSION_PATH).strip_edges() if FileAccess.file_exists(BUILD_VERSION_PATH) else ""


func _activate_extension() -> Error:
	return OK if FileAccess.file_exists(EXTENSION_DESCRIPTOR) else ERR_FILE_NOT_FOUND


func _rollback_library() -> void:
	var result := _run_editor_builder(ProjectSettings.globalize_path(RUST_ROOT.path_join("build_editor.py")), PackedStringArray(["--rollback"]))
	if result.status != 0:
		_set_status("Rust rollback failed; previous library preserved: " + _plain_output(result.output))
		return
	_rollback_ready = true
	_restart_button.visible = true
	_set_status("Restored validated previous Rust library. Restart the editor to load it.")


func _cargo_path() -> String:
	var local_cargo := OS.get_environment("HOME").path_join(".cargo/bin/cargo")
	return local_cargo if FileAccess.file_exists(local_cargo) else "cargo"


func _format_current_rust() -> void:
	_editor_actions.format_current()


func _cargo_arguments() -> PackedStringArray:
	return PackedStringArray(["build", "--message-format=json", "--manifest-path", ProjectSettings.globalize_path(RUST_ROOT.path_join("Cargo.toml"))])


func prepare_rust_export(features: PackedStringArray, is_debug: bool) -> bool:
	var target_os := ""
	for candidate in ["linux", "windows", "macos", "android", "ios"]:
		if features.has(candidate):
			target_os = candidate
			break
	var architectures: Array[String] = []
	for candidate in ["x86_64", "arm64"]:
		if features.has(candidate):
			architectures.append(candidate)
	if target_os.is_empty() or architectures.is_empty():
		push_error("Unsupported Rust export target. Web remains experimental and is not configured.")
		return false
	for arch in architectures:
		var args := PackedStringArray(["--os", target_os, "--arch", arch])
		if is_debug:
			args.append("--debug")
		var result := _run_editor_builder(ProjectSettings.globalize_path(RUST_ROOT.path_join("build_export.py")), args)
		if result.status != 0:
			push_error("Rust export preparation failed: %s" % result.output)
			return false
	return true


func _restart_editor() -> void:
	if _rollback_ready or (_analyzer_language == null and not _library_hash().is_empty() and FileAccess.file_exists(EXTENSION_DESCRIPTOR)):
		get_editor_interface().restart_editor(true)
		return
	if _run_build_now():
		get_editor_interface().restart_editor(true)
