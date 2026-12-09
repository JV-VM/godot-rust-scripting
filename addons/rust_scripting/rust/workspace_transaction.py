"""Recoverable source-file transactions for previewed LSP resource operations.

Only project .rs files participate. Attached-script removal/moves require the
native FileSystem dependency updater and are rejected, never silently emulated.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, stat, uuid
from pathlib import Path
from contextlib import ExitStack
from library_transaction import atomic_bytes, sync_directory

MAX_BYTES=2*1024*1024
RESERVED={'target','staged','export','dist','build','node_modules'}

def target(project:Path, name:str)->Path:
    if not isinstance(name,str) or not name.startswith('res://') or not name.endswith('.rs') or '\\' in name:
        raise ValueError('Only project Rust source files may participate')
    parts=name[6:].split('/')
    if any(not p or p.startswith('.') or p in RESERVED for p in parts) or name.startswith('res://addons/rust_scripting/'):
        raise ValueError('Generated, hidden or unsafe source target rejected')
    path=project
    for part in parts:
        path=path/part
        if path.is_symlink():raise ValueError('Symlink source target rejected')
    if not path.resolve().is_relative_to(project):raise ValueError('Source target escapes project')
    if path.exists() and not path.is_file():raise ValueError('Source target is not a regular file')
    if not path.parent.is_dir():raise ValueError('Create the destination directory before the refactor')
    return path

def read(path):
    return path.read_bytes().decode('utf-8') if path.exists() else None

def check_plan(project,plan):
    if set(plan)!= {'before','after'} or not isinstance(plan['before'],dict) or not isinstance(plan['after'],dict):
        raise ValueError('Invalid workspace transaction plan')
    before,after=plan['before'],plan['after']
    if not before or before.keys()!=after.keys() or len(before)>256:raise ValueError('Invalid transaction target set')
    size=0
    for name in before:
        path=target(project,name)
        for source in [before[name],after[name]]:
            if source is not None and not isinstance(source,str):raise ValueError('Expected UTF-8 source or absent file')
            if source is not None:size+=len(source.encode())
        marked=before[name] is not None and before[name].split('\n',1)[0].strip()=='// godot-rust-script'
        if marked and (after[name] is None or after[name].split('\n',1)[0].strip()!='// godot-rust-script'):
            raise ValueError('Use Godot FileSystem for attached-script removal/moves or marker changes')
        if after[name] is None and Path(str(path)+'.uid').exists():
            raise ValueError('Use Godot FileSystem to move/remove UID-bearing Rust files')
    if size>MAX_BYTES:raise ValueError('Workspace transaction exceeds 2 MiB source budget')

def storage(project):
    for path in [project/'.godot',project/'.godot/rust_scripting',project/'.godot/rust_scripting/workspace-transactions']:
        if path.is_symlink():raise ValueError('Workspace journal directory cannot be a symlink')
    root=project/'.godot/rust_scripting/workspace-transactions';root.mkdir(parents=True,exist_ok=True)
    return root

def save(path,record):
    atomic_bytes(path,(json.dumps(record,ensure_ascii=False,sort_keys=True)+'\n').encode())

def fingerprint(plan):
    return hashlib.sha256(json.dumps(plan,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def load(project,path):
    if path.is_symlink():raise ValueError('Workspace journal cannot be a symlink')
    record=json.loads(path.read_text(encoding='utf-8'))
    if record.get('schema')!=1 or fingerprint(record['plan'])!=record.get('sha256'):raise ValueError('Workspace journal integrity failure')
    check_plan(project,record['plan'])
    return record

def matches(project,values):
    return all(read(target(project,name))==source for name,source in values.items())

def publish_file(path,source,mode):
    if source is None:
        path.unlink(missing_ok=True);sync_directory(path.parent)
    else:
        atomic_bytes(path,source.encode());path.chmod(mode)

def restore(project,record,side):
    # Refuse to overwrite edits made outside this transaction, including after
    # a crash. Keep the journal for deliberate conflict recovery in that case.
    for name in record['plan']['before']:
        actual=read(target(project,name))
        if actual not in [record['plan']['before'][name],record['plan']['after'][name]]:
            raise RuntimeError('Workspace recovery conflict; file and journal retained: '+name)
    for name,source in record['plan'][side].items():
        path=target(project,name)
        if read(path)!=source:publish_file(path,source,record['modes'].get(name,0o644))

def recover(project):
    from workspace_async import cleanup_prepared
    cleanup_prepared(project)
    from native_workspace_transaction import recover as native_recover
    rows=['native:'+identity for identity in native_recover(project)]
    for path in sorted(storage(project).glob('*.json')):
        if path.is_symlink():raise ValueError('Workspace journal cannot be a symlink')
        summary=json.loads(path.read_text(encoding='utf-8'))
        # Completed history is not a pending filesystem transaction. Later
        # folder moves must not make ordinary builds depend on old undo paths.
        if summary.get('schema')==1 and summary.get('state') in ['applied','undone']:continue
        record=load(project,path)
        if record['state'] not in ['applying','undoing','redoing','recovery-conflict']:continue
        try:restore(project,record,record['rollback_to'])
        except Exception:
            record['state']='recovery-conflict';save(path,record);raise
        record['state']='undone' if record['rollback_to']=='before' else 'applied';save(path,record)
        rows.append(path.stem)
    return rows

def transition(project,path,record,side):
    previous='after' if side=='before' else 'before'
    if not matches(project,record['plan'][previous]):raise RuntimeError('Rust source changed since preview/undo; no transaction applied')
    record.update(state='undoing' if side=='before' else ('redoing' if record['state']=='undone' else 'applying'),rollback_to=previous)
    save(path,record)
    try:
        for name,source in record['plan'][side].items():
            file_path=target(project,name)
            if read(file_path)!=source:publish_file(file_path,source,record['modes'].get(name,0o644))
    except Exception:
        try:
            restore(project,record,previous)
            record['state']='undone' if previous=='before' else 'applied';save(path,record)
        except Exception:
            record['state']='recovery-conflict';save(path,record)
        raise
    record['state']='undone' if side=='before' else 'applied';save(path,record)

def apply(project,plan):
    project=project.resolve();check_plan(project,plan);root=storage(project)
    if len(list(root.glob('*.json')))>=64 or sum(p.stat().st_size for p in root.glob('*.json'))>32*1024*1024:
        raise RuntimeError('Workspace journal retention limit reached; archive completed history before more file operations')
    if not matches(project,plan['before']):raise RuntimeError('Rust source changed since preview; original files preserved')
    identity=uuid.uuid4().hex;path=root/(identity+'.json')
    modes={name:stat.S_IMODE(target(project,name).stat().st_mode) if target(project,name).exists() else 0o644 for name in plan['before']}
    record={'schema':1,'state':'prepared','plan':plan,'sha256':fingerprint(plan),'modes':modes}
    transition(project,path,record,'after')
    return identity

def change(project,identity,side):
    if not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('Invalid workspace transaction ID')
    path=storage(project)/(identity+'.json');record=load(project,path)
    if record['state']!=('applied' if side=='before' else 'undone'):raise RuntimeError('Workspace transaction is not in the expected state')
    transition(project,path,record,side)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True)
    p.add_argument('--action',choices=['apply','undo','redo','recover'],required=True)
    p.add_argument('--request',type=Path);p.add_argument('--transaction');p.add_argument('--native',action='store_true');p.add_argument('--godot')
    a=p.parse_args();project=a.project.resolve()
    # Reuse the builder's stable ownership lock; editor operations never wait on
    # a compilation while blocking the main thread.
    from build_editor import file_lock
    try:
        storage(project)
        with ExitStack() as stack:
            stack.enter_context(file_lock(project/'.godot/rust_scripting/.build-editor.lock',wait=False))
            recovered=recover(project)
            if a.action=='apply':
                if not a.request:raise ValueError('Workspace request missing')
                plan=json.loads(a.request.read_text(encoding='utf-8'))
                if a.native:
                    from native_workspace_transaction import apply as native_apply
                    from build_editor import godot_executable
                    identity=native_apply(project,plan,a.godot or godot_executable())
                else:identity=apply(project,plan)
            elif a.action in ['undo','redo']:
                if a.native:
                    from native_workspace_transaction import change as native_change
                    native_change(project,a.transaction or '', 'before' if a.action=='undo' else 'after')
                else:change(project,a.transaction or '', 'before' if a.action=='undo' else 'after')
                identity=a.transaction
            else:identity=None
        updated=[]
        for item in recovered:
            if item.startswith('native:'):
                from native_workspace_transaction import load as native_load
                _,record=native_load(project,item[7:])
                updated.extend(name for name,row in record['files'].items() if row['kind']!='uid')
            else:
                record=load(project,storage(project)/(item+'.json'));updated.extend(record['plan']['before'])
        print(json.dumps({'status':'ok','transaction':identity,'recovered':recovered,'updated_paths':sorted(set(updated))}))
    except Exception as error:
        print(json.dumps({'status':'error','error':str(error)}));return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
