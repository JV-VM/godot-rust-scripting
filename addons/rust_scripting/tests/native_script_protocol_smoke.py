#!/usr/bin/env python3
"""Check the Rust script resource through GDScript and Godot RPC reflection."""
import argparse
from pathlib import Path

from portable_sources import NETWORK
from qualification_common import Fixture, write_json


BASE = r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script]
impl Script {
    #[func]
    fn compute(&self, left: i64, right: i64) -> i64 { left * 10 + right }

    #[func]
    fn capture_backtrace(&self, reader: Callable) -> Variant {
        let _trace = crate::rust_debug_scope!("proof_backtrace");
        reader.call(&[]) // BACKTRACE_CAPTURE
    }
}
'''

CHILD = r'''// godot-rust-script
// godot-rust-extends: res://probe_base.rs
#[derive(Default)]
pub struct Script;
impl crate::bridge::RustObjectScript for Script {}
'''

PROBE = r'''extends SceneTree
const Base = preload("res://probe_base.rs")

func inspect_backtrace():
    for trace in Engine.capture_script_backtraces(false):
        if trace.get_language_name() == "Rust" and trace.get_frame_count() > 0:
            return [trace.get_frame_file(0), trace.get_frame_function(0), trace.get_frame_line(0)]
    return []

func _initialize():
    var actor: Base = load("res://probe_child.rs").instantiate([])
    var typed = Array([], TYPE_OBJECT, &"Node", Base)
    typed.append(actor)
    var answer: int = actor.compute(6, 7)
    if typed.size() != 1 or typed[0] != actor or answer != 67:
        push_error("Native typed script inheritance or method forwarding failed")
        quit(1)
        return
    var trace = actor.capture_backtrace(inspect_backtrace)
    if trace.size() != 3 or trace[0] != "res://probe_base.rs" or trace[1] != "proof_backtrace" or trace[2] != BACKTRACE_LINE:
        push_error("Native Engine.capture_script_backtraces could not reconstruct the Rust stack: " + str(trace))
        actor.free()
        quit(1)
        return
    actor.free()
    var rpc = load("res://rpc.rs").get_rpc_config()
    if not rpc is Dictionary or rpc.size() != 4 or rpc.get("missing") != null or             rpc.submit != {"rpc_mode": 1, "call_local": false, "transfer_mode": 2, "channel": 0} or             rpc.authority_only != {"rpc_mode": 2, "call_local": true, "transfer_mode": 2, "channel": 0}:
        push_error("Native Script.get_rpc_config returned incorrect modes or wire metadata")
        quit(1)
        return
    print("NATIVE_SCRIPT_PROTOCOL_PASS")
    quit(0)
'''

BAD_METHOD = '''extends SceneTree
const Base = preload("res://probe_base.rs")
func invoke(actor: Base):
    return actor.compute(6, 7, 8)
'''

CHECKS = {
    'ScriptExtension._inherits_script': 'typed-godot-array-retains-rust-child',
    'ScriptExtension._get_method_info': 'gdscript-analyzes-exact-native-script-arity',
    'ScriptExtension._get_rpc_config': 'native-script-rpc-mode-and-transfer-metadata',
    'ScriptLanguageExtension._debug_get_current_stack_info': 'native-engine-captures-rust-frame-source-and-line',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    line = next(index for index, text in enumerate(BASE.splitlines(), 1) if 'BACKTRACE_CAPTURE' in text)
    for name, source in [('probe_base.rs', BASE), ('probe_child.rs', CHILD), ('rpc.rs', NETWORK),
                         ('probe.gd', PROBE.replace('BACKTRACE_LINE', str(line)))]:
        fixture.write(name, source)
    fixture.build()
    command = [fixture.godot, '--headless', '--path', str(fixture.project)]
    output = fixture.run('native-protocol', [*command, '--debug', '--script', 'res://probe.gd'], timeout=30)
    if 'NATIVE_SCRIPT_PROTOCOL_PASS' not in output or any(
            line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    fixture.write('bad-method.gd', BAD_METHOD)
    try:
        fixture.run('wrong-arity', [*command, '--check-only', '--script', 'res://bad-method.gd'], timeout=30)
    except RuntimeError:
        invalid = (fixture.root/'wrong-arity.log').read_text(encoding='utf-8')
        if 'Too many arguments' not in invalid or '"compute()"' not in invalid:
            raise
    else:
        raise RuntimeError('Native GDScript analyzer accepted the wrong arity')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': list(CHECKS.values()),
        'contract_assertions': [{'id': contract, 'status': 'pass', 'delivery': 'engine', 'checks': [check]}
                                for contract, check in CHECKS.items()]})
    print('Native script protocol contracts observed:', len(CHECKS))


if __name__ == '__main__':
    main()
