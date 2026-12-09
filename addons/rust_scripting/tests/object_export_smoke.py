#!/usr/bin/env python3
"""Check Rust object lifetimes, Resource persistence and desktop pack loading in isolation."""
import os
from contextlib import nullcontext
from pathlib import Path
import shutil
import tempfile
from batch_semantics_smoke import ADDON, run

SOURCE = '''// godot-rust-script
// godot-rust-base: BASE
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
#[derive(Default)]
pub struct Script { pub value: i64 }
impl RustObjectScript for Script {
    crate::rust_script_properties!(value: i64);
    fn methods(&self) -> Vec<ScriptMethod> { vec![ScriptMethod { name: "increment", arguments: &[] }] }
    fn call_method(&mut self, _owner: &mut Gd<Object>, name: &str, _args: &[&Variant]) -> Option<Variant> {
        if name != "increment" { return None }
        self.value += 1;
        Some(self.value.to_variant())
    }
}
'''
PROBE = '''extends Node
func require(condition: bool, message: String) -> bool:
    if condition:
        return true
    push_error(message)
    get_tree().quit(1)
    return false

func _notification(what):
    if what == NOTIFICATION_APPLICATION_PAUSED:
        print("RUST_ANDROID_PAUSED")
    if what == NOTIFICATION_APPLICATION_RESUMED:
        print("RUST_ANDROID_RESUMED")

func _ready():
    var adapter = Node.new()
    adapter.set_script(load("res://node.rs"))
    add_child(adapter)
    for i in range(4):
        await get_tree().process_frame
    if not require(adapter.get("value") > 0, "Node callback did not run"): return
    var ref = RefCounted.new()
    ref.set_script(load("res://reference.rs"))
    ref.set("value", 41)
    if not require(ref.call("increment") == 42, "RefCounted method failed"): return
    var weak = weakref(ref)
    ref = null
    if not require(weak.get_ref() == null, "RefCounted instance leaked"): return
    var data = Resource.new()
    data.set_script(load("res://data.rs"))
    data.set("value", 17)
    if not require(ResourceSaver.save(data, "user://rust_data.tres") == OK, "Resource save failed"): return
    # ANDROID_LIFECYCLE_WAIT
    var copy = ResourceLoader.load("user://rust_data.tres", "", ResourceLoader.CACHE_MODE_IGNORE)
    if not require(copy.get("value") == 17, "Resource state changed"): return
    if not require(copy.call("increment") == 18, "Resource method failed"): return
    if not require(not load("res://invalid.rs").can_instantiate(), "Invalid base accepted"): return
    adapter.queue_free()
    await get_tree().process_frame
    print("RUST_OBJECT_EXPORT_PASS")
    get_tree().quit()
'''


