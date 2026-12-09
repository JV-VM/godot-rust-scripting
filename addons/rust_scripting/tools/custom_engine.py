#!/usr/bin/env python3
"""Prepare/build the optional patched Godot alongside the official installation.

No system packages, Steam files or project files are replaced. The result is a
local unqualified editor, not a release or proof that all contracts are complete.
"""
from __future__ import annotations
import argparse, hashlib, json, os, platform, shutil, subprocess, sys, tarfile, urllib.request, zipfile
from pathlib import Path

SPEC=Path(__file__).resolve().parents[1]/'engine/4.7.2-contracts-v1'

def digest(path):
    with path.open('rb') as file:return hashlib.file_digest(file,'sha256').hexdigest()

def fetch(url,path,expected):
    if path.is_file():
        if digest(path)!=expected:raise RuntimeError('Cached download hash mismatch; preserved for inspection: '+str(path))
        return
    temp=path.with_suffix(path.suffix+'.partial')
    with urllib.request.urlopen(url,timeout=60) as stream,temp.open('wb') as file:
        while chunk:=stream.read(2*1024*1024):file.write(chunk)
    if digest(temp)!=expected:raise RuntimeError('Download hash mismatch; not extracted: '+str(temp))
    temp.replace(path)

def audit_source(source,archive,spec):
    """Check every pinned archive file, not just the files touched by our patch."""
    with tarfile.open(archive) as package:
        for member in package:
            if not member.isfile():continue
            relative=Path(*Path(member.name).parts[1:]).as_posix()
            target=source/relative
            expected=spec['files'].get(relative)
            allowed={expected['before_sha256'],expected['after_sha256']} if expected else {hashlib.file_digest(package.extractfile(member),'sha256').hexdigest()}
            if target.is_symlink() or not target.is_file() or digest(target) not in allowed:
                raise RuntimeError('Modified pinned source preserved; no trusted editor build: '+relative)

def source_tree(cache,spec):
    source=cache/'source';archive=cache/'godot-source.tar.gz'
    fetch(spec['source_url'],archive,spec['source_sha256'])
    if not source.exists():
        pending=cache/'unpacked'
        if pending.exists():raise RuntimeError('Interrupted source extraction retained: '+str(pending))
        with tarfile.open(archive) as package:
            for member in package.getmembers():
                path=Path(member.name)
                if member.issym() or member.islnk() or path.is_absolute() or '..' in path.parts:raise RuntimeError('Unsafe source archive member')
            package.extractall(pending,filter='data')
        roots=list(pending.iterdir())
        if len(roots)!=1:raise RuntimeError('Unexpected source archive root')
        roots[0].rename(source);pending.rmdir()
    audit_source(source,archive,spec)
    states=[]
    for name,row in spec['files'].items():
        value=digest(source/name)
        states.append('before' if value==row['before_sha256'] else 'after' if value==row['after_sha256'] else 'unknown')
    patch=SPEC/spec['patch']
    if digest(patch)!=spec['patch_sha256']:raise RuntimeError('Patch hash mismatch')
    if all(state=='before' for state in states):
        subprocess.run(['git','apply','--check',str(patch)],cwd=source,check=True)
        subprocess.run(['git','apply',str(patch)],cwd=source,check=True)
    elif not all(state=='after' for state in states):raise RuntimeError('Modified/partially patched source preserved; no build attempted')
    return source

def tooling(cache,spec):
    root=cache/'tooling';root.mkdir(exist_ok=True)
    version=spec['scons']['version']
    path=cache/('scons-'+version+'.whl')
    fetch(spec['scons']['wheel_url'],path,spec['scons']['wheel_sha256'])
    with zipfile.ZipFile(path) as package:
        for name in package.namelist():
            p=Path(name)
            if p.is_absolute() or '..' in p.parts:raise RuntimeError('Unsafe SCons wheel')
        package.extractall(root)
    return root

