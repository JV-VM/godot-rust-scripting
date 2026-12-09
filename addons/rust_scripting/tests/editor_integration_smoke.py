#!/usr/bin/env python3
"""Test Inspector/serialization and debugger contracts in an unrelated Godot project."""
from pathlib import Path
import os, shutil, sys, re, subprocess, hashlib
from batch_semantics_smoke import ADDON,run as common_run

def run(args,env,timeout=180):
    try:return common_run(args,env,timeout)
    except subprocess.TimeoutExpired as error:
        text=error.stdout or b''
        if isinstance(text,bytes):text=text.decode(errors='replace')
        Path(env['RUST_EDITOR_INTEGRATION_DIR'],'timeout-output.log').write_text(text, encoding='utf-8')
        print(text[-8000:],flush=True)
        raise
import inspector_contract_sources as inspector

def main():
    env=os.environ.copy();root=Path(env['RUST_EDITOR_INTEGRATION_DIR']);root.mkdir(parents=True,exist_ok=True)
    env['GODOT_RUST_SCRIPTING_DIST_DIR']=str(root/'dist')
    run([sys.executable,str(ADDON/'tools/package_rust_plugin.py')],env)
    source=next((root/'dist').glob('godot-rust-scripting-v*/addons/rust_scripting'))
    project=root/'unrelated project';addon=project/'addons/rust_scripting'
    shutil.copytree(source,addon,dirs_exist_ok=True)
    (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust Inspector Debugger Contracts"\n', encoding='utf-8')
    sources=dict(inspector.SOURCES)
    try:
        import debugger_contract_sources as debugger
        sources.update(debugger.SOURCES)
        import remote_debug_probe as remote
        remote.write_sources(project,debugger.CHILD)
    except ImportError:debugger=None
    for name,text in sources.items():(project/name).write_text(text, encoding='utf-8')
    for name,text in {'inspector.gd':inspector.PROBE,'payload.gd':inspector.PAYLOAD,'holder.gd':inspector.HOLDER}.items():(project/name).write_text(text, encoding='utf-8')
    print('Building independent integration fixture',flush=True)
    (root/'build.log').write_text(run([sys.executable,str(addon/'rust/build_editor.py')],env), encoding='utf-8')
    shutil.copy2(addon/'rust_scripting.gdextension.template',addon/'rust_scripting.gdextension')
    godot=env['GODOT_BIN']
    (root/'import.log').write_text(run([godot,'--headless','--editor','--path',str(project),'--import'],env), encoding='utf-8')
    output=run([godot,'--headless','--path',str(project),'--script','res://inspector.gd'],env,timeout=30)
    (root/'inspector.log').write_text(output, encoding='utf-8')
    if 'INSPECTOR_SERIALIZATION_PASS' not in output:raise RuntimeError(output)
    output=run([godot,'--headless','--path',str(project),'--script','res://inspector.gd','--','batch'],env,timeout=30)
    (root/'inspector-batch.log').write_text(output, encoding='utf-8')
    if 'INSPECTOR_SERIALIZATION_PASS' not in output:raise RuntimeError(output)
    print('Inspector metadata/recovery, revert, serialization and batched refresh: PASS',flush=True)
    probe=project/'addons/inspector_probe';probe.mkdir(exist_ok=True)
    (probe/'plugin.gd').write_text(inspector.EDITOR_PROBE, encoding='utf-8')
    (probe/'plugin.cfg').write_text('[plugin]\nname="Inspector Contract Probe"\ndescription="Test only"\nauthor="Test"\nversion="1"\nscript="plugin.gd"\n', encoding='utf-8')
    config=project/'project.godot';original=config.read_text(encoding='utf-8')
    config.write_text(original+'[editor_plugins]\nenabled=PackedStringArray("res://addons/inspector_probe/plugin.cfg")\n', encoding='utf-8')
    output=run([godot,'--headless','--editor','--path',str(project),'--quit-after','1000'],env,timeout=30)
    (root/'editor-inspector.log').write_text(output, encoding='utf-8')
    if 'EDITOR_INSPECTOR_UNDO_PASS' not in output or 'SCRIPT ERROR' in output:raise RuntimeError(output)
    config.write_text(original, encoding='utf-8')
    print('Real EditorInspector rebuild, native editor UndoRedo: PASS',flush=True)
    if debugger:
        (project/'debugger.gd').write_text(debugger.PROBE, encoding='utf-8')
        output=run([godot,'--headless','--debug','--path',str(project),'--script','res://debugger.gd'],env,timeout=30)
        (root/'debugger.log').write_text(output, encoding='utf-8')
        if 'DEBUGGER_CONTRACT_PASS' not in output:raise RuntimeError(output)
        print('Debugger frame/source/state and panic recovery: PASS',flush=True)
        remote.validate(root,project,env)
        native=next((addon/'rust/staged/debug').glob('*.so'));before=hashlib.sha256(native.read_bytes()).digest()
        bad=project/'forbidden_debug_guard.rs'
        bad.write_text('// godot-rust-script\nuse godot::prelude::*;use godot::classes::Object;use crate::bridge::RustObjectScript;\n#[derive(Default)]pub struct Script;\nimpl RustObjectScript for Script {fn ready(&mut self,_owner:&mut Gd<Object>) {let guard=crate::rust_debug_scope!("forbidden");let _=crate::tasks::spawn(move||drop(guard));}}\n', encoding='utf-8')
        result=subprocess.run([sys.executable,str(addon/'rust/build_editor.py')],env=env,capture_output=True,text=True,timeout=180)
        text=result.stdout+result.stderr;(root/'guard-send-rejected.log').write_text(text, encoding='utf-8');bad.unlink()
        if result.returncode==0 or 'cannot be sent between threads safely' not in text:raise RuntimeError(text)
        if hashlib.sha256(native.read_bytes()).digest()!=before:raise RuntimeError('Rejected debugger guard build replaced the working native library')
        print('Debugger frame guard cannot move to worker; native binary preserved: PASS',flush=True)
    if env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
        runner=inspector.PROBE.replace('extends SceneTree','extends Node').replace('func _initialize():','func _ready():').replace('root.','get_tree().root.').replace('await process_frame','await get_tree().process_frame')
        runner=re.sub(r'(?<![.\w])quit\(', 'get_tree().quit(',runner)
        (project/'release_runner.gd').write_text(runner, encoding='utf-8')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://release_runner.gd" id="1"]\n[node name="InspectorReleaseProof" type="Node"]\nscript=ExtResource("1")\n', encoding='utf-8')
        config.write_text(original+'run/main_scene="res://main.tscn"\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n', encoding='utf-8')
        (project/'export_presets.cfg').write_text('[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/release="'+env['GODOT_EXPORT_RELEASE_TEMPLATE']+'"\n', encoding='utf-8')
        binary=root/'export/game.x86_64'
        (root/'export.log').write_text(run([sys.executable,str(addon/'tools/export_game.py'),'--godot',godot,'--project',str(project),'--os','linux','--arch','x86_64','--preset','Linux','--output',str(binary)],env,timeout=600), encoding='utf-8')
        for mode in ('individual','batch'):
            output=run([str(binary),'--headless','--',mode],env,timeout=30)
            (root/('release-'+mode+'.log')).write_text(output, encoding='utf-8')
            if 'INSPECTOR_SERIALIZATION_PASS' not in output:raise RuntimeError(output)
        print('Exported release metadata, recovery, serialization individual/batch: PASS',flush=True)
if __name__=='__main__':main()
