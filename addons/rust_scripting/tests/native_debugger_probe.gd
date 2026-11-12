@tool
extends EditorPlugin
var finished := false
var panel
var beat_count := 0

func _enter_tree():
	call_deferred("run")
func _process(_delta):
	beat_count += 1
func find_panel(node):
	if node.name == "Native Debugger":return node
	for child in node.get_children():
		var found=find_panel(child)
		if found!=null:return found
	return null
func fail(message):
	push_error(message)
	if panel!=null:panel.shutdown()
	get_tree().quit(1)
func wait_state(prefix):
	var end=Time.get_ticks_msec()+30000
	while is_instance_valid(panel) and not panel.state.text.begins_with(prefix) and Time.get_ticks_msec()<end:
		await get_tree().process_frame
	return panel.state.text.begins_with(prefix)
func wait_epoch(previous):
	var end=Time.get_ticks_msec()+30000
	while panel.epoch<=previous and Time.get_ticks_msec()<end:await get_tree().process_frame
	return panel.epoch>previous
func wait_requests():
	var end=Time.get_ticks_msec()+30000
	while not panel.waiting.is_empty() and Time.get_ticks_msec()<end:await get_tree().process_frame
	return panel.waiting.is_empty()
func run():
	for _i in range(10):await get_tree().process_frame
	panel=find_panel(get_tree().root)
	if panel==null:fail("Native debugger dock missing");return
	panel._start()
	if not await wait_state("Session ready"):
		fail("Native debugger start failed: "+panel.state.text);return
	panel._send("breakpoint",{"path":"res://core/src/lib.rs","line":9})
	if not await wait_requests():fail("Breakpoint request blocked");return
	panel._send("launch")
	if not await wait_state("Paused"):
		fail("Native breakpoint not reached: "+panel.state.text);return
	if not await wait_requests():fail("Native stack requests blocked");return
	panel._send("watch",{"expression":"actor.health","thread":panel._thread_id(),"frame":0})
	if not await wait_requests():fail("Native watch blocked");return
	if not panel.output.get_parsed_text().contains('"value":"41"'):
		fail("Native watch did not read pure Rust field: "+panel.output.get_parsed_text());return
	if panel.frames.item_count==0 or panel.threads.item_count==0:fail("Native stacks/threads missing");return
	var main_thread=panel._thread_id()
	var previous_epoch=panel.epoch
	panel._send("continue")
	if not await wait_epoch(previous_epoch):fail("Native worker breakpoint not reached");return
	if not await wait_requests():fail("Native worker stack request blocked");return
	if panel._thread_id()==main_thread:fail("Dock did not select the stopped worker thread");return
	panel._send("watch",{"expression":"actor.health","thread":panel._thread_id(),"frame":0})
	if not await wait_requests():fail("Native worker watch blocked");return
	if not panel.output.get_parsed_text().contains('"value":"42"'):
		fail("Native dock inspected the wrong worker scope");return
	var backend_pid=panel.process_id
	var epoch=panel.epoch
	panel.shutdown()
	var deadline=Time.get_ticks_msec()+5000
	while OS.is_process_running(backend_pid) and Time.get_ticks_msec()<deadline:await get_tree().process_frame
	if OS.is_process_running(backend_pid):fail("Backend survived dock shutdown");return
	if panel.epoch!=0 or not panel.waiting.is_empty():fail("Native handles survived shutdown");return
	print("NATIVE_DOCK_JSON:"+JSON.stringify({"watch":true,"worker_scope":true,"frames":true,"threads":true,"shutdown":true,"heartbeats":beat_count,"epoch":epoch}))
	finished=true
	get_tree().quit(0)
