#!/usr/bin/env python3
"""Fail export before Godot runs if the Rust target cannot be built."""
import argparse
import configparser
import json
from pathlib import Path
import subprocess
import sys

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--godot', required=True)
p.add_argument('--project', required=True, type=Path)
p.add_argument('--os', required=True)
p.add_argument('--arch', required=True)
p.add_argument('--preset', required=True)
p.add_argument('--output', required=True, type=Path)
p.add_argument('--debug', action='store_true')
a = p.parse_args()
helper = a.project.resolve() / 'addons/rust_scripting/rust/build_export.py'
presets = configparser.ConfigParser(interpolation=None)
presets.read(a.project / 'export_presets.cfg')
section = next((name for name in presets.sections() if name.startswith('preset.') and not name.endswith('.options') and presets[name].get('name') == json.dumps(a.preset)), None)
if section is None:
    p.error('Export preset not found: ' + a.preset)
platforms = {'Linux': 'linux', 'Windows Desktop': 'windows', 'macOS': 'macos', 'Android': 'android', 'iOS': 'ios'}
platform = json.loads(presets[section]['platform'])
if platforms.get(platform) != a.os:
    p.error('The preset platform does not match --os')
options = presets[section + '.options']
architectures = [a.arch]
if a.os == 'android':
    architectures = [arch for arch, option in [('arm64', 'arm64-v8a'), ('x86_64', 'x86_64')] if options.get('architectures/' + option, 'false') == 'true']
    unsupported = [name for name in ('armeabi-v7a', 'x86') if options.get('architectures/' + name, 'false') == 'true']
    if unsupported or not architectures:
        p.error('Select supported Android ABIs: arm64-v8a and/or x86_64')
else:
    configured = json.loads(options.get('binary_format/architecture', json.dumps(a.arch)))
    if configured == 'universal' and a.os == 'macos':
        architectures = ['x86_64', 'arm64']
    elif configured != a.arch:
        p.error('The preset architecture does not match --arch')
for arch in architectures:
    command = [sys.executable, str(helper), '--os', a.os, '--arch', arch]
    if a.debug:
        command.append('--debug')
    subprocess.run(command, check=True)
a.output.parent.mkdir(parents=True, exist_ok=True)
subprocess.run([a.godot, '--headless', '--path', str(a.project.resolve()),
                '--export-debug' if a.debug else '--export-release', a.preset,
                str(a.output.resolve())], check=True)
