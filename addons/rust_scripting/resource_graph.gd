@tool
extends RefCounted
## Explicit Resource graph format. Nodes/containers are interned by identity,
## allocated before linking, and script types are installed before typed arrays.
## Native .tres/.res serialization is not intercepted or changed.

const MAGIC = "RUSTGRAPH1\n"
const MAX_BYTES = 64 * 1024 * 1024
const MAX_NODES = 4096
const MAX_EDGES = 100000

static func _fail(state: Dictionary, message: String):
	if state.error.is_empty():
		state.error = message
		push_error("Rust resource graph: " + message)

static func _script_path(script, state: Dictionary) -> String:
	if script == null:
		return ""
	if not script is Script or script.resource_path.is_empty():
		_fail(state, "Scripts must have a saved resource path")
		return ""
	return script.resource_path

static func _type_spec(type: int, class_name_value: StringName, script, state: Dictionary) -> Dictionary:
	return {"type": type, "class": String(class_name_value), "script": _script_path(script, state)}

static func _value(value, state: Dictionary) -> Dictionary:
	state.edges += 1
	if state.edges > MAX_EDGES:
		_fail(state, "Graph exceeds the edge limit")
		return {}
	var kind = typeof(value)
	if kind in [TYPE_CALLABLE, TYPE_SIGNAL, TYPE_RID]:
		_fail(state, "Callables, signals and RIDs are runtime values")
		return {}
	if kind == TYPE_OBJECT and value != null and not value is Resource:
		_fail(state, "Only Resource objects can be persisted")
		return {}
	if value == null or kind not in [TYPE_ARRAY, TYPE_DICTIONARY, TYPE_OBJECT]:
		return {"value": value}
	for i in range(state.seen.size()):
		if is_same(state.seen[i], value):
			return {"ref": i}
	if state.seen.size() >= MAX_NODES:
		_fail(state, "Graph exceeds the node limit")
		return {}
	var index = state.seen.size()
	state.seen.append(value)
	state.nodes.append({})
	return {"ref": index}

static func encode(root: Resource) -> PackedByteArray:
	if root == null or root.get_class() != "Resource":
		push_error("Rust resource graph: root must be a plain/scripted Resource")
		return PackedByteArray()
	var state = {"error": "", "edges": 0, "seen": [], "nodes": []}
	var root_ref = _value(root, state)
	var index = 0
	while index < state.seen.size() and state.error.is_empty():
		var value = state.seen[index]
		var record = {}
		if value is Array:
			record = {"kind": "array", "type": _type_spec(value.get_typed_builtin(), value.get_typed_class_name(), value.get_typed_script(), state), "items": []}
			for item in value:
				record.items.append(_value(item, state))
		elif value is Dictionary:
			record = {"kind": "dictionary", "key": _type_spec(value.get_typed_key_builtin(), value.get_typed_key_class_name(), value.get_typed_key_script(), state), "value": _type_spec(value.get_typed_value_builtin(), value.get_typed_value_class_name(), value.get_typed_value_script(), state), "items": []}
			for key in value:
				if key is Array or key is Dictionary:
					_fail(state, "Mutable containers cannot be graph dictionary keys")
					break
				record.items.append([_value(key, state), _value(value[key], state)])
		elif value is Script or value.get_class() != "Resource":
			if value.resource_path.is_empty():
				_fail(state, "Native Resource subclasses require an external saved path")
				break
			record = {"kind": "external", "path": value.resource_path}
		else:
			record = {"kind": "resource", "script": _script_path(value.get_script(), state), "properties": []}
			for property in value.get_property_list():
				if property.usage & PROPERTY_USAGE_STORAGE and property.name != "script":
					record.properties.append([String(property.name), _value(value.get(property.name), state)])
		state.nodes[index] = record
		index += 1
	if not state.error.is_empty():
		return PackedByteArray()
	var bytes = MAGIC.to_utf8_buffer()
	bytes.append_array(var_to_bytes({"schema": 1, "root": root_ref, "nodes": state.nodes}))
	if bytes.size() > MAX_BYTES:
		_fail(state, "Graph exceeds the file size limit")
		return PackedByteArray()
	return bytes

