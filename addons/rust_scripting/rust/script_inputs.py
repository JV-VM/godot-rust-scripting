"""Stable build-script inputs. Cargo owns pure crates; the bridge owns marked scripts."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
from library_transaction import atomic_bytes


CHUNK_SIZE = 256 * 1024
SCRIPT_MARKER = b'// godot-rust-script'
SCENE_MARKER = b'type="RustScript"'


def rust_source_digest(path: Path) -> str | None:
    with path.open('rb') as source:
        digest = hashlib.sha256()
        remaining_marker = SCRIPT_MARKER
        while chunk := source.readline(CHUNK_SIZE):
            digest.update(chunk)
            end_of_line = chunk.endswith(b'\n')
            if remaining_marker == SCRIPT_MARKER:
                chunk = chunk.lstrip()
            prefix = chunk[:len(remaining_marker)]
            if not remaining_marker.startswith(prefix) or chunk[len(prefix):].strip():
                return None
            remaining_marker = remaining_marker[len(prefix):]
            if end_of_line:
                break
        if remaining_marker:
            return None
        for chunk in iter(lambda: source.read(CHUNK_SIZE), b''):
            digest.update(chunk)
    return digest.hexdigest()


def text_scene_digest(path: Path) -> str | None:
    digest = hashlib.sha256()
    found = False
    tail = b''
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(CHUNK_SIZE), b''):
            digest.update(chunk)
            if not found:
                search = tail + chunk
                found = SCENE_MARKER in search
                tail = search[-(len(SCENE_MARKER) - 1):]
    return digest.hexdigest() if found else None


def binary_scene_digest(path: Path) -> str | None:
    from binary_sources import sources, MAX_BYTES

    with path.open('rb') as source:
        # Bound the read itself in case the resource grows after the size check.
        data = source.read(MAX_BYTES + 1) if os.fstat(source.fileno()).st_size <= MAX_BYTES else None
    if data is None or len(data) > MAX_BYTES:
        raise ValueError(f'{path}: binary source discovery exceeds 64 MiB; use an external .rs or a smaller text container')
    return hashlib.sha256(data).hexdigest() if sources(data) else None


def prepare(root: Path) -> Path:
    project = root.parents[2]
    rows = []
    for folder, dirs, files in os.walk(project, followlinks=False):
        parent = Path(folder)
        dirs[:] = sorted(d for d in dirs if d not in {'target','.godot','.codex','.git','dist','build'}
                         and not (parent/d).is_symlink() and not (parent/d/'.gdignore').exists()
                         and not (parent == project/'addons' and (d == 'rust_scripting' or d.startswith('.rust_scripting.'))))
        for name in sorted(files):
            if not name.endswith(('.rs','.tscn','.tres','.scn','.res')):
                continue
            path = parent/name
            if path.is_symlink():
                continue
            if name.endswith('.rs'):
                digest = rust_source_digest(path)
            elif name.endswith(('.scn', '.res')):
                digest = binary_scene_digest(path)
            else:
                digest = text_scene_digest(path)
            if digest is None:
                continue
            uid = Path(str(path)+'.uid')
            rows.append({'path':path.relative_to(project).as_posix(),
                         'sha256':digest,
                         'uid':uid.read_text(encoding='utf-8').strip() if uid.is_file() else None})
    target = project/'.godot/rust_scripting/script-inputs.json'
    content = (json.dumps(rows, sort_keys=True, indent=2)+'\n').encode()
    if not target.is_file() or target.read_bytes() != content:
        atomic_bytes(target, content)
    return target
