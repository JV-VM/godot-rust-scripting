#!/usr/bin/env python3
"""Qualify both source ZIP installation paths and an actual previous-version upgrade."""
from pathlib import Path
import argparse
import configparser
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from zipfile import ZipFile
from qualification_common import Fixture, write_json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from release_evidence import audit_archive

EDITOR_PROBE='''@tool
extends EditorPlugin
var elapsed=0.0
func _process(delta):
    elapsed+=delta
    for i in range(Engine.get_script_language_count()):
        if Engine.get_script_language(i).has_method("analyzer_sync"):
            print("PACKAGE_EDITOR_READY");get_tree().quit(0);set_process(false);return
    var native="res://addons/rust_scripting/rust/staged/debug/libgodot_rust_scripting.so"
    for plugin in get_tree().root.find_children("*","EditorPlugin",true,false):
        if plugin.get_script()!=null and plugin.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":
            if FileAccess.file_exists(native) and FileAccess.file_exists("res://addons/rust_scripting/rust_scripting.gdextension") and plugin.get("_build_thread")==null and not plugin.get("_build_pending") and plugin.get("_restart_button").visible:
                print("PACKAGE_RESTART_REQUIRED");get_tree().quit(0);set_process(false);return
    if elapsed>120:
        push_error("Package editor bootstrap timed out");get_tree().quit(1)
'''
ADAPTER='''// godot-rust-script
use godot::prelude::*;use godot::classes::Object;use crate::bridge::RustNodeScript;
#[derive(Default)]pub struct Script;
impl RustNodeScript for Script{fn ready(&mut self,owner:&mut Gd<Object>){owner.set_meta("answer",&custom_core::answer().to_variant());}}
'''
GAME_PROBE='''extends SceneTree
func _initialize():call_deferred("run")
func run():
    var node=Node.new();node.set_script(load("res://adapter.rs"));root.add_child(node)
    await process_frame
    if node.get_meta("answer",0)!=42 or not node.is_class("Node"):
        push_error("Package runtime/core dependency failure");quit(1);return
    print("PACKAGE_RUNTIME_PASS");node.queue_free();quit(0)
'''


