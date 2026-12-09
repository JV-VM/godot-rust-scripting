"""Source-upgrade preparation and crash recovery; the caller holds the project install lock."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import uuid

RECEIPT = '.package-manifest.json'
GENERATION = '.install-generation'


def sha(path: Path) -> str:
    with path.open('rb') as f: return hashlib.file_digest(f, 'sha256').hexdigest()


def atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as f: json.dump(value, f, sort_keys=True);f.flush();os.fsync(f.fileno())
    os.replace(temporary,path)
    sync(path.parent)


def sync(directory: Path) -> None:
    if os.name == 'nt': return
    fd=os.open(directory,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)


def make_receipt(addon: Path) -> dict:
    # The source-only tree is already filtered by the packager/installer.
    files={p.relative_to(addon).as_posix():sha(p) for p in addon.rglob('*') if p.is_file() and p.name not in (RECEIPT,GENERATION) and '__pycache__' not in p.parts and p.suffix!='.pyc'}
    value={'format':1,'files':files,'cargo_manifest':(addon/'rust/Cargo.toml').read_text(encoding='utf-8')}
    atomic(addon/RECEIPT,value)
    return value


def canonical_receipt(value: dict) -> dict:
    files={}
    for original,digest in value['files'].items():
        name=original.replace('\\','/');path=PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or ':' in name or not path.parts:raise RuntimeError('Invalid vendor receipt path')
        if name in files:raise RuntimeError('Duplicate normalized vendor receipt path')
        files[name]=digest
    return {**value,'files':files}


def receipt(addon: Path, baseline: Path | None) -> dict:
    if (addon/RECEIPT).is_file(): return canonical_receipt(json.loads((addon/RECEIPT).read_text(encoding='utf-8')))
    if baseline is None:
        raise RuntimeError('Legacy installation has no release receipt. Supply --baseline /path/to/old-release/addons/rust_scripting; no files were replaced.')
    if not (baseline/'plugin.cfg').is_file():raise RuntimeError('Baseline is not an extracted old release add-on')
    return {'format':1,'files':{p.relative_to(baseline).as_posix():sha(p) for p in baseline.rglob('*') if p.is_file() and p.name not in (RECEIPT,GENERATION) and '__pycache__' not in p.parts and p.suffix!='.pyc'},'cargo_manifest':(baseline/'rust/Cargo.toml').read_text(encoding='utf-8')}


def prepare(current: Path, source: Path, pending: Path, ignore, baseline: Path | None) -> dict:
    previous=receipt(current,baseline)
    if previous.get('format')!=1: raise RuntimeError('Unsupported release receipt')
    for name,expected in previous['files'].items():
        relative=Path(name)
        if relative.is_absolute() or '..' in relative.parts:raise RuntimeError('Invalid path in release receipt')
        if (current/relative).is_symlink():raise RuntimeError('Managed files must not be symlinks: '+name)
        if name=='rust/Cargo.toml':continue
        path=current/name
        if not path.is_file() or sha(path)!=expected:
            raise RuntimeError('Managed source was modified or removed; merge it before upgrading: '+name)
    # Compare baseline manifests semantically; preserve the user's exact text on success.
    import tomllib
    original=(current/'rust/Cargo.toml').read_bytes()
    old=tomllib.loads(previous['cargo_manifest']);new=tomllib.loads((source/'rust/Cargo.toml').read_text(encoding='utf-8'))
    if old!=new:
        raise RuntimeError('Upstream Cargo.toml changed. Review/merge the new dependency requirements before upgrade; existing files were preserved.')
    shutil.copytree(current,pending,ignore=ignore,symlinks=True)
    for name in previous['files']:
        path=pending/name
        if path.is_file():path.unlink()
    # Unmanaged user files survive; never replace one with an incoming managed path.
    for path in source.rglob('*'):
        if not path.is_file():continue
        relative=path.relative_to(source)
        if path.name==RECEIPT:continue
        target=pending/relative
        if any(parent.is_symlink() for parent in [target,*target.parents] if parent!=pending.parent):raise RuntimeError('Incoming file crosses a symlink: '+str(relative))
        if target.exists() and relative.as_posix() not in previous['files']:
            if not target.is_file() or sha(target)!=sha(path):raise RuntimeError('Incoming release collides with a user file: '+str(relative))
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
    (pending/'rust/Cargo.toml').write_bytes(original)
    # Receipt describes incoming vendor sources, not the project's custom manifest.
    value=json.loads((source/RECEIPT).read_text(encoding='utf-8'))
    atomic(pending/RECEIPT,value)
    return snapshot(current,previous)


def snapshot(addon: Path, info: dict) -> dict:
    names=set(info['files'])|{'rust/Cargo.toml','rust_scripting.gdextension'}
    # Also detect user-file additions/deletions/edits while the candidate compiles.
    for path in addon.rglob('*'):
        if path.is_file() and not any(part in ('target','staged','export','__pycache__') for part in path.relative_to(addon).parts):names.add(path.relative_to(addon).as_posix())
    return {name:sha(addon/name) if (addon/name).is_file() else None for name in names}


def recover(project: Path) -> None:
    journal=project/'.godot/rust_scripting/install-transaction.json'
    if not journal.exists():return
    record=json.loads(journal.read_text(encoding='utf-8'))
    token=record.get('token','')
    if len(token)!=32 or any(c not in '0123456789abcdef' for c in token):raise RuntimeError('Invalid installation journal; refusing recovery')
    addons=project/'addons';destination=addons/'rust_scripting'
    pending=addons/('.rust_scripting.installing-'+token)
    backup=addons/('.rust_scripting.previous-'+token)
    if record.get('committed'):
        if backup.exists():
            retained=addons/'.rust_scripting.previous'
            if retained.exists():shutil.rmtree(retained)
            backup.rename(retained)
    elif backup.exists():
        if destination.exists():
            tag=destination/GENERATION
            if not tag.exists() or tag.read_text(encoding='utf-8')!=token:raise RuntimeError('Destination changed during recovery; previous installation retained')
            shutil.rmtree(destination)
        backup.rename(destination)
    elif not record['had_previous'] and destination.exists():
        tag=destination/GENERATION
        if not tag.exists() or tag.read_text(encoding='utf-8')!=token:raise RuntimeError('Unrecognized installation; refusing to remove it')
        shutil.rmtree(destination)
    if pending.exists():shutil.rmtree(pending)
    journal.unlink();sync(addons);sync(journal.parent)
    print('Recovered Rust installation transaction',flush=True)


def commit(project: Path, pending: Path, token: str, expected: dict | None) -> None:
    destination=project/'addons/rust_scripting'
    if expected is not None:
        # A baseline-driven legacy upgrade need not modify the old installation to add a receipt.
        actual=snapshot(destination,{'files':expected})
        if actual!=expected:raise RuntimeError('Installed sources changed while building; upgrade cancelled')
    journal=project/'.godot/rust_scripting/install-transaction.json'
    backup=project/'addons'/('.rust_scripting.previous-'+token)
    record={'format':1,'token':token,'had_previous':destination.exists(),'committed':False}
    (pending/GENERATION).write_text(token, encoding='utf-8')
    atomic(journal,record)
    try:
        if destination.exists():destination.rename(backup);sync(destination.parent)
        pending.rename(destination);sync(destination.parent)
        record['committed']=True;atomic(journal,record)
    except BaseException:
        recover(project);raise
    recover(project)
