@tool
extends VBoxContainer

const LIMIT := 1048576
var plugin: EditorPlugin
var server := TCPServer.new()
var peer: StreamPeerTCP
var process_id := -1
var authenticated := false
var token := ""
var pending := ""
var next_id := 0
var epoch := 0
var selected_thread := 1
var waiting := {}
var threads: OptionButton
var frames: OptionButton
var output: RichTextLabel
var state: Label
var watch: LineEdit
var breakpoint_path: LineEdit
var breakpoint_line: SpinBox
var last_frame_rows: Array = []
var connect_deadline := 0
var last_response := 0
var stack_start := 0
var previous_frames: Button
var next_frames: Button


func setup(owner_plugin: EditorPlugin) -> void:
	plugin = owner_plugin
	name = "Native Debugger"
	var controls := HBoxContainer.new()
	add_child(controls)
	for item in [["Session", _start], ["Run", func(): _send("launch")], ["Pause", func(): _send("pause")], ["Continue", func(): _send("continue")], ["Over", func(): _send("next")], ["Into", func(): _send("step")], ["Out", func(): _send("finish")], ["Clear breaks", func(): _send("clear-breakpoints")], ["Panic", func(): _send("panic-breakpoint")], ["Modules", func(): _send("modules")], ["Stop", shutdown]]:
		var button := Button.new()
		button.text = item[0]
		button.pressed.connect(item[1])
		controls.add_child(button)
	var breaks := HBoxContainer.new()
	add_child(breaks)
	breakpoint_path = LineEdit.new()
	breakpoint_path.placeholder_text = "res://adapter.rs or res://core/src/lib.rs"
	breakpoint_path.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	breaks.add_child(breakpoint_path)
	breakpoint_line = SpinBox.new()
	breakpoint_line.min_value = 1
	breakpoint_line.max_value = 1000000
	breaks.add_child(breakpoint_line)
	var at_caret := Button.new()
	at_caret.text = "Breakpoint at caret"
	at_caret.pressed.connect(_break_at_caret)
	breaks.add_child(at_caret)
	var add := Button.new()
	add.text = "Add breakpoint"
	add.pressed.connect(func(): _send("breakpoint", {"path": breakpoint_path.text, "line": int(breakpoint_line.value)}))
	breaks.add_child(add)
	var inspect := HBoxContainer.new()
	add_child(inspect)
	threads = OptionButton.new()
	threads.item_selected.connect(func(index: int):
		selected_thread = threads.get_item_id(index)
		stack_start = 0
		_send("stack", {"thread": selected_thread}))
	inspect.add_child(threads)
	frames = OptionButton.new()
	frames.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	frames.item_selected.connect(_select_frame)
	inspect.add_child(frames)
	previous_frames = Button.new()
	previous_frames.text = "↑8"
	previous_frames.tooltip_text = "Previous eight native frames"
	previous_frames.pressed.connect(func(): _stack_page(-8))
	previous_frames.hide()
	inspect.add_child(previous_frames)
	next_frames = Button.new()
	next_frames.text = "↓8"
	next_frames.tooltip_text = "Next eight native frames (64 maximum)"
	next_frames.pressed.connect(func(): _stack_page(8))
	next_frames.hide()
	inspect.add_child(next_frames)
	watch = LineEdit.new()
	watch.placeholder_text = "Read value: self.field or value[0]"
	watch.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	watch.text_submitted.connect(func(expression: String): _send("watch", {"expression": expression, "thread": _thread_id(), "frame": frames.get_item_id(frames.selected) if frames.selected >= 0 else 0}))
	inspect.add_child(watch)
	state = Label.new()
	state.text = "GDB (Linux) / LLDB (Windows/macOS) · Start Session, add breakpoints, then Run. Native updates require a new session."
	add_child(state)
	output = RichTextLabel.new()
	output.custom_minimum_size = Vector2(400, 150)
	output.size_flags_vertical = Control.SIZE_EXPAND_FILL
	output.selection_enabled = true
	add_child(output)


func _stack_page(delta: int) -> void:
	stack_start = clampi(stack_start + delta, 0, 56)
	_send("stack", {"thread": _thread_id(), "start": stack_start})