static func _valid_type(spec) -> bool:
	if not (spec is Dictionary and spec.get("type") is int and spec.type >= TYPE_NIL and spec.type < TYPE_MAX and spec.get("class") is String and spec.get("script") is String):
		return false
	if spec.type != TYPE_OBJECT:
		return spec["class"].is_empty() and spec.script.is_empty()
	return spec["class"].is_empty() or ClassDB.class_exists(spec["class"])

static func _valid_value(value, count: int) -> bool:
	if not value is Dictionary or value.size() != 1:
		return false
	if value.has("ref"):
		return value.ref is int and value.ref >= 0 and value.ref < count
	return value.has("value") and typeof(value.value) not in [TYPE_OBJECT, TYPE_ARRAY, TYPE_DICTIONARY, TYPE_RID, TYPE_CALLABLE, TYPE_SIGNAL]

static func _references(node: Dictionary) -> Array:
	var result = []
	match node.kind:
		"resource":
			for pair in node.properties:
				result.append(pair[1])
		"array":
			result = node.items
		"dictionary":
			for pair in node.items:
				result.append_array(pair)
	return result

static func _document(bytes: PackedByteArray):
	var prefix = MAGIC.to_utf8_buffer()
	if bytes.size() <= prefix.size() or bytes.size() > MAX_BYTES or bytes.slice(0, prefix.size()) != prefix:
		return null
	var document = bytes_to_var(bytes.slice(prefix.size()))
	if not document is Dictionary or document.get("schema") != 1 or not document.get("nodes") is Array:
		return null
	var count = document.nodes.size()
	if count < 1 or count > MAX_NODES or not _valid_value(document.get("root"), count) or not document.root.has("ref"):
		return null
	var edges = 0
	for node in document.nodes:
		if not node is Dictionary:
			return null
		match node.get("kind"):
			"resource":
				if not node.get("script") is String or not node.get("properties") is Array:
					return null
				var names = {}
				for pair in node.properties:
					if not pair is Array or pair.size() != 2 or not pair[0] is String or pair[0] == "script" or names.has(pair[0]) or not _valid_value(pair[1], count):
						return null
					names[pair[0]] = true
					edges += 1
			"array":
				if not _valid_type(node.get("type")) or not node.get("items") is Array:
					return null
				for item in node.items:
					if not _valid_value(item, count):
						return null
					edges += 1
			"dictionary":
				if not _valid_type(node.get("key")) or not _valid_type(node.get("value")) or not node.get("items") is Array:
					return null
				for pair in node.items:
					if not pair is Array or pair.size() != 2 or not _valid_value(pair[0], count) or not _valid_value(pair[1], count):
						return null
					edges += 2
			"external":
				if not node.get("path") is String or node.path.is_empty():
					return null
			_:
				return null
		if edges > MAX_EDGES:
			return null
	if document.nodes[document.root.ref].kind != "resource":
		return null
	# Files emitted by encode contain only reachable nodes. Reject orphan
	# cycles before allocation so malformed files cannot retain hidden graphs.
	var reachable = {document.root.ref: true}
	var pending = [document.root.ref]
	var cursor = 0
	while cursor < pending.size():
		for value in _references(document.nodes[pending[cursor]]):
			if value.has("ref") and not reachable.has(value.ref):
				reachable[value.ref] = true
				pending.append(value.ref)
		cursor += 1
	if reachable.size() != count:
		return null
	return document

static func _read(value: Dictionary, values: Array):
	return values[value.ref] if value.has("ref") else value.value

static func _type_script(spec: Dictionary):
	return null if spec.script.is_empty() else ResourceLoader.load(spec.script)

