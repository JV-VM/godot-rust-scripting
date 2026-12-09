#!/usr/bin/env python3
"""Observe native Script resource method visibility in the selected Godot profile."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from native_language_editor_smoke import instrument
from qualification_common import Fixture, write_json


SOURCE = r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script]
impl Script {
    #[func]
    fn by_class(value: i64) -> i64 { value * 4 }

    #[func]
    fn by_instance(&self) -> i64 { 27 }
}
'''

PROBE = r'''extends SceneTree

func _initialize():
    var script = load("res://visibility.rs")
    var node = script.instantiate([])
    var observed = [
        script.has_method(&"by_class"),
        script.has_method(&"by_instance"),
        script.has_method(&"not_declared"),
        node.has_method(&"by_instance"),
    ]
    var ok = observed == [EXPECT_STATIC, false, false, true] and script.invoke_static(&"by_class", [6]) == 24
    print("STATIC_VISIBILITY ", JSON.stringify(observed))
    node.free()
    quit(0 if ok else 1)
'''

CHECK = 'native-script-static-visibility-follows-engine-capability'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--engine-record', type=Path)
    args = parser.parse_args()
    fixture = Fixture(args.output)
    fixture.write('visibility.rs', SOURCE)
    receipt = {}
    if args.engine_record:
        build = json.loads(args.engine_record.read_text(encoding='utf-8'))
        manifest = json.loads((fixture.addon/'engine/4.7.2-contracts-v2/manifest.json').read_text(encoding='utf-8'))
        digest = hashlib.sha256(Path(fixture.godot).read_bytes()).hexdigest()
        if (build['binary_sha256'] != digest or build['patch_sha256'] != manifest['patch_sha256']
                or build['source_commit'] != manifest['upstream_commit'] or build['profile'] != manifest['profile']
                or build['version'] != fixture.provenance['godot']):
            raise RuntimeError('The contracts-v2 editor build does not match the bundled manifest')
        fixture.provenance.update(engine_profile=manifest['profile'], engine_source_commit=build['source_commit'],
                                  engine_patch_sha256=build['patch_sha256'], engine_sha256=digest)
        path = fixture.root/'engine-build.json'
        shutil.copy2(args.engine_record, path)
        receipt = {'engine_evidence': {'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}}
    elif 'contracts-v' in fixture.provenance['godot']:
        raise RuntimeError('A modified editor requires its build receipt')
    native_static = args.engine_record is not None
    fixture.write('probe.gd', PROBE.replace('EXPECT_STATIC', 'true' if native_static else 'false'))
    patch = instrument(fixture, 'script.rs', 'impl IScriptExtension for RustScript {', ('has_static_method',))
    fixture.build()
    output = fixture.run('static-visibility', [fixture.godot, '--headless', '--path', str(fixture.project),
        '--script', 'res://probe.gd'], timeout=30)
    calls = output.splitlines().count('EDITOR_NATIVE script.rs has_static_method')
    if calls < 3 or any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-4000:])
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': [CHECK],
        'patch_sha256': patch, 'contract_assertions': [{'id': 'ScriptExtension._has_static_method',
            'status': 'pass', 'delivery': 'engine', 'checks': [CHECK], 'observed_calls': calls}], **receipt})
    print('Native static method visibility matched the negotiated profile')


if __name__ == '__main__':
    main()
