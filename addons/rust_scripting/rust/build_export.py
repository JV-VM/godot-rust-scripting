#!/usr/bin/env python3
"""Build and stage one explicit Godot export target; never use a host binary as fallback."""
from __future__ import annotations
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from build_editor import build_lock, godot_executable, cargo_with_network
from script_inputs import prepare
from library_transaction import copy_checked, probe, promote

TARGETS = {
    ('linux', 'x86_64'): 'x86_64-unknown-linux-gnu',
    ('linux', 'arm64'): 'aarch64-unknown-linux-gnu',
    ('windows', 'x86_64'): 'x86_64-pc-windows-msvc',
    ('windows', 'arm64'): 'aarch64-pc-windows-msvc',
    ('macos', 'x86_64'): 'x86_64-apple-darwin',
    ('macos', 'arm64'): 'aarch64-apple-darwin',
    ('android', 'arm64'): 'aarch64-linux-android',
    ('android', 'x86_64'): 'x86_64-linux-android',
    ('ios', 'arm64'): 'aarch64-apple-ios',
}


def validate_custom_export(root, editor, version, os_name, arch, debug):
    record_path = os.environ.get('RUST_CONTRACTS_ENGINE_RECORD')
    template_path = os.environ.get('RUST_CONTRACTS_EXPORT_TEMPLATE')
    if (os_name, arch) != ('linux', 'x86_64') or 'rust_contracts_v2' not in version or not record_path or not template_path:
        raise RuntimeError('The optional editor requires matching export templates and a guarded Linux x86_64 export.')

    def digest(path):
        with Path(path).open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()

    try:
        record = json.loads(Path(record_path).read_text(encoding='utf-8'))
        manifest = json.loads((root.parent/'engine/4.7.2-contracts-v2/manifest.json').read_text(encoding='utf-8'))
        mode = 'debug' if debug else 'release'
        template = record['templates'][mode]
        if not (
            record['profile'] == manifest['profile']
            and record['source_commit'] == manifest['upstream_commit']
            and record['source_sha256'] == manifest['source_sha256']
            and record['patch_sha256'] == manifest['patch_sha256']
            and record['version'] == template['version'] == version
            and digest(editor) == record['binary_sha256']
            and digest(template_path) == template['sha256']
            and subprocess.check_output([template_path, '--version'], text=True, timeout=15).strip() == version
        ):
            raise ValueError('editor/template record or executable mismatch')
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise RuntimeError(f'Could not verify matching export templates: {error}') from error


def stage_file(source: Path, destination: Path) -> None:
    copy_checked(source, destination)


def build(root: Path, os_name: str, arch: str, debug: bool, check: bool = False) -> Path:
    if os_name == 'ios' and sys.platform != 'darwin':
        raise RuntimeError('iOS builds require macOS and Xcode')
    editor = godot_executable()
    editor_version = subprocess.check_output([editor, '--version'], text=True, timeout=15).strip()
    if 'rust_contracts_' in editor_version:
        validate_custom_export(root, editor, editor_version, os_name, arch, debug)
    triple = TARGETS[(os_name, arch)]
    profile = 'debug' if debug else 'release'
    extension = 'dll' if os_name == 'windows' else 'dylib' if os_name in ('macos', 'ios') else 'so'
    library = ('godot_rust_scripting' if os_name == 'windows' else 'libgodot_rust_scripting') + '.' + extension
    destination = root / 'export' / os_name / arch / profile / library
    env = os.environ.copy()
    env["RUST_SCRIPT_PYTHON"] = sys.executable
    env["RUST_SCRIPT_INPUTS"] = str(prepare(root))
    if os_name == 'android':
        linker_key = 'CARGO_TARGET_' + triple.upper().replace('-', '_') + '_LINKER'
        if not env.get(linker_key):
            ndk = env.get('ANDROID_NDK_HOME') or env.get('ANDROID_NDK_ROOT')
            if not ndk:
                raise RuntimeError('Set ANDROID_NDK_HOME or ' + linker_key)
            compiler = 'aarch64-linux-android' if arch == 'arm64' else 'x86_64-linux-android'
            matches = list((Path(ndk) / 'toolchains/llvm/prebuilt').glob('*/bin/' + compiler + env.get('ANDROID_API_LEVEL', '24') + '-clang*'))
            matches = [p for p in matches if p.name.endswith(('-clang', '-clang.cmd'))]
            if len(matches) != 1:
                raise RuntimeError('Could not select one Android NDK linker: ' + str(matches))
            env[linker_key] = str(matches[0])
    installed = subprocess.check_output(['rustup', 'target', 'list', '--installed'], text=True)
    if triple not in installed.splitlines():
        raise RuntimeError('Missing Rust target; run: rustup target add ' + triple)
    if debug and os_name in ('linux', 'windows', 'macos'):
        host = subprocess.check_output(['rustc', '-vV'], text=True).split('host: ')[1].splitlines()[0]
        if triple != host:
            raise RuntimeError('Cross-desktop debug exports need architecture-specific descriptor paths; use release')
    if check:
        return destination
    args = ['cargo', 'build', '--manifest-path', str(root / 'Cargo.toml'), '--target', triple]
    if not debug:
        args.append('--release')
    status = cargo_with_network(args, env)
    if status: raise subprocess.CalledProcessError(status, args)
    invalid=root/'invalid_scripts.json'
    if invalid.exists() and json.loads(invalid.read_text(encoding='utf-8')):
        raise RuntimeError('Invalid Rust script syntax; previous export library preserved')
    metadata = json.loads(subprocess.check_output(['cargo', 'metadata', '--no-deps', '--format-version', '1', '--manifest-path', str(root / 'Cargo.toml')], env=env, cwd=root))
    source = Path(metadata['target_directory']) / triple / profile / library
    host = subprocess.check_output(['rustc', '-vV'], text=True).split('host: ')[1].splitlines()[0]
    if triple == host: probe(source, godot_executable())
    stage_file(source, destination)
    if debug and os_name in ('linux', 'windows', 'macos'):
        config=configparser.ConfigParser();config.read(root.parent/'plugin.cfg')
        promote(root, source, root/'staged/debug'/library, godot=godot_executable(),version=config['plugin']['version'].strip('"'))
    if os_name == 'ios':
        framework = destination.parent / 'godot_rust_scripting.framework'
        stage_file(source, framework / 'godot_rust_scripting')
        with (framework / 'Info.plist').open('wb') as stream:
            plistlib.dump({'CFBundleExecutable': 'godot_rust_scripting', 'CFBundleIdentifier': 'org.godot.rust-scripting', 'CFBundleName': 'godot_rust_scripting', 'CFBundlePackageType': 'FMWK', 'CFBundleVersion': '1', 'CFBundleShortVersionString': '1.0', 'CFBundleSupportedPlatforms': ['iPhoneOS'], 'MinimumOSVersion': '12.0'}, stream)
        return framework
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--os', required=True, choices=sorted({key[0] for key in TARGETS}))
    parser.add_argument('--arch', required=True, choices=['x86_64', 'arm64'])
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--check', action='store_true', help='Check toolchain availability without building')
    args = parser.parse_args()
    if (args.os, args.arch) not in TARGETS:
        parser.error('Unsupported OS/architecture combination')
    try:
        with build_lock():
            print(build(Path(__file__).resolve().parent, args.os, args.arch, args.debug, args.check))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, 'Rust export failed: ' + str(error) + '\n')

if __name__ == '__main__':
    main()