func _thread_id() -> int:
	return threads.get_item_id(threads.selected) if threads.selected >= 0 else selected_thread


func _break_at_caret() -> void:
	var editor := plugin.get_editor_interface().get_script_editor().get_current_editor()
	if editor == null:
		return
	var edit := editor.get_base_editor() as CodeEdit
	var script := plugin.get_editor_interface().get_script_editor().get_current_script()
	if edit != null and script != null:
		breakpoint_path.text = script.resource_path
		breakpoint_line.value = edit.get_caret_line() + 1
		_send("breakpoint", {"path": script.resource_path, "line": edit.get_caret_line() + 1})


func _start() -> void:
	shutdown()
	if OS.get_name() not in ["Linux", "Windows", "macOS"]:
		state.text = "Native debugger is available on Linux, Windows and macOS."
		return
	if str(ProjectSettings.get_setting("application/run/main_scene", "")).is_empty():
		state.text = "Set a main scene in Project Settings before starting the native game debugger."
		return
	var error := server.listen(0, "127.0.0.1")
	if error != OK:
		state.text = "Cannot open native debugger loopback connection: " + error_string(error)
		return
	token = Crypto.new().generate_random_bytes(32).hex_encode()
	var gdb := OS.get_environment("RUST_SCRIPTING_GDB")
	if gdb.is_empty():
		gdb = "gdb"
	var arguments := PackedStringArray([ProjectSettings.globalize_path("res://addons/rust_scripting/tools/native_debugger.py"), "--project", ProjectSettings.globalize_path("res://"), "--godot", OS.get_executable_path(), "--connect", str(server.get_local_port()), "--token", token, "--gdb", gdb])
	var python_path: String = "py" if OS.get_name() == "Windows" else "python3"
	process_id = OS.create_process(python_path, arguments)
	connect_deadline = Time.get_ticks_msec() + 20000
	state.text = "Starting native debugger session…"


func _send(operation: String, arguments: Dictionary = {}) -> void:
	if peer == null or not authenticated:
		state.text = "Start a native debugger session first."
		return
	if waiting.size() >= 32:
		state.text = "Native debugger request limit reached; wait for replies."
		return
	next_id += 1
	var request := arguments.duplicate()
	request.merge({"id": next_id, "op": operation, "epoch": epoch}, true)
	waiting[next_id] = {"op": operation, "time": Time.get_ticks_msec(), "thread": arguments.get("thread", -1), "frame": arguments.get("frame", -1)}
	peer.put_data((JSON.stringify(request) + "\n").to_utf8_buffer())


func _process(_delta: float) -> void:
	if process_id < 0:
		return
	if peer == null and server.is_connection_available():
		peer = server.take_connection()
	if peer != null:
		peer.poll()
		if peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
			var available := peer.get_available_bytes()
			if available > 0:
				pending += peer.get_utf8_string(mini(available, 65536))
			if pending.length() > LIMIT:
				_fail("Native debugger reply exceeded limit.")
				return
			for _index in range(128):
				var end := pending.find("\n")
				if end < 0:
					break
				var result = JSON.parse_string(pending.substr(0, end))
				pending = pending.substr(end + 1)
				if not result is Dictionary:
					_fail("Invalid native debugger reply.")
					return
				if not authenticated:
					if result.get("auth", "") != token:
						_fail("Native debugger authentication failed.")
						return
					authenticated = true
					server.stop()
				else:
					_reply(result)
		else:
			_fail("Native debugger disconnected; session stopped.")
			return
	if not authenticated and Time.get_ticks_msec() > connect_deadline:
		_fail("Native backend could not start. Set RUST_SCRIPTING_GDB (Linux) or RUST_SCRIPTING_LLDB (Windows/macOS).")
		return
	for ticket in waiting.values():
		if Time.get_ticks_msec() - int(ticket.time) > 30000:
			_fail("Native debugger command timed out; session stopped.")
			return


