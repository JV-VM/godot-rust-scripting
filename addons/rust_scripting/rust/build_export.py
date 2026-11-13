#!/usr/bin/env python3
"""Build and stage one explicit Godot export target; never use a host binary as fallback."""
from __future__ import annotations
import argparse
import configparser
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


def stage_file(source: Path, destination: Path) -> None:
    copy_checked(source, destination)


def build(root: Path, os_name: str, arch: str, debug: bool, check: bool = False) -> Path:
    if os_name == 'ios' and sys.platform != 'darwin':
        raise RuntimeError('iOS builds require macOS and Xcode')
    # This optional editor ABI has no qualified matching export templates yet.
    # Refuse before discovery/Cargo/staging, preserving the last good payload.
    editor_version = subprocess.check_output([godot_executable(), '--version'], text=True, timeout=15).strip()
    if 'rust_contracts_v1' in editor_version:
        raise RuntimeError('The optional contracts-v1 editor has no qualified matching export templates. Use the official Godot profile for exports; custom static/default contracts are not portable to stock templates.')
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
    if invalid.exists() and json.loads(invalid.read_text()):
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