def main():
    godot = os.environ['GODOT_BIN']
    destination = os.environ.get('RUST_EXPORT_TEST_DIR')
    if destination:
        Path(destination).mkdir(parents=True, exist_ok=False)
    context = nullcontext(destination) if destination else tempfile.TemporaryDirectory(prefix='rust-object-export-')
    with context as temp:
        root = Path(temp)
        release = root/'release'
        env = {**os.environ, 'GODOT_RUST_SCRIPTING_DIST_DIR': str(release)}
        run(['python3', str(ADDON/'tools/package_rust_plugin.py')], env)
        addon = next(release.glob('godot-rust-scripting-v*/addons/rust_scripting'))
        project = root/'project'
        installed = project/'addons/rust_scripting'
        shutil.copytree(addon, installed)
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust Objects"\nrun/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n', encoding='utf-8')
        for name, base in [('reference','RefCounted'),('data','Resource'),('invalid','MissingRustBase')]:
            (project/(name+'.rs')).write_text(SOURCE.replace('BASE',base), encoding='utf-8')
        node_source = SOURCE.replace('BASE', 'Node').replace('impl RustObjectScript for Script {', 'impl RustObjectScript for Script {\n    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) { self.value += 1; }')
        (project/'node.rs').write_text(node_source, encoding='utf-8')
        (project/'probe.gd').write_text(PROBE, encoding='utf-8')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://probe.gd" id="1"]\n[node name="Probe" type="Node"]\nscript = ExtResource("1")\n', encoding='utf-8')
        build_output=run(['python3',str(installed/'rust/build_editor.py')],env)
        (root/'editor-build.log').write_text(build_output, encoding='utf-8')
        if 'Rust toolchain Cargo:' not in build_output or 'Rust toolchain Rustc:' not in build_output:
            raise RuntimeError('Build Editor omitted its toolchain diagnostics')
        shutil.copy2(installed/'rust_scripting.gdextension.template',installed/'rust_scripting.gdextension')
        run([godot,'--headless','--editor','--path',str(project),'--quit-after','100'],env)
        output=run([godot,'--headless','--path',str(project),'--quit-after','100'],env)
        if 'RUST_OBJECT_EXPORT_PASS' not in output: raise RuntimeError(output)
        print('RefCounted lifetime, methods, Resource save/load, invalid base: OK',flush=True)
        (project/'export_presets.cfg').write_text('[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter="addons/rust_scripting/rust/src/*,addons/rust_scripting/tests/*"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n', encoding='utf-8')
        pack=root/'game.pck'
        run([godot,'--headless','--path',str(project),'--export-pack','Linux',str(pack)],env)
        empty=root/'empty';empty.mkdir()
        shutil.copytree(installed/'rust/staged/debug', empty/'addons/rust_scripting/rust/staged/debug')
        result=run([godot,'--headless','--path',str(empty),'--main-pack',str(pack),'--quit-after','100'],env)
        if 'RUST_OBJECT_EXPORT_PASS' not in result: raise RuntimeError(result)
        print('Linux exported PCK loaded and executed Rust objects: OK',flush=True)
        if env.get('GODOT_EXPORT_DEBUG_TEMPLATE'):
            preset = project/'export_presets.cfg'
            with preset.open('a', encoding='utf-8') as stream:
                stream.write('custom_template/debug="' + env['GODOT_EXPORT_DEBUG_TEMPLATE'] + '"\n')
            with (project/'project.godot').open('a', encoding='utf-8') as stream:
                stream.write('\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
            binary = root/'application/game.x86_64'
            binary.parent.mkdir()
            run([godot, '--headless', '--path', str(project), '--export-debug', 'Linux', str(binary)], env)
            output = run([str(binary), '--headless', '--quit-after', '100'], env)
            if 'RUST_OBJECT_EXPORT_PASS' not in output:
                raise RuntimeError(output)
            print('Standalone exported Linux debug executable: OK', flush=True)
        if env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            with (project/'export_presets.cfg').open('a', encoding='utf-8') as stream:
                stream.write('custom_template/release="' + env['GODOT_EXPORT_RELEASE_TEMPLATE'] + '"\n')
            if not env.get('GODOT_EXPORT_DEBUG_TEMPLATE'):
                with (project/'project.godot').open('a', encoding='utf-8') as stream:
                    stream.write('\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
            binary = root/'release-application/game.x86_64'
            run(['python3', str(installed/'tools/export_game.py'), '--godot', godot,
                 '--project', str(project), '--os', 'linux', '--arch', 'x86_64',
                 '--preset', 'Linux', '--output', str(binary)], env, timeout=600)
            output = run([str(binary), '--headless', '--quit-after', '100'], env)
            (root/'linux-release.log').write_text(output, encoding='utf-8')
            if 'RUST_OBJECT_EXPORT_PASS' not in output:
                raise RuntimeError(output)
            print('Standalone exported Linux release executable (explicit runtime checks): OK', flush=True)
        if env.get('RUST_TEST_ANDROID') == '1':
            run(['python3', str(installed/'rust/build_export.py'), '--os', 'android', '--arch', 'arm64'], env, timeout=600)
            print('Android ARM64 release library with generated Rust object scripts: OK', flush=True)

if __name__ == '__main__':
    main()