def version(archive: Path) -> str:
    with ZipFile(archive) as zipfile:
        config=configparser.ConfigParser();config.read_string(zipfile.read('addons/rust_scripting/plugin.cfg').decode())
    return config['plugin']['version'].strip('"')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--previous-install-zip',type=Path,required=True)
    parser.add_argument('--repetitions',type=int,default=3)
    args=parser.parse_args()
    fixture=Fixture(args.output);records=[]
    try:
        previous=args.previous_install_zip.resolve()
        current=next((fixture.root/'dist').glob('*-install.zip'))
        if audit_archive(previous)["status"]!="pass":raise RuntimeError("Previous archive failed source audit")
        if version(previous)==version(current):raise RuntimeError('Upgrade evidence requires a different previous version')
        # Each attempt starts from source ZIPs, not from a prebuilt library.
        for kind in ['install','godot']:
            archive=next((fixture.root/'dist').glob('*-'+kind+'.zip'))
            for repeat in range(args.repetitions):
                project=fixture.root/f'{kind}-{repeat}';project.mkdir()
                (project/'project.godot').write_text(fixture.config, encoding='utf-8')
                with ZipFile(archive) as package:package.extractall(project)
                addon=project/'addons/rust_scripting'
                if kind=='install':
                    fixture.run(f'{kind}-{repeat}-install',[sys.executable,str(project/'install_rust_scripting.py'),str(project)])
                probe=project/'addons/package_probe';probe.mkdir()
                (probe/'plugin.gd').write_text(EDITOR_PROBE, encoding='utf-8')
                (probe/'plugin.cfg').write_text('[plugin]\nname="Package probe"\nscript="plugin.gd"\n', encoding='utf-8')
                (project/'project.godot').write_text(fixture.config+'[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg","res://addons/package_probe/plugin.cfg")\n', encoding='utf-8')
                output=fixture.run(f'{kind}-{repeat}-editor',[fixture.godot,'--headless','--editor','--path',str(project)])
                restarts=0
                if 'PACKAGE_RESTART_REQUIRED' in output:
                    restarts=1
                    output=fixture.run(f'{kind}-{repeat}-restart',[fixture.godot,'--headless','--editor','--path',str(project)])
                if 'PACKAGE_EDITOR_READY' not in output or 'SCRIPT ERROR:' in output:raise RuntimeError('Editor bootstrap did not register Rust')
                records.append({'zip':kind,'repeat':repeat,'source_only':True,'editor_ready':True,'explicit_headless_restarts':restarts})
        # A closed-project upgrade from the supplied previous release preserves
        # a custom Cargo crate and user file, including after injected failures.
        project=fixture.root/'upgrade';project.mkdir()
        (project/'project.godot').write_text(fixture.config, encoding='utf-8')
        old_source=fixture.root/'previous-source'
        with ZipFile(previous) as package:package.extractall(old_source)
        installer=old_source/'install_rust_scripting.py'
        fixture.run('previous-install',[sys.executable,str(installer),str(project)])
        installed=project/'addons/rust_scripting';rust=installed/'rust'
        core=project/'custom_core/src';core.mkdir(parents=True)
        (core.parent/'Cargo.toml').write_text('[package]\nname="custom_core"\nversion="0.1.0"\nedition="2024"\n', encoding='utf-8')
        (core/'lib.rs').write_text('pub fn answer()->i64{42}\n', encoding='utf-8')
        manifest=rust/'Cargo.toml';manifest.write_text(manifest.read_text(encoding='utf-8').replace('[build-dependencies]','custom_core={path="../../../custom_core"}\n\n[build-dependencies]'), encoding='utf-8')
        custom_manifest=manifest.read_bytes();notes=installed/'user_notes.md';notes.write_text('preserve user data\n', encoding='utf-8')
        (project/'adapter.rs').write_text(ADAPTER, encoding='utf-8');(project/'probe.gd').write_text(GAME_PROBE, encoding='utf-8')
        helper=[sys.executable,str(rust/'build_editor.py')]
        fixture.run('previous-custom-build',helper)
        shutil.copyfile(installed/'rust_scripting.gdextension.template',installed/'rust_scripting.gdextension')
        fixture.run('previous-import',[fixture.godot,'--headless','--editor','--path',str(project),'--import'])
        if 'PACKAGE_RUNTIME_PASS' not in fixture.run('previous-runtime',[fixture.godot,'--headless','--path',str(project),'--script','res://probe.gd']):raise RuntimeError('Previous release runtime failed')
        native=rust/'staged/debug/libgodot_rust_scripting.so'
        before=hashlib.sha256(native.read_bytes()).hexdigest();cfg=(installed/'plugin.cfg').read_bytes()
        failed=fixture.root/'failed-cargo';failed.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cargo qualification"; exit 0; fi\necho "injected build failure" >&2\nexit 37\n', encoding='utf-8');failed.chmod(0o755)
        candidate=next((fixture.root/'dist').glob('godot-rust-scripting-v*/install_rust_scripting.py'))
        result=subprocess.run([sys.executable,str(candidate),str(project),'--upgrade'],env={**fixture.env,'CARGO':str(failed)},capture_output=True,text=True,timeout=180)
        (fixture.root/'rejected-upgrade.log').write_text(result.stdout+result.stderr, encoding='utf-8')
        if result.returncode==0 or 'injected build failure' not in result.stdout+result.stderr:raise RuntimeError('Upgrade failure injection was not exercised')
        if hashlib.sha256(native.read_bytes()).hexdigest()!=before or manifest.read_bytes()!=custom_manifest or (installed/'plugin.cfg').read_bytes()!=cfg:raise RuntimeError('Failed upgrade modified previous installation')
        fixture.run('upgrade',[sys.executable,str(candidate),str(project),'--upgrade'])
        if manifest.read_bytes()!=custom_manifest or notes.read_text(encoding='utf-8')!='preserve user data\n':raise RuntimeError('Upgrade rewrote Cargo/user files')
        if 'PACKAGE_RUNTIME_PASS' not in fixture.run('upgraded-runtime',[fixture.godot,'--headless','--path',str(project),'--script','res://probe.gd']):raise RuntimeError('Upgraded runtime failed')
        # Kill the whole helper/cargo process group while its deterministic
        # compiler barrier is active. OS locks must release without intervention.
        ready=fixture.root/'compiler-entered'
        slow=fixture.root/'slow-cargo';real=shutil.which('cargo')
        slow.write_text('#!/usr/bin/env python3\nimport os,sys,time\nfrom pathlib import Path\n'+f'args=sys.argv[1:]\nif args[:1]==["build"]:\n Path({str(ready)!r}).write_text("ready")\n time.sleep(30)\nos.execv({real!r},[{real!r},*args])\n', encoding='utf-8');slow.chmod(0o755)
        before=hashlib.sha256(native.read_bytes()).hexdigest()
        with (fixture.root/'interrupted-build.log').open('w', encoding='utf-8') as log:
            process=subprocess.Popen(helper,env={**fixture.env,'CARGO':str(slow)},stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            try:
                end=time.monotonic()+15
                while not ready.exists() and process.poll() is None and time.monotonic()<end:time.sleep(.02)
                if not ready.exists():raise RuntimeError('Interrupted build did not reach compiler barrier')
            finally:
                if process.poll() is None:os.killpg(process.pid,signal.SIGKILL)
                process.wait()
        if hashlib.sha256(native.read_bytes()).hexdigest()!=before:raise RuntimeError('Interrupted build replaced working library')
        fixture.run('recover-interrupted-build',helper)
        if 'PACKAGE_RUNTIME_PASS' not in fixture.run('recovered-runtime',[fixture.godot,'--headless','--path',str(project),'--script','res://probe.gd']):raise RuntimeError('Interrupted-build recovery failed')
        write_json(fixture.root/'result.json',{'status':'pass','provenance':fixture.provenance,'records':records,
            'previous_version':version(previous),'candidate_version':version(current),'previous_sha256':hashlib.sha256(previous.read_bytes()).hexdigest(),
            'upgrade_preserved_user_data':True,'failed_upgrade_preserved_binary':True,'interrupted_build_recovered':True})
        print('Both ZIPs, previous-version upgrade, failure preservation and interrupted build recovery PASS',flush=True)
    except Exception as error:
        write_json(fixture.root/'result.json',{'status':'fail','records':records,'error':str(error)})
        raise

if __name__=='__main__':main()
