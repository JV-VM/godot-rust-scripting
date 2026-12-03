#!/usr/bin/env python3
"""Check individual native virtuals via their public Godot entry points."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from qualification_common import Fixture, write_json

# Each value is deliberately non-default wherever the public API accepts it.
# A native canvas item supplies an opaque handle. The probe calls the
# extension objects only in a disposable MainLoop without SceneTree worlds.
VALUES = {
    'int': ('i64', '37', '37'),
    'bool': ('bool', 'true', 'true'),
    'float': ('f64', '0.375', '0.375'),
    'String': ('GString', 'GString::from("rust-proof")', '"rust-proof"'),
    'StringName': ('StringName', 'StringName::from("rust-proof")', '&"rust-proof"'),
    'RID': ('Rid', 'self.proof_rid.unwrap_or(Rid::Invalid)', 'proof_rid'),
    'Vector2': ('Vector2', 'Vector2::new(2.0, 3.0)', 'Vector2(2, 3)'),
    'Vector3': ('Vector3', 'Vector3::new(2.0, 3.0, 4.0)', 'Vector3(2, 3, 4)'),
    'Vector2i': ('Vector2i', 'Vector2i::new(2, 3)', 'Vector2i(2, 3)'),
    'Vector3i': ('Vector3i', 'Vector3i::new(2, 3, 4)', 'Vector3i(2, 3, 4)'),
    'Transform2D': ('Transform2D', 'Transform2D::from_angle_origin(0.0, Vector2::new(2.0, 3.0))',
                    'Transform2D(0.0, Vector2(2, 3))'),
    'Transform3D': ('Transform3D', 'Transform3D::new(Basis::IDENTITY, Vector3::new(2.0, 3.0, 4.0))',
                    'Transform3D(Basis(), Vector3(2, 3, 4))'),
    'Basis': ('Basis', 'Basis::from_scale(Vector3::new(2.0, 3.0, 4.0))',
              'Basis(Vector3(2, 0, 0), Vector3(0, 3, 0), Vector3(0, 0, 4))'),
    'AABB': ('Aabb', 'Aabb::new(Vector3::new(2.0, 3.0, 4.0), Vector3::new(5.0, 6.0, 7.0))',
             'AABB(Vector3(2, 3, 4), Vector3(5, 6, 7))'),
    'Callable': ('Callable', 'self.proof_callback.clone().unwrap_or_else(Callable::invalid)', 'proof_callback'),
    'typedarray::Vector2i': ('Array<Vector2i>', 'Array::<Vector2i>::from(&[Vector2i::new(2, 3)][..])',
                             'proof_vectors'),
    'typedarray::RID': ('Array<Rid>', 'Array::<Rid>::from(&[self.proof_rid.unwrap_or(Rid::Invalid)][..])',
                         'proof_handles'),
    'Rect2': ('Rect2', 'Rect2::new(Vector2::new(2.0, 3.0), Vector2::new(8.0, 9.0))',
              'Rect2(2, 3, 8, 9)'),
    'Color': ('Color', 'Color::from_rgba(0.25, 0.5, 0.75, 1.0)', 'Color(0.25, 0.5, 0.75, 1)'),
    'Array': ('godot::builtin::VarArray', 'godot::builtin::VarArray::from(&[23_i64.to_variant()][..])', '[23]'),
    'Dictionary': ('godot::builtin::VarDictionary', 'godot::builtin::VarDictionary::from_iter([("sample".to_variant(), 23_i64.to_variant())])', '{"sample": 23}'),
    'PackedInt64Array': ('PackedInt64Array', 'PackedInt64Array::from(&[5_i64, 7][..])', 'PackedInt64Array([5, 7])'),
    'Variant': ('Variant', 'GString::from("rust-value").to_variant()', '"rust-value"'),
    'PackedInt32Array': ('PackedInt32Array', 'PackedInt32Array::from(&[5, 7][..])', 'PackedInt32Array([5, 7])'),
    'PackedByteArray': ('PackedByteArray', 'PackedByteArray::from(&[5, 7][..])', 'PackedByteArray([5, 7])'),
    'PackedStringArray': ('PackedStringArray', 'PackedStringArray::from(&[GString::from("rust")][..])',
                          'PackedStringArray(["rust"])'),
}
OBJECTS = {
    'Object': 'Object',
    'Image': 'Image',
    'Material': 'Material',
    'PhysicsDirectSpaceState2D': 'PhysicsDirectSpaceState2D',
    'PhysicsDirectSpaceState3D': 'PhysicsDirectSpaceState3D',
    'PhysicsDirectBodyState2D': 'PhysicsDirectBodyState2D',
    'PhysicsDirectBodyState3D': 'PhysicsDirectBodyState3D',
    'PhysicsServer3DRenderingServerHandler': 'PhysicsServer3DRenderingServerHandler',
    'VideoStreamPlayback': 'VideoStreamPlayback',
    'WebRTCDataChannel': 'WebRtcDataChannel',
}
for name, rust_class in OBJECTS.items():
    rust_type = f'Option<Gd<godot::classes::{rust_class}>>'
    VALUES[name] = (
        rust_type,
        f'self.objects.get("{name}").unwrap().to::<{rust_type}>()',
        f'proof_objects["{name}"]',
    )

for name, rust_type in [('Image', 'Gd<godot::classes::Image>'), ('Array', 'godot::builtin::VarArray')]:
    key = 'typedarray::' + name
    VALUES[key] = (
        f'Array<{rust_type}>',
        f'self.objects.get("{key}").unwrap().to::<Array<{rust_type}>>()',
        f'proof_objects["{key}"]',
    )

# Godot binds the layered type as an enum on the public side and an int
# in the extension virtual. Use a real enum member for the two signatures.
ENUM_INT_ENTRY = 'TextureLayered._get_layered_type'

BASES = {
    'PhysicsServer2DExtension', 'PhysicsServer3DExtension',
    'PhysicsDirectBodyState2DExtension', 'PhysicsDirectBodyState3DExtension',
    'TextServerExtension', 'Texture2D', 'Texture3D', 'TextureLayered', 'StreamPeerExtension',
    'PacketPeerExtension', 'StyleBox', 'Mesh', 'MultiplayerPeerExtension',
    'WebRTCDataChannelExtension', 'WebRTCPeerConnectionExtension',
    'PhysicsServer3DRenderingServerHandler', 'VideoStream',
}

# A separate measured window surrounds each call, including the observed
# argument check and the result. A native error belongs to that case only.
PROBE = r'''extends MainLoop

var proof_rid: RID
var proof_vectors: Array[Vector2i] = [Vector2i(2, 3)]
var proof_handles: Array[RID] = []
var proof_inputs: Array
var proof_names = PackedStringArray(["proof_rid", "proof_callback", "proof_vectors", "proof_handles", "proof_objects"])

func run_case(instance, entry):
    instance.set("observed", "")
    instance.set("visits", 0)
    var arguments = []
    for expression in entry.arguments:
        var value = Expression.new()
        if value.parse(expression, proof_names) != OK:
            return "input expression did not parse: " + expression
        arguments.append(value.execute(proof_inputs))
        if value.has_execute_failed():
            return "input expression did not evaluate: " + expression
    var answer = instance.callv(entry.method, arguments)
    if instance.get("observed") != entry.id or instance.get("visits") != 1:
        return "native hook did not receive the expected arguments"
    if entry.returns == "":
        return "ok" if answer == null else "void call returned a value"
    var expected = Expression.new()
    if expected.parse(entry.returns, proof_names) != OK:
        return "result expression did not parse"
    var value = expected.execute(proof_inputs)
    if expected.has_execute_failed() or typeof(answer) != typeof(value) or answer != value:
        return "native result differs: " + str(answer)
    if value is Array and not answer.is_same_typed(value):
        return "native array element type differs"
    return "ok"

func _initialize():
    proof_rid = RenderingServer.canvas_item_create()
    if not proof_rid.is_valid():
        push_error("Native forwarding requires a valid borrowed rendering RID")
        return
    proof_handles.append(proof_rid)
    var callback = Callable(self, "_process")
    var image = Image.create_empty(2, 3, false, Image.FORMAT_RGBA8)
    var image_array: Array[Image] = [image]
    var nested = Array([[23]], TYPE_ARRAY, &"", null)
    var objects = {
        "Object": image, "Image": image, "Material": StandardMaterial3D.new(),
        "PhysicsDirectSpaceState2D": RustPhysicsSpace2D.new(),
        "PhysicsDirectSpaceState3D": RustPhysicsSpace3D.new(),
        "PhysicsDirectBodyState2D": ClassDB.instantiate(&"PhysicsDirectBodyState2DExtension"),
        "PhysicsDirectBodyState3D": ClassDB.instantiate(&"PhysicsDirectBodyState3DExtension"),
        "PhysicsServer3DRenderingServerHandler": ClassDB.instantiate(&"PhysicsServer3DRenderingServerHandler"),
        "VideoStreamPlayback": ClassDB.instantiate(&"VideoStreamPlayback"),
        "WebRTCDataChannel": ClassDB.instantiate(&"WebRTCDataChannelExtension"),
        "typedarray::Image": image_array,
        "typedarray::Array": nested,
    }
    proof_inputs = [proof_rid, callback, proof_vectors, proof_handles, objects]
    var groups = JSON.parse_string(FileAccess.get_file_as_string("res://cases.json"))
    for group in groups:
        if not ClassDB.can_instantiate(group.base):
            print("FORWARDING_UNAVAILABLE " + group.base)
            continue
        var script = load(group.source)
        var errors = script.native_contract_errors()
        if not errors.is_empty():
            print("FORWARDING_DECLARATION_ERROR " + group.base + ": " + str(errors))
            continue
        var instance = ClassDB.instantiate(group.base)
        instance.set_script(script)
        instance.install_proof_inputs(proof_rid, callback, objects)
        for entry in group.entries:
            print("FORWARDING_BEGIN " + entry.id)
            var status = run_case(instance, entry)
            print("FORWARDING_RESULT " + JSON.stringify({"id": entry.id, "status": status}))
        if not instance is RefCounted:
            instance.free()
    for value in objects.values():
        if value is Object and is_instance_valid(value) and not value is RefCounted:
            value.free()
    RenderingServer.free_rid(proof_rid)
    print("FORWARDING_DONE")

# End on the first iteration. The fixed clock is shorter than a physics step.
func _process(_delta: float) -> bool:
    return true
'''


def signature(method):
    return [arg['type'] for arg in method.get('arguments', [])], method.get('return_value', {}).get('type', 'void')


def discover(rows, api):
    """Propose same-signature entry points from the pinned engine API dump."""
    classes = {row['name']: row for row in api['classes']}
    enum_values = {enum['name']: enum['values'] for enum in api.get('global_enums', [])}
    for cls in [*api['classes'], *api['builtin_classes']]:
        enum_values.update({cls['name'] + '.' + enum['name']: enum['values']
                            for enum in cls.get('enums', [])})
    cases = []
    for row in rows:
        base, virtual = row['id'].split('.', 1)
        if base not in BASES or row['rust_api'] != '#[virtual_method]' or not row['requirement'].startswith('mandatory'):
            continue
        public = virtual.removeprefix('_')
        owner = base
        while owner:
            methods = classes[owner].get('methods', [])
            binding = next((m for m in methods if m['name'] == public and not m.get('is_virtual') and not m.get('is_static')), None)
            if binding:
                break
            owner = classes[owner].get('inherits')
        arguments, result = signature(row['signature'])
        if not owner:
            continue
        sample = {}
        if row['id'] == ENUM_INT_ENTRY and signature(binding) == ([], 'enum::TextureLayered.LayeredType'):
            sample['int'] = 1
        elif signature(binding) != (arguments, result):
            continue
        for type_name in [*arguments, result]:
            if type_name.startswith(('enum::', 'bitfield::')):
                values = enum_values.get(type_name.split('::', 1)[1], [])
                if values:
                    sample[type_name] = next((v['value'] for v in values if v['value'] > 0), values[0]['value'])
        if all(t in VALUES or t in sample for t in [*arguments, result] if t != 'void'):
            cases.append({'id': row['id'], 'method': public, 'enum_values': sample})
    return cases


def value(type_name, samples, position=None):
    if type_name in samples:
        number = str(samples[type_name])
        return 'i64', number, number
    if position is not None:
        if type_name == 'int':
            number = str(37 + position)
            return 'i64', number, number
        if type_name == 'float':
            number = str((3 + position) / 8)
            return 'f64', number, number
        if type_name == 'bool':
            literal = 'true' if position % 2 == 0 else 'false'
            return 'bool', literal, literal
        if type_name == 'String':
            text = json.dumps(f'rust-proof-{position}')
            return 'GString', f'GString::from({text})', text
    if type_name in VALUES:
        return VALUES[type_name]
    number = str(samples[type_name])
    return 'i64', number, number


def write_cases(fixture, rows, cases):
    groups = {}
    for case in cases:
        identity = case['id']
        row = rows[identity]
        base, virtual = identity.split('.', 1)
        if not all(re.fullmatch(r'[A-Za-z0-9_]+', name) for name in (base, virtual, case['method'])):
            raise ValueError(f'Unexpected method name in {case}')
        if case['method'] == virtual:
            raise ValueError(f'Direct virtual calls are not native evidence: {identity}')
        arguments, result = signature(row['signature'])
        samples = case.get('enum_values', {})
        rust_args, godot_args, checks = [], [], []
        for index, type_name in enumerate(arguments):
            rust_type, rust_value, godot_value = value(type_name, samples, index)
            name = f'arg{index}'
            rust_args.append(f'{name}: {rust_type}')
            godot_args.append(godot_value)
            checks.append(f'{name} == {rust_value}')
        if result == 'void':
            rust_return, rust_value, godot_return = '', '', ''
        else:
            rust_type, rust_value, godot_return = value(result, samples)
            rust_return = ' -> ' + rust_type
        arguments = ', '.join(['&mut self', *rust_args])
        guard = ' && '.join(checks) if checks else 'true'
        body = (f'#[virtual_method]\nfn {virtual}({arguments}){rust_return} {{\n'
                f'  if {guard} {{ self.observed = "{identity}".into(); self.visits += 1; }}\n  {rust_value}\n}}\n')
        group = groups.setdefault(base, {'base': base, 'entries': [], 'bodies': []})
        group['entries'].append({'id': identity, 'method': case['method'],
                                 'arguments': godot_args, 'returns': godot_return})
        group['bodies'].append(body)
    for base, group in groups.items():
        filename = f'forwarding_{base.lower()}.rs'
        fixture.write(filename, f'''// godot-rust-script
// godot-rust-base: {base}
use godot::prelude::*;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script {{
    #[export] observed: GString,
    #[export] visits: i64,
    proof_rid: Option<Rid>,
    proof_callback: Option<Callable>,
    objects: godot::builtin::VarDictionary,
}}
#[crate::rust_script(fields)]
impl Script {{
    #[func]
    fn install_proof_inputs(&mut self, rid: Rid, callback: Callable, objects: godot::builtin::VarDictionary) {{
        self.proof_rid = Some(rid);
        self.proof_callback = Some(callback);
        self.objects = objects;
    }}
{"".join(group.pop('bodies'))}
}}
''')
        group['source'] = f'res://{filename}'
    fixture.write('cases.json', json.dumps(list(groups.values())))
    fixture.write('probe.gd', PROBE)


def observe(output):
    results = {}
    active = None
    errors = []
    for line in output.splitlines():
        if line.startswith('FORWARDING_BEGIN '):
            active = line.removeprefix('FORWARDING_BEGIN ')
            errors = []
        elif line.startswith(('ERROR:', 'SCRIPT ERROR:')):
            if not active:
                raise RuntimeError(f'Unexpected engine error outside an observation: {line}')
            errors.append(line)
        elif line.startswith('FORWARDING_RESULT '):
            row = json.loads(line.removeprefix('FORWARDING_RESULT '))
            if row['id'] != active or active in results:
                raise RuntimeError(f'Invalid observation boundaries: {row}')
            results[active] = row['status'] if not errors else ' | '.join(errors)
            active = None
    if 'FORWARDING_DONE' not in output or active:
        raise RuntimeError('The native forwarding probe did not finish')
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--discover-api', type=Path, help='Experimental API intersection; emits observations without contract approval')
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    matrix = json.loads((fixture.addon/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
    rows = {row['id']:row for row in matrix['rows']}
    cases = (discover(rows.values(), json.loads(arguments.discover_api.read_text(encoding='utf-8')))
             if arguments.discover_api else json.loads((fixture.addon/'ci/native-forwarding-probes.json').read_text(encoding='utf-8')))
    write_cases(fixture, rows, cases)
    fixture.build()
    output = fixture.run('native-forwarding', [fixture.godot, '--headless', '--fixed-fps', '1000', '--path', str(fixture.project),
                                               '--script', 'res://probe.gd'], timeout=120)
    results = observe(output)
    passed = [case for case in cases if results.get(case['id']) == 'ok']
    failed = {case['id']:results.get(case['id'], 'no native observation') for case in cases
              if results.get(case['id']) != 'ok'}
    if arguments.discover_api:
        write_json(fixture.root/'observations.json', {'passed':passed, 'failed':failed})
        print(f'{len(passed)} individual paths worked; {len(failed)} need investigation')
        return
    checks = [f'native-forwarding:{case["id"]}' for case in passed]
    write_json(fixture.root/'result.json', {'status':'fail' if failed else 'pass',
        'provenance':fixture.provenance, 'checks':checks, 'failed':failed,
        'contract_assertions':[{'id':case['id'], 'status':'pass', 'delivery':'engine',
                                'checks':[f'native-forwarding:{case["id"]}'], 'observed_calls':1}
                               for case in passed]})
    if failed:
        raise RuntimeError(f'{len(failed)} native forwarding contracts failed: {failed}')
    print(f'{len(passed)} native forwarding contracts passed individually')


if __name__ == '__main__':
    main()
