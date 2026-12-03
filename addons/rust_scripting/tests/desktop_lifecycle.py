"""Actual editor staging/rollback and closed-project upgrade from a pinned old release."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def library_name():return 'godot_rust_scripting.dll' if os.name=='nt' else 'libgodot_rust_scripting.dylib' if sys.platform=='darwin' else 'libgodot_rust_scripting.so'

LIVE_EDITOR='''@tool
extends EditorPlugin
func _enter_tree():
    if OS.get_environment("RUST_EXPORT_STATUS_FILE").is_empty():call_deferred("run")
func require(value,message):
    if value:return true
    push_error(message);get_tree().quit(1);return false
func run():
    for i in range(20):await get_tree().process_frame
    var dock
    for child in get_parent().get_children():
        if child.get_script()!=null and child.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":dock=child
    if not require(dock!=null,"Rust plugin missing"):return
    while dock.get("_build_thread")!=null:await get_tree().process_frame
    dock.set_process(false)
    var file=FileAccess.open("res://node.rs",FileAccess.READ);var source=file.get_as_text();file.close()
    file=FileAccess.open("res://node.rs",FileAccess.WRITE);file.store_string(source.replace("NATIVE_GENERATION: i64 = 1","NATIVE_GENERATION: i64 = 2"));file.close()
    var thread=Thread.new();thread.start(dock._run_editor_builder.bind(ProjectSettings.globalize_path("res://addons/rust_scripting/rust/build_editor.py")))
    while thread.is_alive():await get_tree().process_frame
    var result=thread.wait_to_finish()
    if not require(int(result.status)==0,str(result.output).right(4000)):return
    print("DESKTOP_LIVE_BUILD_PASS");get_tree().quit(0)
'''

GENERATION_PROBE='''extends SceneTree
func _initialize():
    var node=Node.new();node.set_script(load("res://node.rs"))
    var value=node.call("generation");node.free()
    if value!=int(OS.get_environment("RUST_EXPECT_GENERATION")):
        push_error("Wrong staged native generation: "+str(value));quit(1);return
    print("DESKTOP_GENERATION_PASS");quit()
'''


def editor_staging(f,source):
    source=source.replace('impl RustObjectScript for Script {','const NATIVE_GENERATION: i64 = 1;\nimpl RustObjectScript for Script {',1).replace('vec![ScriptMethod { name: "increment", arguments: &[] }]','vec![ScriptMethod { name: "increment", arguments: &[] },ScriptMethod { name: "generation", arguments: &[] }]')
    source=source.replace('        if name != "increment"','        if name == "generation" {return Some(NATIVE_GENERATION.to_variant());}\n        if name != "increment"')
    f.write('node.rs',source);f.build();native=f.addon/'rust/staged/debug'/library_name();before=sha(native)
    f.editor_probe(LIVE_EDITOR)
    output=f.run('live-editor-build',[f.godot,'--editor','--path',str(f.project),'--rendering-method','gl_compatibility','--audio-driver','Dummy'],timeout=600)
    if 'DESKTOP_LIVE_BUILD_PASS' not in output or 'SCRIPT ERROR:' in output or '\nERROR:' in output:raise RuntimeError('Editor build failed: '+output[-5000:])
    after=sha(native)
    if before==after:raise RuntimeError('Live editor build did not produce a new library')
    f.write('generation.gd',GENERATION_PROBE)
    def probe(expected,label):
        text=f.run(label,[f.godot,'--headless','--path',str(f.project),'--script','res://generation.gd'],env={**f.env,'RUST_EXPECT_GENERATION':str(expected)})
        if 'DESKTOP_GENERATION_PASS' not in text:raise RuntimeError('Staged code did not run: '+text[-3000:])
    probe(2,'new-process-generation')
    f.write('node.rs',source);helper=[sys.executable,str(f.addon/'rust/build_editor.py'),'--activate']
    f.run('restore-native-source',helper,timeout=600);probe(1,'restored-native-generation')
    f.run('native-build-rollback',helper+['--rollback'],timeout=180);probe(2,'rolled-back-native-generation')
    f.write('node.rs',source);f.run('restore-after-rollback',helper,timeout=600)
    return {'editor_build_changes_staged_library':True,'new_process_runs_new_code':True,'native_rollback_executed':True,'before_sha256':before,'after_sha256':after}

UPGRADE_ADAPTER='''// godot-rust-script
use godot::prelude::*;use godot::classes::Object;use crate::bridge::RustNodeScript;
#[derive(Default)]pub struct Script{value:i64}
impl RustNodeScript for Script{
 crate::rust_script_properties!(value:i64);
 fn ready(&mut self,_owner:&mut Gd<Object>){self.value=custom_core::answer();}
}
'''
UPGRADE_PROBE='''extends SceneTree
func _initialize():call_deferred("run")
func run():
    var node=Node.new();node.set_script(load("res://adapter.rs"));root.add_child(node)
    if node.get("value")!=42:push_error("Custom core failed after install/upgrade/rollback");quit(1);return
    node.free();print("DESKTOP_UPGRADE_RUNTIME_PASS");quit()
'''


def installation_upgrade(f,previous):
    project=f.root/'upgrade';project.mkdir();(project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Native upgrade fixture"\n', encoding='utf-8')
    old=f.root/'previous-source';old.mkdir()
    with zipfile.ZipFile(previous) as z:z.extractall(old)
    f.run('install-previous',[sys.executable,str(old/'install_rust_scripting.py'),str(project)],timeout=900)
    installed=project/'addons/rust_scripting';rust=installed/'rust';core=project/'custom_core/src';core.mkdir(parents=True)
    (core.parent/'Cargo.toml').write_text('[package]\nname="custom_core"\nversion="0.1.0"\nedition="2024"\n', encoding='utf-8');(core/'lib.rs').write_text('pub fn answer()->i64{42}\n', encoding='utf-8')
    manifest=rust/'Cargo.toml';manifest.write_text(manifest.read_text(encoding='utf-8').replace('[build-dependencies]','custom_core={path="../../../custom_core"}\n\n[build-dependencies]'), encoding='utf-8');original=manifest.read_bytes()
    notes=installed/'user_notes.md';notes.write_text('preserve user text\n', encoding='utf-8');(project/'adapter.rs').write_text(UPGRADE_ADAPTER, encoding='utf-8');(project/'probe.gd').write_text(UPGRADE_PROBE, encoding='utf-8')
    helper=[sys.executable,str(rust/'build_editor.py'),'--activate'];f.run('previous-user-build',helper,timeout=600)
    def runtime(label):
        text=f.run(label,[f.godot,'--headless','--path',str(project),'--script','res://probe.gd'])
        if 'DESKTOP_UPGRADE_RUNTIME_PASS' not in text or 'SCRIPT ERROR:' in text:raise RuntimeError(label+': '+text[-3000:])
    f.run('previous-user-import',[f.godot,'--headless','--editor','--path',str(project),'--import'],timeout=240)
    runtime('previous-user-runtime')
    native=rust/'staged/debug'/library_name();before=sha(native);cfg=(installed/'plugin.cfg').read_bytes()
    failed=f.root/('cargo-fail.cmd' if os.name=='nt' else 'cargo-fail')
    failed.write_text('@echo off\nif "%~1"=="--version" (echo cargo qualification&exit /b 0)\necho injected upgrade failure 1>&2\nexit /b 37\n' if os.name=='nt' else '#!/bin/sh\nif [ "$1" = "--version" ]; then echo cargo qualification; exit 0; fi\necho injected upgrade failure >&2\nexit 37\n', encoding='utf-8');failed.chmod(0o755)
    installer=f.root/'canonical-source/addons/rust_scripting/install_rust_scripting.py'
    result=subprocess.run([sys.executable,str(installer),str(project),'--upgrade'],env={**f.env,'CARGO':str(failed)},capture_output=True,text=True,timeout=600)
    (f.root/'upgrade-failure.log').write_text(result.stdout+result.stderr, encoding='utf-8')
    if result.returncode==0 or 'injected upgrade failure' not in result.stdout+result.stderr:raise RuntimeError('Upgrade failure was not exercised')
    if sha(native)!=before or manifest.read_bytes()!=original or (installed/'plugin.cfg').read_bytes()!=cfg:raise RuntimeError('Rejected upgrade modified the working installation')
    f.run('upgrade-current',[sys.executable,str(installer),str(project),'--upgrade'],timeout=900)
    if manifest.read_bytes()!=original or notes.read_text(encoding='utf-8')!='preserve user text\n':raise RuntimeError('Upgrade changed user Cargo/files')
    runtime('upgraded-user-runtime')
    held=f.root/'upgraded-installation';installed.rename(held);(project/'addons/.rust_scripting.previous').rename(installed)
    if sha(native)!=before or manifest.read_bytes()!=original:raise RuntimeError('Full installation rollback did not restore old binary/Cargo')
    runtime('full-rollback-runtime')
    return {'previous_sha256':sha(Path(previous)),'user_cargo_preserved':True,'user_file_preserved':True,'failed_upgrade_preserved_binary':True,'upgraded_runtime':True,'full_rollback_runtime':True}