static func _accept(spec: Dictionary, value) -> bool:
	if spec.type == TYPE_NIL:
		return true
	if spec.type == TYPE_OBJECT:
		if value == null:
			return true
		if not value is Object or (not spec["class"].is_empty() and not value.is_class(spec["class"])):
			return false
		return spec.script.is_empty() or is_instance_of(value, _type_script(spec))
	return typeof(value) == spec.type

static func _release(values: Array, owned: Array):
	# Owned graph resources are plain Resource + script. Detaching drops their
	# script fields; clearing owned containers breaks strongly connected edges.
	for value in owned:
		if value is Resource:
			value.set_script(null)
			for property in value.get_property_list():
				if String(property.name).begins_with("metadata/"):
					value.set_meta(String(property.name).trim_prefix("metadata/"), null)
	for value in values:
		if value is Array or value is Dictionary:
			value.clear()

static func _failed(values: Array, owned: Array, message: String):
	_release(values, owned)
	push_error("Rust resource graph: " + message)
	return null

static func _same_stored(actual, expected) -> bool:
	if typeof(expected) in [TYPE_OBJECT, TYPE_ARRAY, TYPE_DICTIONARY]:
		return is_same(actual, expected)
	# Preserve non-finite scalar/packed values, whose ordinary equality fails.
	return var_to_bytes(actual) == var_to_bytes(expected)

static func _identical_empty_default(actual, expected, reference: Dictionary, incoming: Array[int]) -> bool:
	# The editor's GDScript placeholder may keep its own empty default instead
	# of storing a value-equal container. Only a leaf with a single incoming
	# edge can accept this replacement without dropping an alias or cycle.
	if incoming.is_empty() or not reference.has("ref") or incoming[reference.ref] != 1:
		return false
	if typeof(actual) != typeof(expected) or typeof(expected) not in [TYPE_ARRAY, TYPE_DICTIONARY]:
		return false
	return actual.is_empty() and expected.is_empty() and var_to_bytes(actual) == var_to_bytes(expected)

static func decode(bytes: PackedByteArray):
	var document = _document(bytes)
	if document == null:
		push_error("Rust resource graph: invalid document")
		return null
	var values = []
	var owned = []
	var incoming: Array[int] = []
	if Engine.is_editor_hint():
		incoming.resize(document.nodes.size())
		for record in document.nodes:
			for edge in _references(record):
				if edge.has("ref"):
					incoming[edge.ref] += 1
	values.resize(document.nodes.size())
	# Allocate Resources first. No graph edge is linked during this phase.
	for i in range(values.size()):
		var node = document.nodes[i]
		if node.kind == "resource":
			values[i] = Resource.new()
			owned.append(values[i])
		elif node.kind == "external":
			values[i] = ResourceLoader.load(node.path)
			if values[i] == null:
				return _failed(values, owned, "missing external resource")
	# Attach every script before constructing typed object containers.
	for i in range(values.size()):
		var node = document.nodes[i]
		if node.kind == "resource" and not node.script.is_empty():
			var script = ResourceLoader.load(node.script)
			if not script is Script:
				return _failed(values, owned, "missing resource script")
			if script.get_instance_base_type() != &"Resource":
				return _failed(values, owned, "resource script requires another native base")
			values[i].set_script(script)
			if values[i].get_script() != script or not script.instance_has(values[i]):
				return _failed(values, owned, "resource script could not create an instance")
	for i in range(values.size()):
		var node = document.nodes[i]
		if node.kind == "array":
			if not node.type.script.is_empty() and not _type_script(node.type) is Script:
				return _failed(values, owned, "invalid typed array script")
			values[i] = [] if node.type.type == TYPE_NIL else Array([], node.type.type, StringName(node.type["class"]), _type_script(node.type))
		elif node.kind == "dictionary":
			if (not node.key.script.is_empty() and not _type_script(node.key) is Script) or (not node.value.script.is_empty() and not _type_script(node.value) is Script):
				return _failed(values, owned, "invalid typed dictionary script")
			values[i] = Dictionary({}, node.key.type, StringName(node.key["class"]), _type_script(node.key), node.value.type, StringName(node.value["class"]), _type_script(node.value))
	# Identity is now stable for every owned node, including forward references.
	for i in range(values.size()):
		var node = document.nodes[i]
		if node.kind == "array":
			for item in node.items:
				var value = _read(item, values)
				if not _accept(node.type, value):
					return _failed(values, owned, "typed array element mismatch")
				values[i].append(value)
		elif node.kind == "dictionary":
			for pair in node.items:
				var key = _read(pair[0], values)
				var value = _read(pair[1], values)
				if key is Array or key is Dictionary or not _accept(node.key, key) or not _accept(node.value, value):
					return _failed(values, owned, "typed dictionary entry mismatch")
				values[i][key] = value
	for i in range(values.size()):
		var node = document.nodes[i]
		if node.kind != "resource":
			continue
		for pair in node.properties:
			var value = _read(pair[1], values)
			if pair[0].begins_with("metadata/"):
				var metadata_name = pair[0].trim_prefix("metadata/")
				if not metadata_name.is_valid_ascii_identifier() or value == null:
					return _failed(values, owned, "invalid stored metadata: " + metadata_name)
				values[i].set_meta(metadata_name, value)
				continue
			var properties = values[i].get_property_list().filter(func(p): return String(p.name) == pair[0])
			if properties.is_empty():
				return _failed(values, owned, "unknown stored property: " + pair[0])
			var info = properties[0]
			if not _accept({"type": info.type, "class": String(info.class_name), "script": ""}, value):
				return _failed(values, owned, "stored property type mismatch: " + pair[0])
			values[i].set(pair[0], value)
			var stored = values[i].get(pair[0])
			if not _same_stored(stored, value) and not _identical_empty_default(stored, value, pair[1], incoming):
				return _failed(values, owned, "stored property rejected or changed identity: " + pair[0])
	return values[document.root.ref]