func _reply(message: Dictionary) -> void:
	if message.has("event"):
		var event: String = message.event
		if event == "stopped" and str(message.get("reason", "")).begins_with("exited"):
			state.text = "Game exited. Start a new session to run updated native code."
			threads.clear()
			frames.clear()
			last_frame_rows.clear()
		elif event == "stopped":
			epoch = int(message.epoch)
			stack_start = 0
			selected_thread = int(message.get("thread-id", "1"))
			threads.clear()
			frames.clear()
			last_frame_rows.clear()
			state.text = "Paused: " + str(message.get("reason", "native breakpoint"))
			_send("threads")
			_send("stack", {"thread": int(message.get("thread-id", "1"))})
		elif event == "running":
			state.text = "Game running under native debugger"
			threads.clear()
			frames.clear()
			last_frame_rows.clear()
		elif event == "ready":
			var paging: bool = message.get("capabilities", {}).get("stack_paging", false)
			previous_frames.visible = paging
			next_frames.visible = paging
			state.text = "Session ready. Add breakpoints, then Run."
		elif event == "fatal":
			_fail(str(message.get("error", "Native debugger startup failed")))
			return
		elif event == "backend-exit":
			_fail("Native debugger exited.")
			return
		_append(JSON.stringify(message))
		return
	var id := int(message.get("id", -1))
	if not waiting.has(id):
		return
	var operation: String = waiting[id].op
	var context: Dictionary = waiting[id]
	waiting.erase(id)
	if int(context.thread) >= 0 and int(context.thread) != _thread_id(): return
	if int(context.frame) >= 0 and frames.selected >= 0 and int(context.frame) != frames.get_item_id(frames.selected): return
	if message.has("error"):
		_append(str(message.error))
		return
	# Replies from a previous stop must never populate current frame handles.
	if operation in ["stack", "threads", "locals", "watch", "children"] and int(message.get("epoch", -1)) != epoch:
		return
	var result: Dictionary = message.get("result", {})
	if operation == "threads":
		threads.clear()
		for row in result.get("threads", []):
			threads.add_item("Thread " + str(row.id) + " " + str(row.get("name", "")), int(row.id))
			if int(row.id) == selected_thread:
				threads.select(threads.item_count - 1)
	elif operation == "stack":
		frames.clear()
		stack_start = int(result.get("start", 0))
		last_frame_rows = result.get("stack", [])
		previous_frames.disabled = stack_start == 0
		next_frames.disabled = stack_start >= 56 or last_frame_rows.size() < 8
		for row in last_frame_rows:
			var frame: Dictionary = row.frame
			frames.add_item(str(frame.get("func", "?")) + " " + str(frame.get("line", "")), int(frame.get("level", "0")))
		if frames.item_count > 0:
			frames.select(0)
			_select_frame(0)
	else:
		_append(operation + ": " + JSON.stringify(result))
		if operation == "watch" and result.has("name"):
			_send("children", {"name": result.name})


func _select_frame(index: int) -> void:
	_send("locals", {"thread": _thread_id(), "frame": frames.get_item_id(index)})
	if index < last_frame_rows.size():
		var frame: Dictionary = last_frame_rows[index].frame
		var path: String = frame.get("original", "")
		if path.begins_with("res://") and FileAccess.file_exists(path):
			var script = load(path)
			if script is Script:
				plugin.get_editor_interface().edit_script(script, maxi(int(frame.get("line", "1")) - 1, 0))


func _append(text: String) -> void:
	# Bounded transcript; no unlimited per-frame logs in long sessions.
	if output.get_total_character_count() > 65536:
		output.clear()
	output.add_text(text.substr(0, 8192) + "\n")


func _fail(message: String) -> void:
	shutdown()
	state.text = message


func shutdown() -> void:
	if peer != null:
		if authenticated and peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
			peer.put_data((JSON.stringify({"op": "shutdown"}) + "\n").to_utf8_buffer())
		peer.disconnect_from_host()
		peer = null
	# Backend treats socket EOF as shutdown and owns/kills its GDB/game process group.
	server.stop()
	process_id = -1
	authenticated = false
	pending = ""
	waiting.clear()
	last_frame_rows.clear()
	epoch = 0
	stack_start = 0
	if previous_frames != null:
		previous_frames.hide()
		next_frames.hide()
	selected_thread = 1
	if threads != null:
		threads.clear()
		frames.clear()


func _exit_tree() -> void:
	shutdown()
