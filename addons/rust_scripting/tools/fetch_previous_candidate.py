#!/usr/bin/env python3
"""Fetch a hash-pinned upgrade baseline from a durable versioned release."""
from __future__ import annotations
import argparse
import configparser
import hashlib
import io
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

MANIFEST = Path(__file__).resolve().parents[1] / 'ci/baselines.json'


def api(path: str):
    return json.loads(subprocess.check_output(['gh', 'api', path], text=True))


def download(path: str) -> bytes:
    return subprocess.check_output(['gh', 'api', '-H', 'Accept: application/octet-stream', path])


def fetch(manifest: dict, version: str, output: Path, repo: str | None = None) -> dict:
    if output.exists():
        raise ValueError('output must not exist')
    if manifest.get('schema') != 1 or version not in manifest.get('versions', {}):
        raise ValueError('baseline version is not reviewed in ci/baselines.json')
    spec = manifest['versions'][version]
    repository = repo or manifest['repository']
    tag = spec.get('tag', manifest['tag'])
    release = api(f'repos/{repository}/releases/tags/{tag}')
    matches = [a for a in release['assets'] if a['name'] == spec['asset']]
    if len(matches) != 1:
        raise ValueError('reviewed baseline asset is missing or ambiguous')
    asset = matches[0]
    contents = download(f'repos/{repository}/releases/assets/{asset["id"]}')
    digest = hashlib.sha256(contents).hexdigest()
    if digest != spec['sha256']:
        raise ValueError('baseline SHA-256 differs from reviewed manifest')
    with ZipFile(io.BytesIO(contents)) as package:
        cfg = configparser.ConfigParser()
        cfg.read_string(package.read('addons/rust_scripting/plugin.cfg').decode())
    if cfg['plugin']['version'].strip('"') != version:
        raise ValueError('baseline package version differs from reviewed manifest')
    origin = {'repo': repository, 'release_url': release['html_url'], 'release_tag': tag,
              'asset_id': asset['id'], 'version': version, 'source_sha': spec['source_sha'],
              'sha256': digest, 'manifest_schema': 1}
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + '.download')
    try:
        with temp.open('xb') as file:
            file.write(contents)
        if output.exists():
            raise ValueError('output appeared during download')
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    output.with_suffix('.provenance.json').write_text(json.dumps(origin, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', help='Optional mirror repository; the reviewed hash is still mandatory')
    parser.add_argument('--manifest', type=Path, default=MANIFEST)
    parser.add_argument('--version', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        fetch(json.loads(args.manifest.read_text(encoding='utf-8')), args.version, args.output, args.repo)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'Baseline unavailable; qualification blocked: {error}') from error
    print(args.output)


if __name__ == '__main__':
    main()
