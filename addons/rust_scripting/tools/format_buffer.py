#!/usr/bin/env python3
"""Format one unsaved Rust buffer through stdin, with a bounded child lifetime."""
import argparse
import json
from pathlib import Path
import subprocess
import tomllib


def edition_for(source: Path, root: Path) -> str:
    root=root.resolve();current=source.resolve().parent
    while current.is_relative_to(root):
        manifest=current/'Cargo.toml'
        if manifest.is_file():
            data=tomllib.loads(manifest.read_text(encoding='utf-8'))
            edition=data.get('package',{}).get('edition')
            if isinstance(edition,str):return edition
            if isinstance(edition,dict) and edition.get('workspace'):
                for parent in [current,*current.parents]:
                    if not parent.is_relative_to(root):break
                    workspace=parent/'Cargo.toml'
                    if workspace.is_file():
                        value=tomllib.loads(workspace.read_text(encoding='utf-8')).get('workspace',{}).get('package',{}).get('edition')
                        if isinstance(value,str):return value
            if 'package' in data:return '2015'
        if current==root:break
        current=current.parent
    return '2024'


def format_text(text:str, executable:str, edition:str, timeout:float=15)->dict:
    try:
        # Rust source is UTF-8 on every host; the locale default (cp1252 on
        # Windows) could not encode non-ASCII input and would garble the output.
        result=subprocess.run([executable,'--edition',edition,'--emit','stdout'],input=text,
                              encoding='utf-8',capture_output=True,timeout=timeout)
    except subprocess.TimeoutExpired:return {'error':'rustfmt timed out; no editor source was changed.'}
    except OSError as error:return {'error':f'rustfmt unavailable: {error}'}
    if result.returncode:return {'error':'rustfmt failed: '+result.stderr.strip()[:500]}
    return {'text':result.stdout}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--source-path',required=True,type=Path)
    parser.add_argument('--project-root',required=True,type=Path)
    parser.add_argument('--rustfmt',default='rustfmt')
    args=parser.parse_args()
    try:
        text=args.input.read_text(encoding='utf-8')
        if len(text.encode())>4*1024*1024:raise ValueError('Format input exceeds 4 MiB budget')
        result=format_text(text,args.rustfmt,edition_for(args.source_path,args.project_root))
    except (OSError,ValueError) as error:result={'error':str(error)}
    print(json.dumps(result))
    return 1 if 'error' in result else 0


if __name__=='__main__':raise SystemExit(main())
