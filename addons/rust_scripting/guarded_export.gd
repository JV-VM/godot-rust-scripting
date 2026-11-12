@tool
extends ConfirmationDialog
var plugin:EditorPlugin
var preset:OptionButton
var target:OptionButton
var architecture:OptionButton
var debug_build:CheckBox
var output:LineEdit
var status:Label
var worker:Thread

func setup(owner_plugin:EditorPlugin):
	plugin=owner_plugin
	title="Export Rust bundle"
	dialog_hide_on_ok=false
	get_ok_button().text="Build and export"
	min_size=Vector2i(650,260)
	var form=VBoxContainer.new();add_child(form)
	preset=OptionButton.new();form.add_child(preset)
	target=OptionButton.new()
	for name in ["linux","windows","macos","android","ios"]:target.add_item(name)
	form.add_child(target)
	architecture=OptionButton.new()
	for name in ["x86_64","arm64"]:architecture.add_item(name)
	form.add_child(architecture)
	debug_build=CheckBox.new();debug_build.text="Debug build";form.add_child(debug_build)
	output=LineEdit.new();output.placeholder_text="Absolute path outside this project, ending in .zip";form.add_child(output)
	status=Label.new();status.autowrap_mode=TextServer.AUTOWRAP_WORD_SMART;form.add_child(status)
	confirmed.connect(_export)
	get_ok_button().pressed.connect(func():visible=true)
	visibility_changed.connect(func():
		if visible and worker==null:_presets())

func _presets():
	preset.clear()
	var config=ConfigFile.new()
	if config.load("res://export_presets.cfg")!=OK:
		status.text="Create a native export preset in Project > Export first.";return
	for section in config.get_sections():
		if section.begins_with("preset.") and not section.ends_with(".options"):
			preset.add_item(str(config.get_value(section,"name","")))
	status.text="Publishes a complete ZIP only after Rust and Godot succeed. The previous ZIP is preserved on failure."

func _export():
	visible=true
	if worker!=null:return
	if preset.selected<0 or not output.text.is_absolute_path() or not output.text.ends_with(".zip"):
		status.text="Choose a preset and an absolute .zip output path.";return
	if plugin.get("_build_thread")!=null:
		status.text="Wait for the current Rust build to finish.";return
	var args=PackedStringArray(["--godot",OS.get_executable_path(),"--project",ProjectSettings.globalize_path("res://"),"--os",target.get_item_text(target.selected),"--arch",architecture.get_item_text(architecture.selected),"--preset",preset.get_item_text(preset.selected),"--output",output.text,"--bundle"])
	if debug_build.button_pressed:args.append("--debug")
	status.text="Building and exporting…"
	get_ok_button().disabled=true
	worker=Thread.new()
	var error := worker.start(plugin._run_editor_builder.bind(ProjectSettings.globalize_path("res://addons/rust_scripting/tools/export_game.py"),args))
	if error != OK:
		worker=null
		get_ok_button().disabled=false
		status.text="Could not start export worker: "+error_string(error)

func _process(_delta):
	if worker==null or worker.is_alive():return
	var result:Dictionary=worker.wait_to_finish();worker=null
	get_ok_button().disabled=false
	status.text="Bundle published: "+output.text if int(result.status)==0 else "Export failed. Previous bundle preserved.\n"+str(result.output).right(2500)

func _exit_tree():
	if worker!=null:worker.wait_to_finish();worker=null
