"""Recoverable native-library promotion. Call under build_lock; never load into Python."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def digest(path: Path) -> str:
    with path.open('rb') as stream: return hashlib.file_digest(stream, 'sha256').hexdigest()


def text(path: Path) -> str:
    # Preserve descriptor line endings/comments byte-for-byte through rollback.
    with path.open('r',encoding='utf-8',newline='') as stream:return stream.read()


def sync_directory(path: Path) -> None:
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)


def atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path); sync_directory(path.parent)
    finally: temporary.unlink(missing_ok=True)


def copy_checked(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.library-', suffix='.tmp', dir=destination.parent)
    os.close(fd); temporary = Path(name)
    try:
        with source.open('rb') as src, temporary.open('wb') as dst:
            shutil.copyfileobj(src, dst); dst.flush(); os.fsync(dst.fileno())
        shutil.copymode(source, temporary)
        if digest(temporary) != digest(source): raise RuntimeError('Native library copy failed integrity check')
        os.replace(temporary, destination); sync_directory(destination.parent)
    finally: temporary.unlink(missing_ok=True)


def probe(source: Path, godot: str) -> None:
    """A real isolated Godot process checks registration before promotion."""
    with tempfile.TemporaryDirectory(prefix='rust-native-validation-') as temp:
        root = Path(temp)
        copy_checked(source, root/source.name)
        (root/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust native candidate validation"\n')
        (root/'.godot').mkdir()
        (root/'.godot/extension_list.cfg').write_text('res://candidate.gdextension\n')
        (root/'candidate.gdextension').write_text('[configuration]\nentry_symbol="gdext_rust_init"\ncompatibility_minimum="4.7"\nreloadable=false\n[libraries]\nlinux="res://'+source.name+'"\nwindows="res://'+source.name+'"\nmacos="res://'+source.name+'"\n')
        (root/'probe.gd').write_text('''extends SceneTree
func _initialize():
    var found=false
    for i in range(Engine.get_script_language_count()):
        if Engine.get_script_language(i).is_class("RustScriptLanguage"):found=true
    if not found or not ClassDB.class_exists("RustScript"):
        push_error("Rust candidate registration failed");quit(1);return
    print("RUST_NATIVE_CANDIDATE_VALID");quit(0)
''')
        try:
            result = subprocess.run([godot,'--headless','--path',str(root),'--script','res://probe.gd'], capture_output=True, text=True, timeout=45)
        except subprocess.TimeoutExpired as error:
            output=(error.stdout or b'')+(error.stderr or b'')
            raise RuntimeError('Candidate validation timed out:\n'+output.decode(errors='replace')[-5000:]) from error
        if result.returncode or 'RUST_NATIVE_CANDIDATE_VALID' not in result.stdout:
            raise RuntimeError(f'Candidate validation failed (exit {result.returncode}):\n'+(result.stdout+result.stderr)[-5000:])


def paths(root: Path, destination: Path) -> tuple[Path, Path]:
    return destination.parent/'.versions', root/'staged'/'.transaction.json'


def recover(root: Path, destination: Path) -> None:
    versions, journal = paths(root, destination)
    if not journal.exists(): return
    record = json.loads(journal.read_text())
    if record.get('format') != 1: raise RuntimeError('Unknown Rust staging transaction; refusing to overwrite')
    key=record.get('library')
    if key is not None and (not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key)):
        raise RuntimeError('Invalid rollback digest; transaction retained')
    # Only fixed targets, never paths read from an untrusted journal.
    entries = [(destination, record['library'], True),
               (destination.parent/'.plugin-version', record['version'], False),
               (root.parent/'rust_scripting.gdextension', record['descriptor'], False),
               (versions/'history.json', record['history'], False)]
    for path, old, binary in entries:
        if old is None:
            path.unlink(missing_ok=True)
        elif binary:
            archived = versions/(old+destination.suffix)
            if not archived.is_file() or digest(archived) != old:
                raise RuntimeError('Rollback archive missing/damaged; transaction retained for recovery')
            if not path.exists() or digest(path)!=old:copy_checked(archived, path)
        else:
            atomic_bytes(path, old.encode())
    journal.unlink(); sync_directory(journal.parent)
    print('Recovered interrupted Rust library transaction', flush=True)


def retain(source: Path, versions: Path, suffix: str) -> str:
    key = digest(source); archived = versions/(key+suffix)
    if not archived.exists(): copy_checked(source, archived)
    if digest(archived) != key: raise RuntimeError('Archived Rust library is damaged')
    return key


def promote(root: Path, source: Path, destination: Path, *, godot: str | None = None,
            activate: bool = False, version: str | None = None) -> None:
    retention = int(os.environ.get("RUST_SCRIPTING_RETAIN_BUILDS", "3"))
    if not 2 <= retention <= 32: raise ValueError("RUST_SCRIPTING_RETAIN_BUILDS must be between 2 and 32")
    recover(root, destination)
    if not source.is_file(): raise FileNotFoundError(source)
    versions, journal = paths(root, destination)
    versions.mkdir(parents=True, exist_ok=True)
    old_digest = retain(destination, versions, destination.suffix) if destination.exists() else None
    new_digest = retain(source, versions, destination.suffix)
    candidate = versions/(new_digest+destination.suffix)
    if old_digest:
        metadata=versions/(old_digest+'.json')
        if not metadata.exists():atomic_bytes(metadata,json.dumps({'plugin_version':text(destination.parent/'.plugin-version').strip() if (destination.parent/'.plugin-version').exists() else None}).encode())
    if version:atomic_bytes(versions/(new_digest+'.json'),json.dumps({'plugin_version':version}).encode())
    stamp = destination.parent/'.plugin-version'; descriptor = root.parent/'rust_scripting.gdextension'
    old_history = text(versions/'history.json') if (versions/'history.json').exists() else None
    history = json.loads(old_history) if old_history else []
    if not isinstance(history, list): raise RuntimeError('Invalid Rust version history; refusing promotion')
    new_version = version+'\n' if version else (text(stamp) if stamp.exists() else None)
    new_descriptor = text(descriptor) if descriptor.exists() else (text(root.parent/'rust_scripting.gdextension.template') if activate else None)
    if godot: probe(candidate, godot)
    # Matching bytes are safe only after pending recovery and explicit validation.
    if old_digest == new_digest and (text(stamp) if stamp.exists() else None) == new_version and (text(descriptor) if descriptor.exists() else None) == new_descriptor:
        print(f'Rust library already staged: {destination}', flush=True); return
    record = dict(format=1, library=old_digest, version=text(stamp) if stamp.exists() else None,
                  descriptor=text(descriptor) if descriptor.exists() else None, history=old_history)
    atomic_bytes(journal, json.dumps(record).encode())
    try:
        if old_digest!=new_digest:copy_checked(candidate, destination)
        if new_version is not None and new_version!=record['version']: atomic_bytes(stamp, new_version.encode())
        if new_descriptor is not None and new_descriptor!=record['descriptor']: atomic_bytes(descriptor, new_descriptor.encode())
        for key in (old_digest, new_digest):
            if key and (not history or history[-1] != key): history.append(key)
        atomic_bytes(versions/'history.json', json.dumps(history[-retention:]).encode())
        journal.unlink(); sync_directory(journal.parent)
    except BaseException:
        recover(root, destination)
        raise
    # Cleanup runs after commit; preserve all referenced versions and the current binary.
    keep = set(history[-retention:]) | {new_digest}
    for archived in versions.glob('*'+destination.suffix):
        if archived.stem not in keep:
            try:
                archived.unlink(); (versions/(archived.stem+'.json')).unlink(missing_ok=True)
            except OSError: pass  # Cleanup failure cannot invalidate a committed build.
    print(f'Staged validated Rust library: {destination}' if godot else f'Staged Rust library: {destination}', flush=True)
