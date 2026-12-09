"""Recoverable multi-file export publication; call with an owned staging directory."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
from library_transaction import atomic_bytes,copy_checked


def digest(path):
    if path.is_symlink():return 'link:'+os.readlink(path)
    with path.open('rb') as file:return hashlib.file_digest(file,'sha256').hexdigest()


def relative_path(value):
    path=Path(value)
    if path.is_absolute() or '..' in path.parts or not path.parts:raise ValueError('Unsafe export journal path')
    return path


def restore(staging,output):
    journal=staging/'publication.json'
    if not journal.exists():return
    record=json.loads(journal.read_text(encoding='utf-8'))
    if record.get('schema')!=1 or record.get('output')!=str(output):raise ValueError('Export recovery journal belongs to another output')
    output_root=output.parent.resolve()
    rows=record['files']
    for row in reversed(rows):
        path=relative_path(row['path']);target=output.parent/path
        if not target.parent.resolve().is_relative_to(output_root):raise ValueError('Export target parent escapes output')
        if row['previous'] is None:
            if target.is_file() or target.is_symlink():target.unlink()
        elif not target.exists() or digest(target)!=row['previous']:
            backup=staging/'backup'/path
            if not backup.exists() and not backup.is_symlink():raise RuntimeError('Export rollback backup missing; recovery retained')
            if digest(backup)!=row['previous']:raise RuntimeError('Export rollback backup damaged; recovery retained')
            target.parent.mkdir(parents=True,exist_ok=True)
            if backup.is_symlink():
                temporary=target.with_name('.'+target.name+'.restore')
                temporary.symlink_to(os.readlink(backup));os.replace(temporary,target)
            else:copy_checked(backup,target)
    journal.unlink()


def recover(output):
    for staging in output.parent.glob('.rust-export-*'):
        if staging.is_symlink() or not staging.is_dir():continue
        journal=staging/'publication.json'
        if not journal.is_file():continue
        if json.loads(journal.read_text(encoding='utf-8')).get('output')!=str(output):continue
        restore(staging,output);shutil.rmtree(staging)


def publish(stage,staging,output):
    output_root=output.parent.resolve()
    stage_root=stage.resolve()
    rows=[]
    for file in sorted(stage.rglob('*')):
        if file.is_dir() and not file.is_symlink():continue
        path=file.relative_to(stage);relative_path(str(path));target=output.parent/path
        if not target.parent.resolve().is_relative_to(output_root):raise ValueError('Output parent symlink escapes publication root')
        if file.is_symlink() and not file.resolve().is_relative_to(stage_root):raise ValueError('Export symlink escapes payload')
        previous=None
        if target.exists() or target.is_symlink():
            if target.is_dir():raise ValueError('Cannot overwrite output directory with a file')
            previous=digest(target);backup=staging/'backup'/path;backup.parent.mkdir(parents=True,exist_ok=True)
            if target.is_symlink():backup.symlink_to(os.readlink(target))
            else:copy_checked(target,backup)
        rows.append({'path':str(path),'previous':previous})
    atomic_bytes(staging/'publication.json',json.dumps({'schema':1,'output':str(output),'files':rows}).encode())
    try:
        for row in rows:
            path=relative_path(row['path']);target=output.parent/path
            target.parent.mkdir(parents=True,exist_ok=True);os.replace(stage/path,target)
        (staging/'publication.json').unlink()
    except BaseException:
        restore(staging,output)
        raise
