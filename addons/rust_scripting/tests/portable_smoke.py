#!/usr/bin/env python3
"""Install a source-only package in an unrelated project and validate portable contracts."""
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import nullcontext
from batch_semantics_smoke import ADDON, run
from portable_sources import SAFETY, FACTORY, NETWORK, SAFETY_PROBE, FACTORY_PROBE, NETWORK_PROBE


def main():
    env=os.environ.copy();godot=env['GODOT_BIN']
    destination=env.get('RUST_PORTABLE_TEST_DIR')
    if destination:Path(destination).mkdir(parents=True,exist_ok=False)
    context=nullcontext(destination) if destination else tempfile.TemporaryDirectory(prefix='rust-portable-')
    with context as temporary:
        root=Path(temporary);env['GODOT_RUST_SCRIPTING_DIST_DIR']=str(root/'dist')
        run(['python3',str(ADDON/'tools/package_rust_plugin.py')],env)
        addon=next((root/'dist').glob('godot-rust-scripting-v*/addons/rust_scripting'))
        project=root/'unrelated project with spaces';installed=project/'addons/rust_scripting'
        shutil.copytree(addon,installed)
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Portable Rust Validation"\n', encoding='utf-8')
        (project/'safety.rs').write_text(SAFETY, encoding='utf-8')
        (project/'network.rs').write_text(NETWORK, encoding='utf-8')
        (project/'replacement.tscn').write_text('[gd_scene format=3]\n[node name="Replacement" type="Node"]\n', encoding='utf-8')
        for name,base in [('resource','Resource'),('reference','RefCounted'),('node','Node')]:
            (project/f'factory_{name}.rs').write_text(FACTORY.replace('BASE',base), encoding='utf-8')
        for name,source in [('safety',SAFETY_PROBE),('factory',FACTORY_PROBE),('network',NETWORK_PROBE)]:
            (project/f'{name}.gd').write_text(source, encoding='utf-8')
        (root/'build.log').write_text(run(['python3',str(installed/'rust/build_editor.py')],env), encoding='utf-8')
        shutil.copy2(installed/'rust_scripting.gdextension.template',installed/'rust_scripting.gdextension')
        (root/'import.log').write_text(run([godot,'--headless','--editor','--path',str(project),'--quit-after','100'],env), encoding='utf-8')
        for name,marker in [('safety','PORTABLE_SAFETY_PASS'),('factory','PORTABLE_FACTORY_PASS')]:
            output=run([godot,'--headless','--path',str(project),'--script',f'res://{name}.gd','--quit-after','1000000'],env,timeout=30)
            (root/f'{name}.log').write_text(output, encoding='utf-8')
            if marker not in output or 'call notification rejected' in output:raise RuntimeError(output)
            if name=='safety' and 'expected portable callback panic' not in output:raise RuntimeError('Missing deliberate panic diagnostic')
            print(marker,flush=True)
        def pair(prefix, proof):
            proof.mkdir(parents=True,exist_ok=True)
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            with (proof/'server.log').open('w', encoding='utf-8') as log:
                server=subprocess.Popen([*prefix,'server',str(port),str(proof)],env=env,stdout=log,stderr=subprocess.STDOUT)
                try:
                    deadline=time.monotonic()+15
                    while not (proof/'server.ready').exists():
                        if server.poll() is not None or time.monotonic()>deadline:raise RuntimeError((proof/'server.log').read_text(encoding='utf-8'))
                        time.sleep(0.05)
                    output=run([*prefix,'client',str(port),str(proof)],env,timeout=15)
                    (proof/'client.log').write_text(output, encoding='utf-8')
                    if 'PORTABLE_RPC_CLIENT_PASS' not in output:raise RuntimeError(output)
                    server.wait(timeout=15)
                    server_log=(proof/'server.log').read_text(encoding='utf-8')
                    if server.returncode or 'PORTABLE_RPC_SERVER_PASS' not in server_log or 'reentrant call rpc_id' in server_log:raise RuntimeError(server_log)
                    if not (proof/'server.pass').exists() or not (proof/'client.pass').exists():raise RuntimeError('Missing RPC results')
                finally:
                    if server.poll() is None:server.terminate();server.wait(timeout=10)
        prefix=[godot,'--headless','--path',str(project),'--script','res://network.gd','--quit-after','1000000','--']
        pair(prefix,root/'network-debug')
        print('Separate-process typed RPC, local execution, authority rejection and disconnect: OK',flush=True)
        if env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            for name,source in [('safety',SAFETY_PROBE),('factory',FACTORY_PROBE),('network',NETWORK_PROBE)]:
                runner=source.replace('extends SceneTree','extends Node').replace('func _initialize():','func _ready():').replace('root.','get_tree().root.').replace('await process_frame','await get_tree().process_frame').replace('await create_timer(', 'await get_tree().create_timer(')
                runner=re.sub(r'(?<![.\w])quit\(', 'get_tree().quit(',runner)
                runner=re.sub(r'(?<![.\w])current_scene', 'get_tree().current_scene',runner)
                (project/f'export_{name}.gd').write_text(runner, encoding='utf-8')
            (project/'router.gd').write_text('''extends Node
func _ready():
    var args=OS.get_cmdline_user_args()
    var mode="network" if args[0] in ["server","client"] else args[0]
    var probe=load("res://export_"+mode+".gd").new()
    get_tree().root.call_deferred("add_child",probe)
''', encoding='utf-8')
            (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://router.gd" id="1"]\n[node name="Validation" type="Node"]\nscript = ExtResource("1")\n', encoding='utf-8')
            config=(project/'project.godot').read_text(encoding='utf-8').replace('config/name="Portable Rust Validation"','config/name="Portable Rust Validation"\nrun/main_scene="res://main.tscn"')
            config+='\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n'
            (project/'project.godot').write_text(config, encoding='utf-8')
            (project/'export_presets.cfg').write_text('[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/release="'+env['GODOT_EXPORT_RELEASE_TEMPLATE']+'"\n', encoding='utf-8')
            binary=root/'export/game.x86_64'
            (root/'release-export.log').write_text(run(['python3',str(installed/'tools/export_game.py'),'--godot',godot,'--project',str(project),'--os','linux','--arch','x86_64','--preset','Linux','--output',str(binary)],env,timeout=600), encoding='utf-8')
            for mode,marker in [('safety','PORTABLE_SAFETY_PASS'),('factory','PORTABLE_FACTORY_PASS')]:
                output=run([str(binary),'--headless','--quit-after','1000000','--',mode],env,timeout=30)
                (root/f'release-{mode}.log').write_text(output, encoding='utf-8')
                if marker not in output:raise RuntimeError(output)
            if 'expected portable callback panic' not in (root/'release-safety.log').read_text(encoding='utf-8'):raise RuntimeError('Missing release panic diagnostic')
            pair([str(binary),'--headless','--quit-after','1000000','--'],root/'network-release')
            print('Standalone Linux release: safety, constructors, statics and two-process RPC OK',flush=True)

if __name__=='__main__':main()
