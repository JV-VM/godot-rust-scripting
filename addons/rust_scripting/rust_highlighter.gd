@tool
extends EditorSyntaxHighlighter

# ScriptTextEditor expects an EditorSyntaxHighlighter. Assigning a plain
# CodeHighlighter to its CodeEdit crashes Godot 4.7 when the layout opens.
const KEYWORDS := [
	"as", "async", "await", "const", "crate", "dyn", "enum", "extern", "fn",
	"impl", "in", "let", "mod", "move", "mut", "pub", "ref", "self",
	"static", "struct", "super", "trait", "type", "unsafe", "use", "where",
	"true", "false",
]
const CONTROL_WORDS := [
	"break", "continue", "else", "for", "if", "loop", "match", "return", "while",
]

var _colors: Dictionary = {}
var _line_states: Dictionary = {}
var _semantic_lines: Dictionary = {}
var _semantic_key := ""


func set_semantic_tokens(tokens: Array, source: String) -> void:
	var key := "%s|%s" % [hash(source), hash(str(tokens))]
	if key == _semantic_key:
		return
	_semantic_key = key
	_semantic_lines.clear()
	var lines := source.split("\n")
	for token in tokens:
		var line := int(token.line)
		if line < 0 or line >= lines.size():
			continue
		var start := _utf16_index(lines[line], int(token.column))
		var finish := _utf16_index(lines[line], int(token.column) + int(token.length))
		if start < 0 or finish <= start:
			continue
		if not _semantic_lines.has(line):
			_semantic_lines[line] = []
		_semantic_lines[line].append({"start": start, "end": finish, "kind": String(token.kind)})
	clear_highlighting_cache()


func _utf16_index(source: String, column: int) -> int:
	var units := 0
	for index in range(source.length()):
		if units == column:
			return index
		units += 2 if source.unicode_at(index) > 0xffff else 1
		if units > column:
			return -1
	return source.length() if units == column else -1


func _get_name() -> String:
	return "Rust"


func _get_supported_languages() -> PackedStringArray:
	return PackedStringArray(["Rust"])


func _update_cache() -> void:
	_colors = {
		"text": _editor_color("text_color", Color(0.8, 0.8, 0.8)),
		"keyword": _editor_color("keyword_color", Color(0.8, 0.5, 1.0)),
		"control": _editor_color("control_flow_keyword_color", Color(1.0, 0.55, 0.6)),
		"type": _editor_color("base_type_color", Color(0.4, 0.75, 1.0)),
		"comment": _editor_color("comment_color", Color(0.55, 0.6, 0.6)),
		"string": _editor_color("string_color", Color(0.9, 0.75, 0.5)),
		"function": _editor_color("function_color", Color(0.5, 0.8, 1.0)),
		"number": _editor_color("number_color", Color(0.7, 0.8, 1.0)),
		"variable": _editor_color("member_variable_color", Color(0.8, 0.8, 0.8)),
	}
	_line_states.clear()


func _clear_highlighting_cache() -> void:
	_line_states.clear()


func _get_line_syntax_highlighting(line: int) -> Dictionary:
	var edit := get_text_edit()
	if edit == null or line < 0 or line >= edit.get_line_count():
		return {}
	if _colors.is_empty():
		_update_cache()
	var state := {"block_depth": 0, "raw_hashes": -1, "string": false}
	var first_uncached := line
	while first_uncached > 0:
		if _line_states.has(first_uncached - 1):
			state = _line_states[first_uncached - 1].duplicate()
			break
		first_uncached -= 1
	for previous in range(first_uncached, line):
		var scanned: Dictionary = _scan_line(edit.get_line(previous), state, false)
		state = scanned.state
		_line_states[previous] = state.duplicate()
	var result: Dictionary = _scan_line(edit.get_line(line), state, true)
	_line_states[line] = result.state.duplicate()
	var regions: Dictionary = result.regions
	for token in _semantic_lines.get(line, []):
		var color: Color = _semantic_color(token.kind)
		if color == Color.TRANSPARENT:
			continue
		var original: Color = _colors.text
		var first := int(token.start)
		var finish := int(token.end)
		var previous_boundary := -1
		for boundary in regions.keys():
			if int(boundary) <= finish and int(boundary) > previous_boundary:
				previous_boundary = int(boundary)
				original = regions[boundary].color
		for boundary in regions.keys():
			if int(boundary) > first and int(boundary) < finish:
				regions.erase(boundary)
		regions[first] = {"color": color}
		regions[finish] = {"color": original}
	return regions


