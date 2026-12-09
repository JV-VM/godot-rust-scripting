#!/usr/bin/env python3
"""Check Rust lifecycle, profiling, and reloading through Godot's TCP debugger."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import time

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
    fn profile_work(&mut self) {
        crate::profiling::native_call("ContractNativeWork", || {
            std::thread::sleep(std::time::Duration::from_micros(120));
        });
    }
}
'''

CLIENT = r'''extends SceneTree

# The global debugger action reloads this GDScript too. MainLoop _process
# survives that reload, while a suspended coroutine would be invalidated.
func _initialize():
    var a = load("res://profiled.rs")
    if ResourceLoader.load_threaded_request("res://other.rs", "RustScript") != OK:
        push_error("Could not queue the second source resource")
        quit(1)
        return
    var b = ResourceLoader.load_threaded_get("res://other.rs")
    if not b is Script:
        push_error("Expected the existing source loader to return a script resource")
        quit(1)
        return
    var node = a.instantiate([])
    root.add_child(node)
    Engine.set_meta("runtime_proof", {"a": a, "b": b, "node": node, "step": 0,
                    "deadline": Time.get_ticks_msec() + 18000})
    print("RUNTIME_NATIVE_READY")

func _process(_delta):
    var state = Engine.get_meta("runtime_proof", {})
    if state.is_empty():
        return false
    if state.step == 2:
        if Time.get_ticks_msec() >= state.deadline:
            Engine.remove_meta("runtime_proof")
            quit(0)
        return false
    state.node.profile_work()
    if state.step == 0 and state.a.source_code.contains("RELOAD_SELECTED_FILE"):
        if state.b.source_code.contains("RELOAD_ALL_FILES"):
            push_error("A targeted reload also changed an unrelated cached script")
            quit(1)
            return false
        print("RUNTIME_NATIVE_TARGETED")
        state.step = 1
    if state.step == 1 and state.b.source_code.contains("RELOAD_ALL_FILES"):
        state.node.free()
        state.step = 2
        state.deadline = Time.get_ticks_msec() + 200
        print("RUNTIME_NATIVE_PASS")
    elif Time.get_ticks_msec() > state.deadline:
        push_error("Timed out waiting for native source reload")
        quit(1)
    return false
'''

SERVER = r'''extends SceneTree
var server = TCPServer.new()
var raw: StreamPeerTCP
var peer: PacketPeerStream
var transcript = []
var thread_id = 1
var deadline: int
var log_path: String
var state = 0
var signatures = {}
var usable_frames = 0

func _initialize():
    var arguments = OS.get_cmdline_user_args()
    log_path = arguments[1]
    if server.listen(int(arguments[0]), "127.0.0.1") != OK:
        quit(1)
        return
    FileAccess.open(arguments[2], FileAccess.WRITE).store_string("ready")
    deadline = Time.get_ticks_msec() + 18000

func send(command, data = []):
    peer.put_var([command, thread_id, data])

func update_source(path, marker):
    var text = FileAccess.get_file_as_string(path)
    FileAccess.open(path, FileAccess.WRITE).store_string(text + "\n// " + marker + "\n")

func save():
    FileAccess.open(log_path, FileAccess.WRITE).store_string(JSON.stringify(transcript))

func _process(_delta):
    if Time.get_ticks_msec() > deadline:
        save()
        push_error("Native profiling protocol timed out in step " + str(state))
        quit(1)
        return false
    if peer == null:
        if not server.is_connection_available():
            return false
        raw = server.take_connection()
        peer = PacketPeerStream.new()
        peer.stream_peer = raw
    raw.poll()
    while peer.get_available_packet_count() > 0:
        var packet = peer.get_var()
        transcript.append(packet)
        if packet[0] == "set_pid":
            thread_id = packet[1]
        elif packet[0] == "output":
            var data = str(packet[2])
            if data.contains("RUNTIME_NATIVE_READY") and state == 0:
                state = 1
                send("profiler:servers", [true, [32, true]])
            elif data.contains("RUNTIME_NATIVE_TARGETED") and state == 3:
                state = 4
                send("core:reload_all_scripts")
            elif data.contains("RUNTIME_NATIVE_PASS") and state == 4:
                save()
                quit(0)
        elif packet[0] == "servers:function_signature":
            signatures[int(packet[2][1])] = str(packet[2][0])
        elif packet[0] == "servers:profile_frame" and state == 1:
            if signatures.values().any(func(value): return value.contains("ContractNativeWork")) and                     signatures.values().any(func(value): return value.contains("profiled.rs") and value.contains("profile_work")):
                usable_frames += 1
                if usable_frames >= 8:
                    state = 2
                    send("profiler:servers", [false, []])
        elif packet[0] == "servers:profile_total" and state == 2:
            update_source("res://profiled.rs", "RELOAD_SELECTED_FILE")
            update_source("res://other.rs", "RELOAD_ALL_FILES")
            state = 3
            send("core:reload_scripts", ["res://profiled.rs"])
    return false
'''

HOOKS = {
    'profiling_start': 'engine-profiler-records-rust-frames',
    'profiling_stop': 'engine-profiler-stops-with-totals',
    'profiling_set_save_native_calls': 'engine-profiler-includes-native-scope',
    'profiling_get_frame_data_rawptr': 'engine-profiler-records-rust-frames',
    'profiling_get_accumulated_data_rawptr': 'engine-profiler-stops-with-totals',
    'reload_scripts': 'native-targeted-reload-preserves-other-script',
    'reload_all_scripts': 'native-global-reload-updates-other-script',
    'frame': 'native-frame-advances-rust-profiler',
    'finish': 'native-finish-follows-runtime-exit',
}


def script_counts(packet):
    data = packet[2]
    index = 7
    for _ in range(int(data[6])):
        index += 2 + int(data[index + 1])
    count = int(data[index])
    fields = data[index + 1:]
    if len(fields) != count or count % 5:
        raise RuntimeError('Malformed profiler frame')
    return {int(fields[i]): int(fields[i + 1]) for i in range(0, count, 5)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    fixture.write('profiled.rs', SOURCE)
    fixture.write('other.rs', SOURCE)
    fixture.write('client.gd', CLIENT)
    fixture.write('server.gd', SERVER)
    patch = instrument(fixture, 'lib.rs', 'impl IScriptLanguageExtension for RustScriptLanguage {', HOOKS)
    fixture.build()
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    transcript = fixture.root/'transcript.json'
    ready = fixture.root/'server.ready'
    command = [fixture.godot, '--headless', '--path', str(fixture.project)]
    with (fixture.root/'server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([*command, '--script', 'res://server.gd', '--', str(port),
                                   str(transcript), str(ready)], env=fixture.env, stdout=log,
                                  stderr=subprocess.STDOUT)
        try:
            limit = time.monotonic() + 4
            while not ready.exists() and server.poll() is None and time.monotonic() < limit:
                time.sleep(0.02)
            if not ready.exists():
                raise RuntimeError('Debugger TCP listener did not start')
            client = fixture.run('client', [*command, '--remote-debug', f'tcp://127.0.0.1:{port}',
                                            '--script', 'res://client.gd'], timeout=30)
            if server.wait(timeout=8):
                raise RuntimeError((fixture.root/'server.log').read_text(encoding='utf-8'))
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=5)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in client.splitlines()):
        raise RuntimeError(client[-6000:])
    packets = json.loads(transcript.read_text(encoding='utf-8'))
    names = {str(packet[2][0]): int(packet[2][1])
             for packet in packets if packet[0] == 'servers:function_signature'}
    script = next(identifier for name, identifier in names.items() if 'profiled.rs' in name and 'profile_work' in name)
    native = next(identifier for name, identifier in names.items() if 'ContractNativeWork' in name)
    frames = [script_counts(packet) for packet in packets if packet[0] == 'servers:profile_frame']
    totals = [script_counts(packet) for packet in packets if packet[0] == 'servers:profile_total']
    max_frame = max(frame.get(script, 0) for frame in frames)
    checks = {
        'engine-profiler-records-rust-frames': max_frame > 0,
        'engine-profiler-includes-native-scope': any(frame.get(native, 0) > 0 for frame in frames),
        'engine-profiler-stops-with-totals': len(totals) == 1 and totals[0].get(script, 0) > max_frame,
        'native-targeted-reload-preserves-other-script': 'RUNTIME_NATIVE_TARGETED' in client,
        'native-global-reload-updates-other-script': 'RUNTIME_NATIVE_PASS' in client,
        'native-frame-advances-rust-profiler': len([frame for frame in frames if frame.get(script, 0)]) >= 2,
        'native-finish-follows-runtime-exit': 'RUNTIME_NATIVE_PASS' in client
            and client.index('RUNTIME_NATIVE_PASS') < client.find('EDITOR_NATIVE lib.rs finish'),
    }
    if not all(checks.values()):
        raise RuntimeError(f'Unexpected native runtime results: {checks}')
    assertions = []
    for hook, check in HOOKS.items():
        calls = client.splitlines().count('EDITOR_NATIVE lib.rs ' + hook)
        if not calls:
            raise RuntimeError('Native runtime did not reach ' + hook)
        assertions.append({'id': 'ScriptLanguageExtension._' + hook.removesuffix('_rawptr'),
                           'status': 'pass', 'delivery': 'engine', 'checks': [check],
                           'observed_calls': calls})
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': checks,
        'contract_assertions': assertions, 'observation_patch_sha256': patch})
    print('Native Rust profiler, reload and lifecycle contracts observed:', len(assertions))


if __name__ == '__main__':
    main()
