#!/usr/bin/env python3
"""Fetch pinned official desktop Godot/template assets with release SHA-256 verification."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import copy
import subprocess
import tempfile
import urllib.request
import zipfile

VERSION='4.7.2'

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True);a=parser.parse_args()
    root=a.output.resolve();root.mkdir(parents=True,exist_ok=True)
    os_name={'Windows':'windows','Darwin':'macos'}[platform.system()]
    names={'windows':f'Godot_v{VERSION}-stable_win64.exe.zip','macos':f'Godot_v{VERSION}-stable_macos.universal.zip'}
    request=urllib.request.Request(f'https://api.github.com/repos/godotengine/godot-builds/releases/tags/{VERSION}-stable',headers={'User-Agent':'godot-rust-qualification'})
    if os.environ.get('GH_TOKEN'):request.add_header('Authorization','Bearer '+os.environ['GH_TOKEN'])
    with urllib.request.urlopen(request,timeout=120) as response:release=json.load(response)
    assets={asset['name']:asset for asset in release['assets']}
    verified=[]
    def download(name):
        asset=assets[name];expected=asset.get('digest','')
        if not expected.startswith('sha256:'):raise RuntimeError('Official asset digest missing: '+name)
        path=root/name
        if not path.exists() or 'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            urllib.request.urlretrieve(asset['browser_download_url'],path)
        if 'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise RuntimeError('Official download checksum mismatch')
        verified.append({'name':name,'sha256':expected.removeprefix('sha256:'),'bytes':path.stat().st_size})
        return path
    def extract(archive,folder,select=None):
        with zipfile.ZipFile(archive) as source:
            for info in source.infolist():
                if select and not select(info.filename):continue
                target=folder/info.filename
                if not target.resolve().is_relative_to(folder):raise RuntimeError('Archive path escapes extraction directory')
                source.extract(info,folder)
                if target.is_file() and os.name!='nt':target.chmod((info.external_attr>>16)&0o777 or 0o644)
    editor=root/'editor';editor.mkdir(exist_ok=True);extract(download(names[os_name]),editor)
    templates=root/'templates';templates.mkdir(exist_ok=True)
    extract(download(f'Godot_v{VERSION}-stable_export_templates.tpz'),templates,lambda n:Path(n).name in ['windows_debug_x86_64.exe','windows_release_x86_64.exe','macos.zip'])
    if os_name=='windows':
        binary=next(editor.rglob('*console.exe'))
        debug=templates/'templates/windows_debug_x86_64.exe';release=templates/'templates/windows_release_x86_64.exe'
    else:
        binary=editor/'Godot.app/Contents/MacOS/Godot'
        original=templates/'templates/macos.zip';arch=platform.machine().lower()
        if arch not in ['arm64','x86_64']:raise RuntimeError('Unsupported native macOS architecture')
        # Official 4.7.2 templates contain universal binaries. Godot's explicit
        # architecture preset looks for a corresponding thin binary by name.
        # Derive an SDK fixture, preserving the verified upstream archive.
        native=templates/('macos-native-'+arch+'.zip');found=set()
        with tempfile.TemporaryDirectory(prefix='native-template-',dir=root) as work:
            work=Path(work)
            with zipfile.ZipFile(original) as source,zipfile.ZipFile(native,'w',compression=zipfile.ZIP_DEFLATED) as target:
                for item in source.infolist():
                    data=source.read(item.filename);name=Path(item.filename).name
                    if name in ['godot_macos_debug.universal','godot_macos_release.universal']:
                        fat=work/name;thin=work/(name+'.thin');fat.write_bytes(data)
                        subprocess.run(['/usr/bin/lipo',str(fat),'-thin',arch,'-output',str(thin)],check=True)
                        item=copy.copy(item);item.filename=item.filename.removesuffix('universal')+arch;data=thin.read_bytes();found.add(name)
                    target.writestr(item,data)
        if len(found)!=2:raise RuntimeError('Official macOS template layout changed; refusing SDK substitution')
        verified.append({'name':native.name,'derived_from_sha256':hashlib.sha256(original.read_bytes()).hexdigest(),'sha256':hashlib.sha256(native.read_bytes()).hexdigest(),'arch':arch,'transformation':'Apple lipo -thin; only debug/release executable entries renamed'})
        debug=release=native
    values={'GODOT_BIN':str(binary),'GODOT_EXPORT_DEBUG_TEMPLATE':str(debug),'GODOT_EXPORT_RELEASE_TEMPLATE':str(release),'CARGO_TARGET_DIR':str(root/'cargo-target')}
    (root/'tools.json').write_text(json.dumps({'godot':VERSION,'host':platform.platform(),'official_assets':verified,'env':values},indent=2)+'\n', encoding='utf-8')
    if os.environ.get('GITHUB_ENV'):
        with open(os.environ['GITHUB_ENV'],'a',encoding='utf-8') as output:
            for key,value in values.items():output.write(key+'='+value+'\n')
    print(json.dumps(values,indent=2))
if __name__=='__main__':main()