func _semantic_color(kind: String) -> Color:
	if kind in ["type", "class", "struct", "enum", "interface", "typeParameter", "enumMember", "namespace"]:
		return _colors.type
	if kind in ["function", "method", "macro"]:
		return _colors.function
	if kind in ["keyword", "modifier"]:
		return _colors.keyword
	if kind in ["variable", "parameter", "property"]:
		return _colors.variable
	if kind == "string":
		return _colors.string
	if kind == "number":
		return _colors.number
	return Color.TRANSPARENT


func _scan_line(source: String, state: Dictionary, paint: bool) -> Dictionary:
	state = state.duplicate()
	var regions := {}
	if paint:
		var initial_color: Color = _colors.text
		if state.block_depth > 0:
			initial_color = _colors.comment
		elif state.raw_hashes >= 0 or state.string:
			initial_color = _colors.string
		regions[0] = {"color": initial_color}
	var i := 0
	while i < source.length():
		if state.block_depth > 0:
			if source.substr(i, 2) == "/*":
				state.block_depth += 1
				i += 2
			elif source.substr(i, 2) == "*/":
				state.block_depth -= 1
				i += 2
				if state.block_depth == 0:
					_region(regions, i, _colors.text, paint)
			else:
				i += 1
			continue
		if state.raw_hashes >= 0:
			var closing := "\"" + "#".repeat(state.raw_hashes)
			if source.substr(i, closing.length()) == closing:
				i += closing.length()
				state.raw_hashes = -1
				_region(regions, i, _colors.text, paint)
			else:
				i += 1
			continue
		if state.string:
			if source[i] == "\\":
				i += 2
			elif source[i] == "\"":
				i += 1
				state.string = false
				_region(regions, i, _colors.text, paint)
			else:
				i += 1
			continue
		if source.substr(i, 2) == "//":
			_region(regions, i, _colors.comment, paint)
			break
		if source.substr(i, 2) == "/*":
			_region(regions, i, _colors.comment, paint)
			state.block_depth = 1
			i += 2
			continue
		if source[i] == "r" and (i == 0 or not _identifier_at(source, i - 1)):
			var end_prefix := i + 1
			while end_prefix < source.length() and source[end_prefix] == "#":
				end_prefix += 1
			if end_prefix < source.length() and source[end_prefix] == "\"":
				_region(regions, i, _colors.string, paint)
				state.raw_hashes = end_prefix - i - 1
				i = end_prefix + 1
				continue
		if source[i] == "\"":
			_region(regions, i, _colors.string, paint)
			state.string = true
			i += 1
			continue
		if source[i] == "'":
			var quote_end := source.find("'", i + 1)
			if quote_end > i + 1 and quote_end <= i + 5:
				_region(regions, i, _colors.string, paint)
				i = quote_end + 1
				_region(regions, i, _colors.text, paint)
				continue
		if _digit_at(source, i):
			var end_number := i + 1
			while end_number < source.length() and (_identifier_at(source, end_number) or source[end_number] == "."):
				end_number += 1
			_region(regions, i, _colors.number, paint)
			_region(regions, end_number, _colors.text, paint)
			i = end_number
			continue
		if _identifier_at(source, i) and not _digit_at(source, i):
			var end_word := i + 1
			while end_word < source.length() and _identifier_at(source, end_word):
				end_word += 1
			var word := source.substr(i, end_word - i)
			var token_color: Color = _colors.text
			if CONTROL_WORDS.has(word):
				token_color = _colors.control
			elif KEYWORDS.has(word):
				token_color = _colors.keyword
			elif word[0] == word[0].to_upper() and word[0] != "_":
				token_color = _colors.type
			elif end_word < source.length() and source[end_word] == "(":
				token_color = _colors.function
			if token_color != _colors.text:
				_region(regions, i, token_color, paint)
				_region(regions, end_word, _colors.text, paint)
			i = end_word
			continue
		i += 1
	return {"regions": regions, "state": state}


func _region(regions: Dictionary, column: int, color: Color, paint: bool) -> void:
	if paint:
		regions[column] = {"color": color}


func _identifier_at(source: String, column: int) -> bool:
	var character := source.unicode_at(column)
	return character == 95 or (character >= 48 and character <= 57) \
		or (character >= 65 and character <= 90) or (character >= 97 and character <= 122)


func _digit_at(source: String, column: int) -> bool:
	var character := source.unicode_at(column)
	return character >= 48 and character <= 57


func _editor_color(name: String, fallback: Color) -> Color:
	var settings := EditorInterface.get_editor_settings()
	var key := "text_editor/theme/highlighting/" + name
	if settings.has_setting(key):
		var value = settings.get_setting(key)
		if value is Color:
			return value
	return fallback
