#!/usr/bin/env python3
"""Retrieve a previous successful workflow's install ZIP, with explicit provenance."""
import argparse
import configparser
import io
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile


def api(path):
    return json.loads(subprocess.check_output(['gh','api',path],text=True))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',default=os.environ.get('GITHUB_REPOSITORY'),required=False)
    parser.add_argument('--version',required=True)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    if not args.repo:parser.error('set --repo or GITHUB_REPOSITORY')
    if args.output.exists():parser.error('output must not exist')
    runs=api(f'repos/{args.repo}/actions/runs?status=success&per_page=30')['workflow_runs']
    for run in runs:
        artifacts=api(f'repos/{args.repo}/actions/runs/{run["id"]}/artifacts')['artifacts']
        for artifact in artifacts:
            if artifact['name']!='linux-validation-evidence' or artifact['expired']:continue
            data=subprocess.check_output(['gh','api',f'repos/{args.repo}/actions/artifacts/{artifact["id"]}/zip'])
            with ZipFile(io.BytesIO(data)) as bundle:
                for name in bundle.namelist():
                    if not name.endswith('-install.zip'):continue
                    contents=bundle.read(name)
                    with ZipFile(io.BytesIO(contents)) as package:
                        cfg=configparser.ConfigParser();cfg.read_string(package.read('addons/rust_scripting/plugin.cfg').decode())
                    if cfg['plugin']['version'].strip('"')!=args.version:continue
                    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_bytes(contents)
                    args.output.with_suffix('.provenance.json').write_text(json.dumps({'repo':args.repo,'workflow_url':run['html_url'],'source_sha':run['head_sha'],'artifact_id':artifact['id'],'version':args.version},indent=2)+'\n')
                    print(str(args.output));return
    raise SystemExit('No matching successful baseline artifact. Supply an audited previous install ZIP explicitly; release qualification is blocked.')

if __name__=='__main__':main()
