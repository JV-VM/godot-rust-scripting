#!/usr/bin/env python3
"""Build the explicit Rust target, export privately, publish only a complete result."""
from __future__ import annotations
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile
from export_transaction import recover, publish
from build_editor import file_lock


def digest(path):
    with path.open('rb') as file:return hashlib.file_digest(file,'sha256').hexdigest()


def resolve_preset(project, preset, os_name, arch):
    presets=configparser.ConfigParser(interpolation=None)
    presets.read(project/'export_presets.cfg',encoding='utf-8')
    section=next((name for name in presets.sections() if name.startswith('preset.') and not name.endswith('.options') and json.loads(presets[name].get('name','""'))==preset),None)
    if section is None:raise ValueError('Export preset not found: '+preset)
    platforms={'Linux':'linux','Windows Desktop':'windows','macOS':'macos','Android':'android','iOS':'ios'}
    if platforms.get(json.loads(presets[section]['platform']))!=os_name:raise ValueError('The preset platform does not match --os')
    options=presets[section+'.options'];architectures=[arch]
    if os_name=='android':
        architectures=[a for a,opt in [('arm64','arm64-v8a'),('x86_64','x86_64')] if options.get('architectures/'+opt,'false')=='true']
        if not architectures or any(options.get('architectures/'+a,'false')=='true' for a in ['armeabi-v7a','x86']):raise ValueError('Select Android ARM64 and/or x86_64')
    else:
        configured=json.loads(options.get('binary_format/architecture',json.dumps(arch)))
        if configured=='universal' and os_name=='macos':architectures=['x86_64','arm64']
        elif configured!=arch:raise ValueError('The preset architecture does not match --arch')
    return architectures, options


def target_presets(project, preset, os_name, arch):
    return resolve_preset(project, preset, os_name, arch)[0]


def bundle_tree(root, output):
    """ZIP preserves executable modes/symlinks; reject links escaping the bundle."""
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for file in sorted(root.rglob('*')):
            relative=file.relative_to(root).as_posix()
            if file.is_symlink():
                if not file.resolve().is_relative_to(root.resolve()):raise ValueError('Export symlink escapes bundle: '+relative)
                info=zipfile.ZipInfo(relative);info.create_system=3;info.external_attr=0o120777<<16
                archive.writestr(info,os.readlink(file))
            elif file.is_file():archive.write(file,relative)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip():raise RuntimeError('Export bundle failed ZIP integrity check')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--godot',required=True);p.add_argument('--project',required=True,type=Path)
    p.add_argument('--os',required=True);p.add_argument('--arch',required=True)
    p.add_argument('--preset',required=True);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--debug',action='store_true');p.add_argument('--bundle',action='store_true',help='Publish one atomic ZIP including executable, PCK and libraries')
    a=p.parse_args();project=a.project.resolve();output=a.output.resolve()
    if a.bundle and output.is_relative_to(project):p.error('Export outside the project to avoid packaging previous exports')
    try:
        with file_lock(project/'.godot/rust_scripting/.export-wrapper.lock', wait=False):
            output.parent.mkdir(parents=True,exist_ok=True)
            recover(output)
            architectures,options=resolve_preset(project,a.preset,a.os,a.arch)
            export_env={**os.environ,'GODOT_BIN':a.godot}
            # Derive the path from the actual chosen preset. An inherited shell
            # variable must never authorize a different template for this export.
            export_env.pop('RUST_CONTRACTS_EXPORT_TEMPLATE', None)
            mode = 'debug' if a.debug else 'release'
            template = json.loads(options.get('custom_template/'+mode, '""'))
            if template:
                if template.startswith('res://'):
                    template = project/template.removeprefix('res://')
                template = Path(template)
                export_env['RUST_CONTRACTS_EXPORT_TEMPLATE'] = str(
                    template if template.is_absolute() else project/template
                )
            helper=project/'addons/rust_scripting/rust/build_export.py'
            for arch in architectures:
                command=[sys.executable,str(helper),'--os',a.os,'--arch',arch]
                if a.debug:command.append('--debug')
                subprocess.run(command,check=True,env=export_env)
            output.parent.mkdir(parents=True,exist_ok=True)
            staging=Path(tempfile.mkdtemp(prefix='.rust-export-',dir=output.parent))
            try:
                stage=staging/'payload';stage.mkdir()
                name=output.name
                if a.bundle:name={'linux':'game.x86_64' if a.arch=='x86_64' else 'game.arm64','windows':'game.exe','macos':'game.app','android':'game.apk','ios':'game.ipa'}[a.os]
                binary=stage/name
                hook=staging/'hook-result.json'
                subprocess.run([a.godot,'--headless','--path',str(project),'--export-debug' if a.debug else '--export-release',a.preset,str(binary)],check=True,env={**export_env,'RUST_EXPORT_STATUS_FILE':str(hook)})
                if not hook.is_file() or json.loads(hook.read_text(encoding='utf-8')).get('rust_ready') is not True:
                    raise RuntimeError('Rust export hook missing or failed; enable Rust Scripting and rebuild before exporting')
                if not binary.exists():raise RuntimeError('Godot returned success without the requested output')
                receipt={'schema':1,'platform':a.os,'architectures':architectures,'profile':'debug' if a.debug else 'release','preset':a.preset,'files':[{'path':str(f.relative_to(stage)),'sha256':digest(f),'bytes':f.stat().st_size} for f in sorted(stage.rglob('*')) if f.is_file() and not f.is_symlink()]}
                if not receipt['files']:raise RuntimeError('Export produced an empty artifact')
                if a.bundle:
                    (stage/'rust-export-receipt.json').write_text(json.dumps(receipt,indent=2)+'\n', encoding='utf-8')
                    archive=staging/'candidate.zip';bundle_tree(stage,archive);os.replace(archive,output)
                else:
                    (stage/(output.name+'.rust-export.json')).write_text(json.dumps(receipt,indent=2)+'\n', encoding='utf-8')
                    publish(stage,staging,output)
            finally:
                # A failed rollback keeps backups/journal for the next invocation.
                if not (staging/'publication.json').exists():shutil.rmtree(staging)
            print('RUST_EXPORT_PUBLISHED:'+str(output),flush=True)
    except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError) as error:
        p.exit(1,'Rust export failed; candidate not committed (inspect retained recovery journal if any): '+str(error)+'\n')

if __name__=='__main__':main()