def main():
    global SPEC
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile",choices=["contracts-v1","contracts-v2"],default="contracts-v1")
    p.add_argument('--cache',type=Path)
    p.add_argument('--build-templates', action='store_true',
                   help='Build matching Linux debug/release templates alongside the v2 editor')
    p.add_argument('--build',action='store_true');p.add_argument('--jobs',type=int,default=2);a=p.parse_args()
    if a.build_templates and (not a.build or a.profile != 'contracts-v2'):
        p.error('--build-templates requires --build --profile contracts-v2')
    if sys.platform!='linux':p.error('This optional build recipe is currently Linux-only; other hosts are unqualified')
    if a.build and platform.machine().lower() not in ['x86_64','amd64']:p.error('The optional build recipe currently requires a native Linux x86_64 host')
    if not 1<=a.jobs<=4:p.error('Use 1–4 jobs to bound compiler memory')
    SPEC=SPEC.parent/("4.7.2-"+a.profile)
    cache=(a.cache or Path(os.environ.get("XDG_CACHE_HOME",str(Path.home()/".cache")))/("godot-rust-validation/custom-engine/4.7.2-"+a.profile)).expanduser().resolve()
    if cache.is_relative_to(SPEC.parents[3]):p.error('Keep the optional engine cache outside the plugin repository')
    if any((parent/'project.godot').exists() for parent in [cache,*cache.parents]):p.error('The engine cache must be outside Godot projects')
    cache.mkdir(parents=True,exist_ok=True)
    if a.build and shutil.disk_usage(cache).free<12*1024**3:p.error('At least 12 GiB free is required before building the optional editor')
    sys.path.insert(0,str(SPEC.parents[1]/'rust'))
    from build_editor import file_lock
    spec=json.loads((SPEC/'manifest.json').read_text(encoding='utf-8'))
    with file_lock(cache/'.engine-build.lock',wait=False):
        source=source_tree(cache,spec)
        record={'profile':spec['profile'],'status':'prepared-not-qualified','source_commit':spec['upstream_commit'],'source_sha256':spec['source_sha256'],'patch_sha256':spec['patch_sha256'],'cache':str(cache),'features':spec['features']}
        if a.build:
            tool=tooling(cache,spec)
            env={**os.environ,'PYTHONPATH':str(tool),'BUILD_NAME':spec.get('build_name','rust_contracts_v1')}
            command=[sys.executable,'-m','SCons','-C',str(source),'platform=linuxbsd','target=editor','arch=x86_64','dev_build=no','debug_symbols=no','optimize=size','lto=none','vulkan=no','opengl3=yes','wayland=no','dbus=no','-j'+str(a.jobs)]
            record['command']=command;record['renderer_scope']='OpenGL/X11; Vulkan/Wayland/D-Bus disabled in this recipe'
            (cache/'build-attempt.json').write_text(json.dumps(record,indent=2)+'\n', encoding='utf-8')
            with (cache/'build.log').open('w', encoding='utf-8') as log:
                result=subprocess.run(command,env=env,stdout=log,stderr=subprocess.STDOUT)
            if result.returncode:raise RuntimeError('Optional editor build failed; see '+str(cache/'build.log'))
            for name,row in spec['files'].items():
                if digest(source/name)!=row['after_sha256']:raise RuntimeError('Patched source changed during build')
            audit_source(source,cache/'godot-source.tar.gz',spec)
            binary=source/'bin/godot.linuxbsd.editor.x86_64'
            key=digest(binary);published=cache/'editors'/key/'godot'
            published.parent.mkdir(parents=True,exist_ok=True)
            if published.exists() and digest(published)!=key:raise RuntimeError('Retained editor was modified; original preserved')
            if not published.exists():shutil.copy2(binary,published)
            (published.parent/'_sc_').touch(exist_ok=True)
            record.update(status='built-not-qualified',binary=str(published),binary_sha256=key,version=subprocess.check_output([str(published),'--version'],text=True).strip())
            if a.build_templates:
                templates = {}
                for mode in ('debug', 'release'):
                    target = 'template_' + mode
                    args = [arg if arg != 'target=editor' else 'target='+target for arg in command]
                    with (cache/(target+'.log')).open('w', encoding='utf-8') as log:
                        subprocess.run(args, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
                    candidate = source/'bin'/('godot.linuxbsd.'+target+'.x86_64')
                    checksum = digest(candidate)
                    version = subprocess.check_output([str(candidate), '--version'], text=True).strip()
                    if version != record['version']:
                        raise RuntimeError(f'{target} version differs from the editor')
                    output = cache/'templates'/checksum/candidate.name
                    output.parent.mkdir(parents=True, exist_ok=True)
                    if not output.exists():
                        shutil.copy2(candidate, output)
                    if digest(output) != checksum:
                        raise RuntimeError(f'Retained template digest differs for {mode}')
                    templates[mode] = {'binary': str(output), 'sha256': checksum,
                                       'version': version, 'command': args}
                audit_source(source,cache/'godot-source.tar.gz',spec)
                record['templates'] = templates
        (cache/('build-record.json' if a.build else 'prepare-record.json')).write_text(json.dumps(record,indent=2)+'\n', encoding='utf-8')
        print(json.dumps(record,indent=2))
    return 0
if __name__=='__main__':raise SystemExit(main())
