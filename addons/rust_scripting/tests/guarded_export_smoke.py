#!/usr/bin/env python3
"""Drive the real Rust export dialog, then reject broken Rust without replacing its ZIP."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
from pathlib import Path
import sys
import zipfile
from qualification_common import Fixture,write_json
from object_export_smoke import SOURCE,PROBE

EDITOR='''@tool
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
    dock.set_process(false) # Isolate dialog from automatic filesystem builds.
    var dialog=dock.get("_guarded_export")
    if not require(dialog!=null,"Export dialog missing"):return
    dialog.popup_centered();await get_tree().process_frame
    dialog.target.select(["linux","windows","macos"].find(OS.get_environment("RUST_TEST_OS")));dialog.architecture.select(1 if OS.get_environment("RUST_TEST_ARCH")=="arm64" else 0);dialog.debug_build.button_pressed=true
    dialog.output.text=OS.get_environment("RUST_TEST_BUNDLE")
    dialog._export()
    while dialog.worker!=null:await get_tree().process_frame
    if not require(dialog.status.text.begins_with("Bundle published:"),dialog.status.text):return
    var before=FileAccess.get_sha256(dialog.output.text)
    var file=FileAccess.open("res://node.rs",FileAccess.WRITE);file.store_string("// godot-rust-script\\nthis is invalid Rust");file.close()
    dialog._export()
    while dialog.worker!=null:await get_tree().process_frame
    if not require(dialog.status.text.begins_with("Export failed."),"Broken Rust accepted"):return
    if not require(before==FileAccess.get_sha256(dialog.output.text),"Previous ZIP was replaced after failure"):return
    print("GUARDED_EXPORT_PASS");get_tree().quit(0)
'''

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
    os_name={'win32':'windows','darwin':'macos'}.get(sys.platform,'linux');arch='arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'x86_64'
    try:
        for name,base in [('reference','RefCounted'),('data','Resource'),('invalid','MissingRustBase'),('node','Node')]:
            source=SOURCE.replace('BASE',base)
            if name=='node':source=source.replace('impl RustObjectScript for Script {','impl RustObjectScript for Script {\nfn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){self.value+=1;}')
            f.write(name+'.rs',source)
        f.write('probe.gd',PROBE);f.write('main.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://probe.gd" id="1"]\n[node name="Probe" type="Node"]\nscript=ExtResource("1")\n')
        f.config+='run/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\ntextures/vram_compression/import_etc2_astc=true\n';f.write('project.godot',f.config)
        preset='[preset.0]\nname="Desktop"\nplatform='+json.dumps({'linux':'Linux','windows':'Windows Desktop','macos':'macOS'}[os_name])+'\nrunnable=true\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture='+json.dumps(arch)+'\ncustom_template/debug='+json.dumps(f.env['GODOT_EXPORT_DEBUG_TEMPLATE'])+'\n'
        if os_name=='macos':preset+='export/distribution_type=0\napplication/bundle_identifier="org.godot.rustvalidation.guarded"\ncodesign/codesign=1\n'
        f.write('export_presets.cfg',preset)
        f.build();f.editor_probe(EDITOR)
        bundle=f.root/'game.zip';env={**f.env,'RUST_TEST_BUNDLE':str(bundle),'RUST_TEST_OS':os_name,'RUST_TEST_ARCH':arch}
        display=(['--display-driver','x11','--rendering-driver','opengl3'] if os_name=='linux' else [])+['--rendering-method','gl_compatibility','--audio-driver','Dummy'] if a.gui else ['--headless']
        text=f.run('dialog',[f.godot,*display,'--editor','--path',str(f.project)],env=env,timeout=900)
        if 'GUARDED_EXPORT_PASS' not in text or 'SCRIPT ERROR:' in text or '\nERROR:' in text:raise RuntimeError(text[-6000:])
        unpacked=f.root/'exported';unpacked.mkdir()
        with zipfile.ZipFile(bundle) as archive:
            archive.extractall(unpacked)
            for item in archive.infolist():
                path=unpacked/item.filename
                if path.is_file():path.chmod((item.external_attr>>16)&0o777 or 0o644)
        runtime=f.run('exported-debug-runtime',[str(next(unpacked.glob('game.app/Contents/MacOS/*')) if os_name=='macos' else unpacked/('game.exe' if os_name=='windows' else 'game.'+arch)),'--headless'],env={**f.env,'PATH':os.environ.get('SystemRoot','C:/Windows')+'/System32' if os_name=='windows' else '/usr/bin:/bin'})
        if 'RUST_OBJECT_EXPORT_PASS' not in runtime:raise RuntimeError('Debug exported bundle did not execute')
        before=hashlib.sha256(bundle.read_bytes()).hexdigest()
        command=[sys.executable,str(f.addon/'tools/export_game.py'),'--godot',f.godot,'--project',str(f.project),'--os',os_name,'--arch',arch,'--preset','Desktop','--output',str(bundle),'--bundle','--debug']
        failed=False
        try:f.run('cli-failure',command,timeout=600)
        except RuntimeError:failed=True
        if not failed or hashlib.sha256(bundle.read_bytes()).hexdigest()!=before:raise RuntimeError('CLI replaced previous ZIP or accepted broken Rust')
        publication = f.run('publication', [sys.executable, str(f.addon/'tests/test_export_publication.py'), '-v'])
        checks = {'gui-export-failure':True, 'cli-export-failure':True,
                  'gui-export-success':True, 'bundle-executes':True,
                  'publication-rollback': 'test_every_partial_publish_failure_restores_previous_files' in publication,
                  'crash-recovery': 'test_killed_publisher_is_recovered_by_next_invocation' in publication}
        if not all(checks.values()):
            raise RuntimeError('Guarded export publication cases missing')
        assertions = [{'id':'feature.guarded-export-bundles','delivery':'workflow',
                       'status':'pass','checks':list(checks)}] if a.gui else []
        write_json(f.root/'result.json', {'status':'pass','provenance':f.provenance,
            'display':('x11' if os_name=='linux' else 'native') if a.gui else 'headless',
            'checks':checks, 'artifacts':[{'name':bundle.name,'sha256':before,'bytes':bundle.stat().st_size}],
            'contract_assertions':assertions})
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','error':str(error),'provenance':f.provenance});raise
if __name__=='__main__':main()
