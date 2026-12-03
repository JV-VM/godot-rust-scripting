"""Stable build-script inputs. Cargo owns pure crates; the bridge owns marked scripts."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
from library_transaction import atomic_bytes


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
            if name.endswith(('.scn','.res')):
                from binary_sources import sources, MAX_BYTES
                if path.stat().st_size>MAX_BYTES:
                    raise ValueError(str(path)+': binary source discovery exceeds 64 MiB; use an external .rs or a smaller text container')
                data=path.read_bytes()
                if not sources(data):continue
            else:
                data=path.read_bytes()
            if name.endswith('.rs'):
                if data.split(b'\n',1)[0].strip() != b'// godot-rust-script':
                    continue
            elif not name.endswith(('.scn','.res')) and b'type="RustScript"' not in data:
                continue
            uid = Path(str(path)+'.uid')
            rows.append({'path':path.relative_to(project).as_posix(),
                         'sha256':hashlib.sha256(data).hexdigest(),
                         'uid':uid.read_text(encoding='utf-8').strip() if uid.is_file() else None})
    target = project/'.godot/rust_scripting/script-inputs.json'
    content = (json.dumps(rows, sort_keys=True, indent=2)+'\n').encode()
    if not target.is_file() or target.read_bytes() != content:
        atomic_bytes(target, content)
    return target
