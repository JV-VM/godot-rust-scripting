#!/usr/bin/env python3
"""Package/install into an unrelated project; exercise safety, pool tasks and native callbacks."""
from contextlib import nullcontext
import os
import hashlib
import subprocess
from pathlib import Path
import re
import shutil
import tempfile
from batch_semantics_smoke import ADDON,run
import lifetime_contract_sources as lifetime
import worker_contract_sources as workers
import class_callback_sources as classes


def main():
    env=os.environ.copy();godot=env['GODOT_BIN']
    output=env.get('RUST_RUNTIME_CONTRACT_DIR')
    if output:Path(output).mkdir(parents=True,exist_ok=False)
    with (nullcontext(output) if output else tempfile.TemporaryDirectory(prefix='rust-runtime-contract-')) as temporary:
        root=Path(temporary);env['GODOT_RUST_SCRIPTING_DIST_DIR']=str(root/'dist')
        run(['python3',str(ADDON/'tools/package_rust_plugin.py')],env)
        addon=next((root/'dist').glob('godot-rust-scripting-v*/addons/rust_scripting'))
        project=root/'independent project';installed=project/'addons/rust_scripting';shutil.copytree(addon,installed)
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust runtime contracts"\n', encoding='utf-8')
        sources={**lifetime.SOURCES,**classes.SOURCES,'worker.rs':workers.SOURCE}
        for name,source in sources.items():(project/name).write_text(source, encoding='utf-8')
        (project/'replacement.tscn').write_text('[gd_scene format=3]\n[node name="Replacement" type="Node"]\n', encoding='utf-8')
        probes={'lifetime':lifetime.PROBE,'workers':workers.PROBE,'classes':classes.PROBE}
        for name,source in probes.items():(project/(name+'.gd')).write_text(source, encoding='utf-8')
        (root/'build.log').write_text(run(['python3',str(installed/'rust/build_editor.py')],env), encoding='utf-8')
        shutil.copy2(installed/'rust_scripting.gdextension.template',installed/'rust_scripting.gdextension')
        (root/'import.log').write_text(run([godot,'--headless','--editor','--path',str(project),'--import'],env), encoding='utf-8')
        def check_probes(prefix,release=False):
            for name,marker in [('lifetime','LIFETIME_CONTRACT_PASS'),('workers','WORKER_CONTRACT_PASS'),('classes','CLASS_CALLBACK_CONTRACT_PASS')]:
                result_file=root/('release-shutdown.txt' if release else 'debug-shutdown.txt')
                args=[*prefix,'--',name,str(result_file)] if release else [*prefix,'--script','res://'+name+'.gd','--',str(result_file)]
                output=run(args,env,timeout=20);(root/(('release-' if release else 'debug-')+name+'.log')).write_text(output, encoding='utf-8')
                if marker not in output:raise RuntimeError(output)
                if name=='workers' and (not result_file.exists() or result_file.read_text(encoding='utf-8')!='joined-cancelled'):raise RuntimeError('Shutdown did not cancel/join the running worker before process exit')
                print(('Release' if release else 'Debug')+' '+marker,flush=True)
        check_probes([godot,'--headless','--path',str(project)])
        native=next((installed/'rust/staged/debug').glob('*.so'));before=hashlib.sha256(native.read_bytes()).digest()
        bad=project/'forbidden_worker.rs'
        bad.write_text('''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script{fn ready(&mut self,owner:&mut Gd<Object>){let captured=owner.clone();let _=crate::tasks::spawn(move||captured.is_instance_valid());}}
''', encoding='utf-8')
        rejected=subprocess.run(['python3',str(installed/'rust/build_editor.py')],env=env,capture_output=True,text=True,timeout=180)
        (root/'worker-send-rejected.log').write_text(rejected.stdout+rejected.stderr, encoding='utf-8')
        if rejected.returncode==0 or 'cannot be sent between threads safely' not in rejected.stdout+rejected.stderr:raise RuntimeError('Worker captured a Gd or failed for an unexpected reason: '+rejected.stdout+rejected.stderr)
        if hashlib.sha256(native.read_bytes()).digest()!=before:raise RuntimeError('Rejected worker build replaced the staged library')
        bad.unlink();print('Gd capture rejected by Rust Send boundary; previous native binary preserved',flush=True)
        rejected=subprocess.run(['cargo','rustc','--manifest-path',str(installed/'rust/Cargo.toml'),'--lib','--','-Cpanic=abort'],env=env,capture_output=True,text=True,timeout=180)
        (root/'panic-abort-rejected.log').write_text(rejected.stdout+rejected.stderr, encoding='utf-8')
        if rejected.returncode==0 or 'Rust Scripting requires panic=unwind' not in rejected.stdout+rejected.stderr:raise RuntimeError('panic=abort was not rejected predictably: '+rejected.stdout+rejected.stderr)
        if hashlib.sha256(native.read_bytes()).digest()!=before:raise RuntimeError('Rejected panic strategy changed the staged library')
        print('panic=abort rejected; callback panic containment requires unwind',flush=True)
        if env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            for name,source in probes.items():
                runner=source.replace('extends SceneTree','extends Node').replace('func _initialize():','func _ready():').replace('root.','get_tree().root.').replace('await process_frame','await get_tree().process_frame').replace('await physics_frame','await get_tree().physics_frame')
                for method in ('quit','change_scene_to_file'):
                    runner=re.sub(r'(?<![.\w])'+method+r'\(', 'get_tree().'+method+'(',runner)
                runner=re.sub(r'(?<![.\w])current_scene','get_tree().current_scene',runner)
                runner=runner.replace('OS.get_cmdline_user_args()[0]','OS.get_cmdline_user_args()[1]')
                # Bare root passed as a Viewport argument also needs the active tree root.
                runner=re.sub(r'(?<![.\w])root\b','get_tree().root',runner)
                (project/('export_'+name+'.gd')).write_text(runner, encoding='utf-8')
            (project/'router.gd').write_text('extends Node\nfunc _ready():\n    var mode=OS.get_cmdline_user_args()[0]\n    var probe=load("res://export_"+mode+".gd").new()\n    get_tree().root.call_deferred("add_child",probe)\n', encoding='utf-8')
            (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://router.gd" id="1"]\n[node name="RuntimeProof" type="Node"]\nscript = ExtResource("1")\n', encoding='utf-8')
            (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust runtime contracts"\nrun/main_scene="res://main.tscn"\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n', encoding='utf-8')
            (project/'export_presets.cfg').write_text('[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/release="'+env['GODOT_EXPORT_RELEASE_TEMPLATE']+'"\n', encoding='utf-8')
            binary=root/'export/game.x86_64'
            (root/'export.log').write_text(run(['python3',str(installed/'tools/export_game.py'),'--godot',godot,'--project',str(project),'--os','linux','--arch','x86_64','--preset','Linux','--output',str(binary)],env,timeout=600), encoding='utf-8')
            check_probes([str(binary),'--headless'],True)

if __name__=='__main__':main()
