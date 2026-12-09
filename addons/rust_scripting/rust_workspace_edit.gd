@tool
extends RefCounted
## One guarded multi-buffer transaction, owned by EditorUndoRedoManager.
## Closed targets are opened first; disk changes require the user's Save All.
var entries: Array[Dictionary] = []
var label := ""
var applied := false
var last_error := ""

static func utf16_index(line: String, column: int) -> int:
	if column < 0:
		return -1
	var units := 0
	var content := line.trim_suffix("\r")
	for index in range(content.length()):
		if units == column:
			return index
		units += 2 if content.unicode_at(index) > 0xffff else 1
		if units > column:
			return -1
	return content.length() if units == column else -1

static func offset(source: String, line: int, column: int) -> int:
	var lines := source.split("\n")
	if line < 0 or line >= lines.size():
		return -1
	var index := utf16_index(lines[line], column)
	if index < 0:
		return -1
	for previous in range(line):
		index += lines[previous].length() + 1
	return index

static func embedded_target(path: String) -> bool:
	var container := path.get_slice("::",0)
	if not container.get_extension() in ["tscn","tres","scn","res"]:
		return false
	var mapping = JSON.parse_string(FileAccess.get_file_as_string("res://addons/rust_scripting/rust/script_map.json"))
	return mapping is Dictionary and mapping.has(path)

static func safe_target(path: String) -> bool:
	var container := path.get_slice("::",0)
	if not path.begins_with("res://") or (not path.ends_with(".rs") and not embedded_target(path)) or container.simplify_path() != container:
		return false
	if path.begins_with("res://addons/rust_scripting/"):
		return false
	var dir := DirAccess.open("res://")
	var current := "res://"
	for part in container.trim_prefix("res://").split("/"):
		current = current.path_join(part)
		if dir == null or dir.is_link(current):
			return false
	return FileAccess.file_exists(container)

static func transform(source: String, edits: Array) -> Dictionary:
	var ranges: Array[Dictionary] = []
	var seen := {}
	for edit in edits:
		var start := offset(source, int(edit.line), int(edit.column))
		var finish := offset(source, int(edit.end_line), int(edit.end_column))
		if start < 0 or finish < start:
			return {"error":"Invalid/stale UTF-16 edit range"}
		var key := JSON.stringify([start, finish, edit.new_text])
		if seen.has(key):
			continue
		seen[key] = true
		ranges.append({"start":start,"finish":finish,"text":String(edit.new_text)})
	ranges.sort_custom(func(a, b): return a.start < b.start or (a.start == b.start and a.finish < b.finish))
	for index in range(1, ranges.size()):
		if ranges[index].start < ranges[index-1].finish or ranges[index].start == ranges[index-1].start:
			return {"error":"Overlapping/ambiguous workspace edits rejected"}
	var output := source
	ranges.reverse()
	for edit in ranges:
		output = output.substr(0, edit.start) + edit.text + output.substr(edit.finish)
	if source.split("\n")[0].strip_edges() == "// godot-rust-script" and output.split("\n")[0].strip_edges() != "// godot-rust-script":
		return {"error":"Edit would remove/move the Godot script marker; original source preserved."}
	return {"text":output}

func matches(forward: bool) -> bool:
	for entry in entries:
		if not is_instance_valid(entry.editor) or not safe_target(entry.path):
			return false
		if entry.editor.text != (entry.before if forward else entry.after):
			return false
	return true

func _replace(editor: CodeEdit, text: String) -> void:
	var line := editor.get_caret_line()
	var column := editor.get_caret_column()
	editor.begin_complex_operation()
	editor.remove_secondary_carets()
	var last := editor.get_line_count()-1
	editor.remove_text(0, 0, last, editor.get_line(last).length())
	editor.insert_text(text, 0, 0)
	line = mini(line, editor.get_line_count()-1)
	editor.set_caret_line(line)
	editor.set_caret_column(mini(column, editor.get_line(line).length()))
	editor.end_complex_operation()

func initial_apply() -> bool:
	if not matches(true):
		last_error = "Sources changed after preview; request the edit again."
		return false
	for entry in entries:
		_replace(entry.editor, entry.after)
	applied = true
	return true

func undo() -> void:
	if not matches(false):
		last_error = "Rust undo blocked: a target changed or closed; undo later edits first."
		push_error(last_error)
		return
	var changed: Array[Dictionary] = []
	for entry in entries:
		entry.editor.undo()
		if entry.editor.text != entry.before:
			entry.editor.redo()
			for previous in changed:
				previous.editor.redo()
			last_error = "Rust undo history diverged; no workspace transaction was applied."
			push_error(last_error)
			return
		changed.append(entry)
	applied = false

func redo() -> void:
	if not matches(true):
		last_error = "Rust redo blocked: a target changed or closed."
		push_error(last_error)
		return
	var changed: Array[Dictionary] = []
	for entry in entries:
		entry.editor.redo()
		if entry.editor.text != entry.after:
			entry.editor.undo()
			for previous in changed:
				previous.editor.undo()
			last_error = "Rust redo history diverged; no workspace transaction was applied."
			push_error(last_error)
			return
		changed.append(entry)
	applied = true
