#!/usr/bin/env python3
"""Validate Rust Mesh virtuals through ImporterMesh and navigation geometry."""
import argparse
import json
from pathlib import Path

from qualification_common import Fixture, write_json


MESH = r'''// godot-rust-script
// godot-rust-base: Mesh
use godot::builtin::{VarArray, VarDictionary};
use godot::classes::Material;
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] surface: VarArray,
    #[export] blend: VarArray,
    #[export] format: i64,
    #[export] data: VarDictionary,
}

#[crate::rust_script(fields)]
impl Script {
    #[virtual_method]
    fn _get_surface_count(&self) -> i64 { 1 }

    #[virtual_method]
    fn _get_blend_shape_count(&self) -> i64 { 1 }

    #[virtual_method]
    fn _get_blend_shape_name(&self, index: i64) -> StringName {
        if index == 0 { return "rust_morph".into(); }
        StringName::default()
    }

    #[virtual_method]
    fn _surface_get_primitive_type(&self, index: i64) -> i64 {
        if index == 0 { return 3; }
        0
    }

    #[virtual_method]
    fn _surface_get_format(&self, index: i64) -> i64 {
        if index == 0 { return self.format; }
        0
    }

    #[virtual_method]
    fn _surface_get_array_len(&self, index: i64) -> i64 {
        if index == 0 {
            godot_print!("MESH_NATIVE vertex-count");
            return 3;
        }
        0
    }

    #[virtual_method]
    fn _surface_get_array_index_len(&self, index: i64) -> i64 {
        if index == 0 {
            godot_print!("MESH_NATIVE index-count");
            return 3;
        }
        0
    }

    #[virtual_method]
    fn _surface_get_arrays(&self, index: i64) -> VarArray {
        if index == 0 { return self.surface.clone(); }
        VarArray::new()
    }

    #[virtual_method]
    fn _surface_get_blend_shape_arrays(&self, index: i64) -> Array<VarArray> {
        if index == 0 { return Array::from(&[self.blend.clone()][..]); }
        Array::new()
    }

    #[virtual_method]
    fn _surface_get_lods(&self, index: i64) -> VarDictionary {
        if index == 0 { return self.data.clone(); }
        VarDictionary::new()
    }

    #[virtual_method]
    fn _surface_get_material(&self, _index: i64) -> Option<Gd<Material>> { None }
}
'''

PROBE = r'''extends SceneTree

func _initialize():
    var script = load("res://native_mesh.rs")
    var mesh = script.instantiate([])
    if not mesh is Mesh:
        push_error("Rust Mesh could not be created: " + str(script.native_contract_errors()))
        quit(1)
        return
    var vertices = PackedVector3Array([Vector3(1, 0, 0), Vector3(3, 0, 0), Vector3(1, 0, 2)])
    var surface = []
    surface.resize(Mesh.ARRAY_MAX)
    surface[Mesh.ARRAY_VERTEX] = vertices
    surface[Mesh.ARRAY_INDEX] = PackedInt32Array([0, 1, 2])
    mesh.surface = surface
    mesh.format = Mesh.ARRAY_FORMAT_VERTEX | Mesh.ARRAY_FORMAT_INDEX
    var blend = []
    blend.resize(Mesh.ARRAY_MAX)
    blend[Mesh.ARRAY_VERTEX] = PackedVector3Array([Vector3(1, 1, 0), Vector3(3, 1, 0), Vector3(1, 1, 2)])
    mesh.blend = blend
    mesh.data = {1.5: PackedInt32Array([0, 2, 1])}
    var imported = ImporterMesh.from_mesh(mesh)
    var instance = MeshInstance3D.new()
    instance.mesh = mesh
    var checks = {
        "blend-shape-count-on-native-mesh": imported.get_blend_shape_count() == 1 and instance.get_blend_shape_count() == 1,
        "blend-shape-name-on-native-mesh": imported.get_blend_shape_name(0) == &"rust_morph" and instance.find_blend_shape_by_name(&"rust_morph") == 0,
        "surface-primitive-preserved": imported.get_surface_count() == 1 and imported.get_surface_primitive_type(0) == Mesh.PRIMITIVE_TRIANGLES,
        "surface-flags-preserved": imported.get_surface_format(0) & Mesh.ARRAY_FORMAT_INDEX != 0,
        "surface-lod-preserved": imported.get_surface_lod_count(0) == 1 and is_equal_approx(imported.get_surface_lod_size(0, 0), 1.5) and imported.get_surface_lod_indices(0, 0) == PackedInt32Array([0, 2, 1]),
    }
    instance.free()
    var transform = Transform3D(Basis(), Vector3(7, 0, 9))
    var indexed = NavigationMeshSourceGeometryData3D.new()
    indexed.add_mesh(mesh, transform)
    checks["indexed-native-geometry"] = indexed.get_indices() == PackedInt32Array([0, 2, 1]) and         indexed.get_vertices() == PackedFloat32Array([8, 0, 9, 10, 0, 9, 8, 0, 11])
    mesh.format = Mesh.ARRAY_FORMAT_VERTEX
    surface[Mesh.ARRAY_INDEX] = null
    mesh.surface = surface
    var unindexed = NavigationMeshSourceGeometryData3D.new()
    unindexed.add_mesh(mesh, transform)
    checks["unindexed-native-geometry"] = unindexed.get_indices() == PackedInt32Array([0, 1, 2]) and         unindexed.get_vertices() == PackedFloat32Array([8, 0, 9, 8, 0, 11, 10, 0, 9])
    print("MESH_PROBE " + JSON.stringify(checks))
    quit(0)
'''

CHECKS = {
    '_get_blend_shape_count': 'blend-shape-count-on-native-mesh',
    '_get_blend_shape_name': 'blend-shape-name-on-native-mesh',
    '_surface_get_primitive_type': 'surface-primitive-preserved',
    '_surface_get_format': 'surface-flags-preserved',
    '_surface_get_lods': 'surface-lod-preserved',
    '_surface_get_array_index_len': 'indexed-native-geometry',
    '_surface_get_array_len': 'unindexed-native-geometry',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    fixture.write('native_mesh.rs', MESH)
    fixture.write('probe.gd', PROBE)
    fixture.build()
    output = fixture.run('geometry', [fixture.godot, '--headless', '--path', str(fixture.project),
                                      '--script', 'res://probe.gd'], timeout=30)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    checks = json.loads(next(line.removeprefix('MESH_PROBE ') for line in output.splitlines()
                               if line.startswith('MESH_PROBE ')))
    for check, observation in [('indexed-native-geometry', 'index-count'),
                               ('unindexed-native-geometry', 'vertex-count')]:
        checks[check] = checks[check] and output.splitlines().count('MESH_NATIVE ' + observation) == 1
    if not all(checks.get(check) for check in CHECKS.values()):
        raise RuntimeError(f'Unexpected native mesh outputs: {checks}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': checks,
        'contract_assertions': [{'id': 'Mesh.' + hook, 'status': 'pass', 'delivery': 'engine', 'checks': [check]}
                                for hook, check in CHECKS.items()]})
    print('Native Mesh importer and navigation contracts observed:', len(CHECKS))


if __name__ == '__main__':
    main()
