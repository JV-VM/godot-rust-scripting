#!/usr/bin/env python3
"""Reproduce pointer marshalling and check all 23 mandatory buffer guards in Godot.

Guard evidence is deliberately not contract approval: no native buffer is read or
written, and no integer Variant is ever interpreted as a pointer.
"""
import argparse
import json
from pathlib import Path

from qualification_common import ADDON, Fixture, write_json


def rust_type(name):
    if '*' in name or name == 'int' or name.startswith(('enum::', 'bitfield::')):
        return 'i64'
    return {'void': 'Variant', 'float': 'f64', 'bool': 'bool', 'RID': 'Rid',
            'Image': 'Gd<godot::classes::Image>'}.get(name, name)


def guarded_source(row):
    base, method = row['id'].split('.')
    signature = row['signature']
    infos = ','.join('PropertyInfo::new_var::<' + rust_type(a['type']) + '>(' + json.dumps(a['name']) + ')'
                     for a in signature.get('arguments', []))
    result = rust_type(signature.get('return_value', {}).get('type', 'void'))
    return f'''// godot-rust-script
// godot-rust-base: {base}
use godot::prelude::*;
use godot::register::info::PropertyInfo;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script {{
 fn native_virtuals(&self)->Vec<&'static str>{{vec![{json.dumps(method)}]}}
 fn method_argument_info(&self,_name:&str)->Option<Vec<PropertyInfo>>{{Some(vec![{infos}])}}
 fn method_return_info(&self,_name:&str)->Option<PropertyInfo>{{Some(PropertyInfo::new_var::<{result}>("return"))}}
}}
'''


def opaque_ray_source(dimension):
    # Legacy dynamic methods can observe Variants, but receive no authority to
    # dereference the opaque value. Return a miss so the engine never reads the
    # unmodified ray output buffer.
    count = 7 if dimension == 2 else 9
    names = ','.join(json.dumps('arg' + str(i)) for i in range(count))
    return f'''// godot-rust-script
// godot-rust-base: PhysicsDirectSpaceState{dimension}DExtension
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{{RustObjectScript,ScriptMethod}};
#[derive(Default)]pub struct Script {{calls:i64,opaque_type:i64}}
impl RustObjectScript for Script {{
 crate::rust_script_properties!(calls:i64,opaque_type:i64);
 fn methods(&self)->Vec<ScriptMethod>{{vec![ScriptMethod{{name:"_intersect_ray",arguments:&[{names}]}}]}}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,args:&[&Variant])->Option<Variant>{{
  if name!="_intersect_ray"{{return None;}}
  self.calls+=1;self.opaque_type=args.last().unwrap().get_type().ord() as i64;
  Some(false.to_variant())
 }}
}}
'''


PROBE = r'''extends SceneTree
func _initialize():run.call_deferred()
func run():
 var records=JSON.parse_string(FileAccess.get_file_as_string("res://buffer-guards.json"))
 for record in records:
  var script=load(record.path)
  var errors=script.native_contract_errors()
  if script.can_instantiate() or errors.size()!=record.errors.size():
   push_error("Buffer guard mismatch: "+record.id+" "+str(errors));quit(1);return
  for expected in record.errors:
   if not errors.has(expected):push_error("Buffer signature drift: "+record.id+" "+expected);quit(1);return
  print("BUFFER_GUARD "+record.id)
 var space2=PhysicsDirectSpaceState2DExtension.new();space2.set_script(load("res://opaque2.rs"))
 var miss2=space2.intersect_ray(PhysicsRayQueryParameters2D.create(Vector2.ZERO,Vector2.ONE))
 if not miss2.is_empty() or space2.get("calls")!=1 or space2.get("opaque_type")!=TYPE_INT:
  push_error("2D native opaque pointer reproduction failed");quit(1);return
 space2.free()
 var space3=PhysicsDirectSpaceState3DExtension.new();space3.set_script(load("res://opaque3.rs"))
 var miss3=space3.intersect_ray(PhysicsRayQueryParameters3D.create(Vector3.ZERO,Vector3.ONE))
 if not miss3.is_empty() or space3.get("calls")!=1 or space3.get("opaque_type")!=TYPE_INT:
  push_error("3D native opaque pointer reproduction failed");quit(1);return
 space3.free()
 print("NATIVE_BUFFER_GUARDS_PASS");quit(0)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    rows = [r for r in json.loads((ADDON / 'ci/script-contract-matrix.json').read_text(encoding='utf-8'))['rows']
            if r['classification'] == 'native_virtual' and r['engine_required'] and any('*' in kind for kind in [a['type'] for a in r['signature'].get('arguments',[])]+[r['signature'].get('return_value',{}).get('type','void')])]
    if len(rows) != 23:
        raise RuntimeError('Review native buffer inventory: expected 23 mandatory interfaces')
    f = Fixture(args.output)
    try:
        records = []
        for i, row in enumerate(rows):
            path = f'buffer_{i}.rs'
            f.write(path, guarded_source(row))
            method = row['id'].split('.')[1]
            errors = [f'{method} argument {index} requires native {a["type"]}'
                      for index, a in enumerate(row['signature'].get('arguments', []), 1) if '*' in a['type']]
            result = row['signature'].get('return_value', {}).get('type', 'void')
            if '*' in result:
                errors.append(f'{method} must return native {result}')
            records.append({'id': row['id'], 'path': 'res://' + path, 'errors': errors})
        f.write('buffer-guards.json', json.dumps(records))
        for dimension in [2, 3]:
            f.write(f'opaque{dimension}.rs', opaque_ray_source(dimension))
        f.write('probe.gd', PROBE)
        f.build()
        output = f.run('runtime', [f.godot, '--headless', '--path', str(f.project), '--script', 'res://probe.gd'])
        if 'NATIVE_BUFFER_GUARDS_PASS' not in output or 'ERROR:' in output:
            raise RuntimeError(output[-6000:])
        if output.count('\nBUFFER_GUARD ') != 23:
            raise RuntimeError('Missing individual guard observations')
        write_json(f.root / 'result.json', {'status': 'pass', 'provenance': f.provenance,
                   'checks': ['23-mandatory-pointer-signatures-rejected', 'native-2d-ray-opaque-int', 'native-3d-ray-opaque-int'],
                   'guarded_interfaces': records, 'contract_assertions': [],
                   'remaining': 'Generic Variant declarations remain rejected for all 23 pointer signatures. Dedicated native proxy/factory implementations have separate tests; integer marshalling supplies no buffer authority.'})
        print('23 buffer guards and actual 2D/3D opaque-pointer delivery PASS; no interface approval claimed')
    except Exception as error:
        write_json(f.root / 'result.json', {'status': 'fail', 'provenance': f.provenance, 'error': str(error)})
        raise


if __name__ == '__main__':
    main()
