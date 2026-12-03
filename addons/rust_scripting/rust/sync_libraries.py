#!/usr/bin/env python3
"""TOML-aware project library discovery; only generated dependency text is owned here."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tomllib
from library_transaction import atomic_bytes
from build_editor import file_lock

PROJECT_BEGIN = '# BEGIN PROJECT RUST LIBRARIES\n'
PROJECT_END = '# END PROJECT RUST LIBRARIES\n'
AUTO_BEGIN = '# BEGIN AUTO-DISCOVERED RUST LIBRARIES\n'
AUTO_END = '# END AUTO-DISCOVERED RUST LIBRARIES\n'
SKIP = {'target', '.godot', '.codex', '.git', 'dist', 'build'}


def document(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def discover(project: Path) -> dict:
    crates = {}
    for folder, dirs, files in os.walk(project, followlinks=False):
        parent = Path(folder)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (parent/d).is_symlink()
                         and not (parent/d/'.gdignore').exists()
                         and not (parent == project/'addons' and (d == 'rust_scripting' or d.startswith('.rust_scripting.'))))
        if 'Cargo.toml' not in files:
            continue
        manifest = document(parent/'Cargo.toml')
        package = manifest.get('package', {})
        if not package or not ((parent/'src/lib.rs').is_file() or 'lib' in manifest):
            continue
        name = package['name']
        if name in crates:
            raise ValueError('Multiple project crates use the same package name: '+name)
        if name == 'godot_rust_scripting':
            raise ValueError('A project crate cannot use the add-on package name godot_rust_scripting')
        policy = package.get('metadata', {}).get('rust-scripting', {}).get('sync', True)
        if not isinstance(policy, bool):
            raise ValueError(f'{parent}: package.metadata.rust-scripting.sync must be true or false')
        crates[name] = {'name': name, 'path': 'res://'+parent.relative_to(project).as_posix(),
                        'absolute': parent, 'included': policy}
    return crates


def block(source: str, begin: str, end: str) -> tuple[int, int] | None:
    a, b = source.count(begin), source.count(end)
    if not a and not b:
        return None
    if a != 1 or b != 1 or source.index(begin) >= source.index(end):
        raise ValueError('Cargo.toml has incomplete, duplicate or misplaced Rust library marker blocks')
    start, finish = source.index(begin), source.index(end)+len(end)
    # A marker must be a complete line, never a substring of a comment/string.
    if (start and source[start-1] != '\n') or (finish < len(source) and source[finish-1] != '\n'):
        raise ValueError('Rust library markers must occupy complete lines')
    return start, finish


def dependency_tables(doc: dict):
    for kind in ('dependencies', 'dev-dependencies', 'build-dependencies'):
        if kind in doc:
            yield kind, doc[kind]
    for target, cfg in doc.get('target', {}).items():
        for kind in ('dependencies', 'dev-dependencies', 'build-dependencies'):
            if kind in cfg:
                yield f'target.{target}.{kind}', cfg[kind]


def resolved_dependencies(path: Path, doc: dict):
    workspace = doc.get('workspace', {}).get('dependencies', {})
    workspace_root = path.parent
    if not workspace:
        for parent in path.parent.parents:
            candidate = parent/'Cargo.toml'
            if candidate.is_file() and 'workspace' in (ancestor := document(candidate)):
                workspace = ancestor['workspace'].get('dependencies', {})
                workspace_root = parent
                break
    for table, deps in dependency_tables(doc):
        for alias, value in deps.items():
            cfg = value if isinstance(value, dict) else {}
            base = path.parent
            if cfg.get('workspace'):
                inherited = workspace.get(alias)
                if inherited is None:
                    raise ValueError(f'Cannot resolve workspace dependency {alias}; keep Cargo workspace intact')
                cfg = inherited if isinstance(inherited, dict) else {}
                base = workspace_root
            yield table, alias, cfg.get('package', alias), (base/cfg['path']).resolve() if 'path' in cfg else None


def synchronize(project: Path) -> dict:
    manifest = project/'addons/rust_scripting/rust/Cargo.toml'
    raw = manifest.read_bytes()
    original = raw.decode('utf-8')
    # Preserve line endings throughout user text and normalize only for parsing markers.
    newline = '\r\n' if '\r\n' in original else '\n'
    source = original.replace('\r\n', '\n')
    project_block = block(source, PROJECT_BEGIN, PROJECT_END)
    auto = block(source, AUTO_BEGIN, AUTO_END)
    if auto and (not project_block or not (project_block[0] < auto[0] < auto[1] < project_block[1])):
        raise ValueError('Auto-discovered markers must be inside the project library block')
    without = source if not auto else source[:auto[0]]+source[auto[1]:]
    original_doc = tomllib.loads(source)
    doc = tomllib.loads(without)
    # Markers in multiline strings are data, not owned generation regions.
    # Removing an auto block may only remove complete normal dependency entries.
    for key in set(original_doc) | set(doc):
        if key != 'dependencies' and original_doc.get(key) != doc.get(key):
            raise ValueError('Auto-discovered markers alter user TOML data outside [dependencies]')
    before_deps=original_doc.get('dependencies',{})
    for key,value in doc.get('dependencies',{}).items():
        if key in before_deps and before_deps[key] != value:
            raise ValueError('Auto-discovered markers cannot rewrite user dependency settings')
    crates = discover(project)
    dependencies = list(resolved_dependencies(manifest, doc))
    names = {alias for _, alias, _, _ in dependencies} | {name for _, _, name, _ in dependencies}
    paths = {path for _, _, _, path in dependencies if path is not None}
    for table, alias, package, path in dependencies:
        if package in crates and path is not None and path != crates[package]['absolute'] and not path.is_dir():
            raise ValueError(f'{alias} in [{table}] points to a moved/missing manifest ({path}); update the user-owned path explicitly')
    additions = []
    for name, item in sorted(crates.items()):
        # An existing alias, feature policy, optional/target/dev dependency remains authoritative.
        if not item['included'] or name in names or item['absolute'] in paths:
            continue
        path = os.path.relpath(item['absolute'], manifest.parent).replace(os.sep, '/')
        additions.append(f'{json.dumps(name)} = {{ path = {json.dumps(path)} }}')
    generated = AUTO_BEGIN+''.join(line+'\n' for line in additions)+AUTO_END
    updated = source
    if auto:
        updated = source[:auto[0]]+generated+source[auto[1]:]
    elif additions and project_block:
        pos = project_block[1]-len(PROJECT_END)
        updated = source[:pos]+generated+source[pos:]
    elif additions:
        section = re.search(r'(?m)^\[dependencies\][ \t]*(?:#.*)?$', source)
        if not section:
            raise ValueError('Cargo.toml has no [dependencies] section')
        following = re.search(r'(?m)^\s*\[', source[section.end():])
        pos = section.end()+following.start() if following else len(source)
        updated = source[:pos]+('\n' if pos and source[pos-1]!='\n' else '')+PROJECT_BEGIN+generated+PROJECT_END+'\n'+source[pos:]
    # Isolate the bridge from an enclosing project workspace, while retaining
    # user-authored workspace inheritance when the bridge explicitly uses it.
    inherited = any(isinstance(value,dict) and value.get('workspace')
                    for _, table in dependency_tables(doc) for value in table.values())
    if 'workspace' not in doc and not inherited:
        for parent in manifest.parent.parents:
            if parent == project.parent:break
            candidate = parent/'Cargo.toml'
            if candidate.is_file() and 'workspace' in document(candidate):
                updated += '\n# Rust bridge has its own workspace; game crates retain theirs.\n[workspace]\n'
                break
    # Fail before any write if insertion would produce invalid or misplaced TOML.
    parsed = tomllib.loads(updated)
    for line in additions:
        key = json.loads(line.split(' = ', 1)[0])
        if key not in parsed.get('dependencies', {}):
            raise ValueError('Project library markers must be inside [dependencies]')
    encoded = updated.replace('\n', newline).encode()
    changed = encoded != raw
    if changed:
        if manifest.is_symlink():
            raise ValueError('Refusing to replace a symlinked Cargo.toml')
        atomic_bytes(manifest, encoded)
    return {'changed': changed, 'found': len(crates), 'added': len(additions) if changed else 0,
            'excluded': [name for name, item in crates.items() if not item['included']]}


def unlink_removed(project: Path, selected: str) -> dict:
    manifest=project/'addons/rust_scripting/rust/Cargo.toml'
    original=manifest.read_text(encoding='utf-8')
    auto=block(original,AUTO_BEGIN,AUTO_END)
    without=original if not auto else original[:auto[0]]+original[auto[1]:]
    absolute=(project/selected.removeprefix('res://')).resolve()
    for table,alias,package,path in resolved_dependencies(manifest,tomllib.loads(without)):
        if path==absolute:
            raise ValueError(f'{alias} in [{table}] is user-owned; remove it manually before deleting the crate')
    result=synchronize(project)
    return {'original':original,'changed':result['changed']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--unlink')
    args = parser.parse_args()
    try:
        project = args.project.resolve()
        if args.list:
            result = {'items': [{k: v for k, v in item.items() if k != 'absolute'} for _, item in sorted(discover(project).items())]}
        else:
            # Same lock as compilation/export: Cargo never reads a half-synchronized manifest.
            with file_lock(project/'.godot/rust_scripting/.build-editor.lock', wait=False):
                result = unlink_removed(project,args.unlink) if args.unlink else synchronize(project)
        print(json.dumps(result))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(json.dumps({'error': str(error)}))
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
