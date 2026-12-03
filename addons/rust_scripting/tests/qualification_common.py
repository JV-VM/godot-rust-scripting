"""Disposable, source-only qualification fixtures and durable process evidence."""
from __future__ import annotations
import json
import hashlib
import os
import platform
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile

ADDON = Path(__file__).resolve().parents[1]


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")



# Rendered probes: X11 with desktop OpenGL on Linux; on Windows the session's
# own desktop, with Godot choosing its renderer (ANGLE where native GL is absent).
DISPLAY_NAME = 'native' if os.name == 'nt' else 'x11'


def display_args() -> list[str]:
    return [] if os.name == 'nt' else ['--display-driver', 'x11']


def driver_args() -> list[str]:
    return [] if os.name == 'nt' else ['--rendering-driver', 'opengl3']


# The host's desktop export target: (preset platform, export_game --os, binary, OS feature).
HOST_EXPORT = (('Windows Desktop', 'windows', 'game.exe', 'windows') if os.name == 'nt'
               else ('Linux', 'linux', 'game.x86_64', 'linux'))


def native_library(directory: Path) -> Path:
    """The staged native library, whatever the host's library suffix."""
    return next(path for pattern in ('*.so', '*.dll', '*.dylib') for path in sorted(directory.glob(pattern)))


def isolated_godot(source: str, folder: Path) -> str:
    """Copy the pinned editor into its own self-contained folder, keeping its name.

    Windows' *_console.exe launcher needs its own name and the sibling GUI executable.
    """
    folder.mkdir(parents=True)
    godot = Path(source)
    for item in [godot, godot.with_name(godot.name.replace('_console', ''))]:
        if item.is_file() and not (folder/item.name).exists():
            shutil.copy2(item, folder/item.name)
    (folder/'_sc_').touch()
    return str(folder/godot.name)


class Fixture:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=False)
        self.project = self.root / "unrelated project"
        self.addon = self.project / "addons/rust_scripting"
        self.env = {**os.environ, "GODOT_RUST_SCRIPTING_DIST_DIR": str(self.root / "dist")}
        self.godot = self.env["GODOT_BIN"]
        self.commands = []
        # Parallel qualification steps share one fixture's command record.
        self._commands_lock = threading.Lock()
        canonical=self.env.get("RUST_QUALIFICATION_ARCHIVE")
        if canonical:
            sys.path.insert(0,str(ADDON/'tools'))
            from release_evidence import audit_archive
            archive=Path(canonical).resolve();audit=audit_archive(archive)
            expected=self.env.get('RUST_QUALIFICATION_ARCHIVE_SHA256')
            if audit['status']!='pass' or not expected or audit['sha256']!=expected:raise RuntimeError('Canonical release ZIP audit/hash mismatch')
            source=self.root/'canonical-source'
            with zipfile.ZipFile(archive) as package:package.extractall(source)
            source=source/'addons/rust_scripting'
        else:
            self.run("package", [sys.executable, str(ADDON / "tools/package_rust_plugin.py")])
            archive = next((self.root / "dist").glob("*-godot.zip"))
            source=self.root/'canonical-source'
            with zipfile.ZipFile(archive) as package:package.extractall(source)
            source=source/'addons/rust_scripting'
        self.archive=archive.resolve()
        self.provenance = {"source_sha":os.environ.get("GITHUB_SHA","working-tree"),"host_os":sys.platform,"host_arch":platform.machine(),"archive_sha256":hashlib.sha256(archive.read_bytes()).hexdigest(),
                           "godot":subprocess.check_output([self.godot,"--version"],text=True).strip(),
                           "rust":subprocess.check_output(["rustc","--version"],text=True).strip()}
        write_json(self.root / "fixture.json", self.provenance)
        shutil.copytree(source, self.addon)
        shutil.copyfile(self.addon / "ci/validation.Cargo.lock", self.addon / "rust/Cargo.lock")
        self.config = 'config_version=5\n[application]\nconfig/name="Rust qualification fixture"\n'
        self.write("project.godot", self.config)

    def write(self, path: str, source: str) -> None:
        target = self.project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        # Godot reads project files as UTF-8; Windows' locale default (cp1252) cannot encode them.
        # LF on every host, so probes test the same fixture bytes everywhere.
        target.write_text(source, encoding='utf-8', newline='\n')

    def run(self, name: str, args: list[str], timeout: int = 240, env: dict | None = None) -> str:
        started = time.monotonic()
        log = self.root / (name + ".log")
        record = {"name": name, "command": args, "log": log.name}
        with log.open("w", encoding='utf-8') as output:
            process = subprocess.Popen(args, env=env or self.env, stdout=output,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            try:
                record["exit"] = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name=="nt":subprocess.run(["taskkill","/PID",str(process.pid),"/T","/F"],stdout=output,stderr=subprocess.STDOUT)
                else:os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                record.update(exit=process.returncode, timeout=True)
        record["seconds"] = round(time.monotonic() - started, 3)
        with self._commands_lock:
            self.commands.append(record)
            write_json(self.root / "commands.json", {"commands": self.commands})
        text = log.read_text(errors="replace", encoding='utf-8')
        if record["exit"]:
            raise RuntimeError(f"{name}: exit {record['exit']}\n{text[-5000:]}")
        return text

    def build(self) -> None:
        self.run("build", [sys.executable, str(self.addon / "rust/build_editor.py"),"--activate"])
        self.run("import", [self.godot, "--headless", "--editor", "--path", str(self.project), "--import"])

    def editor_probe(self, source: str) -> None:
        self.write("addons/qualification_probe/plugin.gd", source)
        self.write("addons/qualification_probe/plugin.cfg", '[plugin]\nname="Qualification Probe"\nscript="plugin.gd"\n')
        self.write("project.godot", self.config + '\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg", "res://addons/qualification_probe/plugin.cfg")\n')

    def export(self, runner: str, *, selected_resources: tuple[str, ...] = (), debug: bool = False) -> Path:
        self.write("runner.gd", runner)
        self.write("main.tscn", '[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://runner.gd" id="1"]\n[node name="Qualification" type="Node"]\nscript=ExtResource("1")\n')
        self.write("project.godot", self.config + 'run/main_scene="res://main.tscn"\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
        selection = 'export_filter="all_resources"'
        if selected_resources:
            paths = ("res://main.tscn", *selected_resources)
            selection = 'export_filter="resources"\nexport_files=PackedStringArray(' + ", ".join(json.dumps(path) for path in paths) + ')'
        mode = 'debug' if debug else 'release'
        template = self.env['GODOT_EXPORT_'+mode.upper()+'_TEMPLATE']
        platform_name, os_name, binary_name, _ = HOST_EXPORT
        self.write("export_presets.cfg", '[preset.0]\nname="Desktop"\nplatform='+json.dumps(platform_name)+'\nrunnable=true\n'+selection+'\ninclude_filter=""\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\ncustom_template/'+mode+'='+json.dumps(template)+'\n')
        binary = self.root / ("export-debug" if debug else "export") / binary_name
        output = self.run("export", [sys.executable, str(self.addon / "tools/export_game.py"), "--godot", self.godot,
                            "--project", str(self.project), "--os", os_name, "--arch", "x86_64",
                            "--preset", "Desktop", "--output", str(binary), *(["--debug"] if debug else [])], timeout=600)
        if "\nERROR:" in output or "SCRIPT ERROR:" in output:
            raise RuntimeError("Positive fixture export emitted engine errors: " + output[-5000:])
        return binary