static func dependencies(bytes: PackedByteArray, add_types: bool) -> PackedStringArray:
	var document = _document(bytes)
	if document == null:
		return PackedStringArray()
	# Selected-resource exports need the loader's native library as well as
	# the codec. Neither dependency is an authored property of the graph.
	var paths = {"res://addons/rust_scripting/resource_graph.gd": "Script",
		"res://addons/rust_scripting/rust_scripting.gdextension": "GDExtension"}
	for node in document.nodes:
		if node.kind == "resource" and not node.script.is_empty():
			paths[node.script] = "Script"
		elif node.kind == "external":
			paths[node.path] = "Resource"
		elif node.kind == "array" and not node.type.script.is_empty():
			paths[node.type.script] = "Script"
		elif node.kind == "dictionary":
			for spec in [node.key, node.value]:
				if not spec.script.is_empty():
					paths[spec.script] = "Script"
	var result = PackedStringArray()
	for path in paths:
		result.append(path + "::" + paths[path] if add_types else path)
	return result

static func _renamed(path: String, renames: Dictionary) -> String:
	if renames.has(path):
		return renames[path]
	var base = path.get_slice("::", 0)
	return String(renames[base]) + path.substr(base.length()) if renames.has(base) else path

static func rewrite_dependencies(bytes: PackedByteArray, renames: Dictionary) -> PackedByteArray:
	var document = _document(bytes)
	if document == null:
		return PackedByteArray()
	for node in document.nodes:
		if node.kind == "resource":
			node.script = _renamed(node.script, renames)
		elif node.kind == "external":
			node.path = _renamed(node.path, renames)
		elif node.kind == "array":
			node.type.script = _renamed(node.type.script, renames)
		elif node.kind == "dictionary":
			for spec in [node.key, node.value]:
				spec.script = _renamed(spec.script, renames)
	var result = MAGIC.to_utf8_buffer()
	result.append_array(var_to_bytes(document))
	return result if result.size() <= MAX_BYTES else PackedByteArray()
