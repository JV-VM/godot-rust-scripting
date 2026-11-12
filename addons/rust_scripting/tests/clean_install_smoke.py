#!/usr/bin/env python3
"""Exercise a source-only install and first headless editor scans in a disposable project.

Set GODOT_BIN to the Godot 4.7.2 executable. CARGO_TARGET_DIR may point to a
shared cache; it must be outside the disposable project. No game files change.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import hashlib


ADDON = Path(os.environ.get("RUST_SCRIPTING_ADDON", str(Path(__file__).resolve().parents[1])))
GODOT_VERSION = "4.7.2.stable.official.ed1daf0bf"
RUST_VERSION = "rustc 1.99.1"
CARGO_VERSION = "cargo 1.99.1"
# The clean dependency graph is an input, even with a fresh crates.io cache.
VALIDATION_LOCK = ADDON / "ci" / "validation.Cargo.lock"


def command(args: list[str], *, env: dict[str, str], timeout: int = 180) -> str:
    result = subprocess.run(args, text=True, capture_output=True, env=env, timeout=timeout)
    output = result.stdout + result.stderr
    if result.returncode:
        raise RuntimeError(f"exit {result.returncode}: {' '.join(args)}\n{output[-5000:]}")
    return output


def main() -> None:
    godot = os.environ.get("GODOT_BIN")
    if not godot or not Path(godot).is_file():
        raise RuntimeError("Set GODOT_BIN to a Godot 4.7.2 editor executable")
    if not (ADDON / "install_rust_scripting.py").is_file():
        raise RuntimeError(f"Rust Scripting source is missing: {ADDON}")
    env = os.environ.copy()
    real_cargo = shutil.which("cargo")
    if real_cargo is None:
        raise RuntimeError("Cargo is missing")
    expected_lock = VALIDATION_LOCK.read_bytes()
    versions = {
        "Godot": (command([godot, "--version"], env=env).strip(), GODOT_VERSION),
        "Rust": (command(["rustc", "--version"], env=env).strip(), RUST_VERSION),
        "Cargo": (command(["cargo", "--version"], env=env).strip(), CARGO_VERSION),
    }
    for name, (actual, expected) in versions.items():
        if not actual.startswith(expected):
            raise RuntimeError(f"{name} version mismatch: expected {expected}, got {actual}")
        print(f"{name}: {actual}", flush=True)

    with tempfile.TemporaryDirectory(prefix="rust-scripting-smoke-") as temporary:
        project = Path(temporary)
        target = Path(env.get("CARGO_TARGET_DIR", str(project.parent / "rust-scripting-smoke-target")))
        if target.is_relative_to(project):
            raise RuntimeError("CARGO_TARGET_DIR must be outside the disposable Godot project")
        env["CARGO_TARGET_DIR"] = str(target)
        (project / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="Rust installation smoke"\n',
            encoding="utf-8",
        )
        # Use the real installer and real Cargo. Seed its fresh staging crate
        # immediately before Cargo runs; published installs keep their normal
        # dependency resolution and existing projects keep their own locks.
        locked_cargo = project / "locked_cargo.py"
        locked_cargo.write_text(
            "#!/usr/bin/env python3\nimport os, shutil, sys\nfrom pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "if args[:1] == ['build']:\n"
            "    manifest = Path(args[args.index('--manifest-path') + 1])\n"
            "    lock = manifest.with_name('Cargo.lock')\n"
            "    if not lock.exists():\n"
            f"        shutil.copyfile({str(VALIDATION_LOCK.resolve())!r}, lock)\n"
            "    args.append('--locked')\n"
            f"os.execv({real_cargo!r}, [{real_cargo!r}, *args])\n",
            encoding="utf-8",
        )
        locked_cargo.chmod(0o755)
        print("Installing source and building editor library with the pinned dependency graph...", flush=True)
        command([sys.executable, str(ADDON / "install_rust_scripting.py"), str(project)],
                env={**env, "CARGO": str(locked_cargo)})
        installed = project / "addons" / "rust_scripting"
        descriptor = installed / "rust_scripting.gdextension"
        native = installed / "rust" / "staged" / "debug" / "libgodot_rust_scripting.so"
        if descriptor.exists() or not native.is_file():
            raise RuntimeError("Fresh install must stage the library without activating the descriptor")
        lockfile = installed / "rust" / "Cargo.lock"
        if lockfile.read_bytes() != expected_lock:
            raise RuntimeError("Clean installer did not retain the pinned Cargo dependency graph")
        print(f"Cargo dependency lock: {hashlib.sha256(expected_lock).hexdigest()}", flush=True)

        # Exercise two independent build requests against the same install.
        # A slow Cargo wrapper makes lock contention deterministic even when
        # the underlying build has no changed inputs.
        slow_cargo = project / "slow_cargo.py"
        slow_cargo.write_text(
            "#!/usr/bin/env python3\nimport subprocess, sys, time\n"
            f"time.sleep(1)\nraise SystemExit(subprocess.run([{real_cargo!r}, *sys.argv[1:]]).returncode)\n",
            encoding="utf-8",
        )
        slow_cargo.chmod(0o755)
        build_env = {**env, "CARGO": str(slow_cargo)}
        helper = [sys.executable, str(installed / "rust" / "build_editor.py")]
        first = subprocess.Popen(helper, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=build_env)
        second = subprocess.Popen(helper, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=build_env)
        first_output = first.communicate(timeout=90)[0]
        second_output = second.communicate(timeout=90)[0]
        if first.returncode or second.returncode or "Another Rust editor build is running" not in first_output + second_output:
            raise RuntimeError(
                "Concurrent builds were not serialized successfully:\n"
                + first_output[-3000:] + second_output[-3000:]
            )
        if descriptor.exists() or not native.is_file():
            raise RuntimeError("Concurrent builds changed installation activation state")
        print("Concurrent editor builds serialized: OK", flush=True)

        # A failed dependency resolution must preserve the last staged binary.
        manifest = installed / "rust" / "Cargo.toml"
        original_manifest = manifest.read_text(encoding="utf-8")
        original_hash = hashlib.sha256(native.read_bytes()).digest()
        if "[build-dependencies]" not in original_manifest:
            raise RuntimeError("Cannot inject a missing Cargo dependency")
        manifest.write_text(
            original_manifest.replace(
                "[build-dependencies]",
                'p0_missing_crate = { path = "../../../missing-p0-crate" }\n\n[build-dependencies]',
                1,
            ),
            encoding="utf-8",
        )
        try:
            failed = subprocess.run(helper, capture_output=True, text=True, env=env, timeout=90)
            if failed.returncode == 0 or "missing-p0-crate" not in failed.stdout + failed.stderr:
                raise RuntimeError("Injected Cargo failure did not produce a clear diagnostic")
            if hashlib.sha256(native.read_bytes()).digest() != original_hash or descriptor.exists():
                raise RuntimeError("Failed build changed the staged library or activated the extension")
        finally:
            manifest.write_text(original_manifest, encoding="utf-8")
        command(helper, env=env)
        print("Failed build preserved staged library; recovery build: OK", flush=True)

        editor = [godot, "--headless", "--editor", "--path", str(project)]
        for run in range(2):
            command([*editor, "--quit"], env=env)
            print(f"Inactive extension scan {run + 1}: OK", flush=True)

        with (project / "project.godot").open("a", encoding="utf-8") as settings:
            settings.write(
                '\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n'
            )
        # The plugin builds asynchronously. A fixed headless frame count is
        # machine-dependent, so wait for its completed status and then stop
        # this disposable editor process ourselves.
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as log:
            process = subprocess.Popen(
                [*editor, "--quit-after", "1000000"],
                stdout=log, stderr=subprocess.STDOUT, text=True, env=env,
            )
            try:
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    log.seek(0)
                    output = log.read()
                    if descriptor.is_file() and "Restart the editor to load the language." in output:
                        break
                    if process.poll() is not None:
                        raise RuntimeError(f"Editor exited before activation:\n{output[-5000:]}")
                    time.sleep(0.2)
                else:
                    raise RuntimeError(f"Plugin activation timed out:\n{output[-5000:]}")
            finally:
                process.terminate()
                process.wait(timeout=15)
        print("Plugin activation and first build: OK", flush=True)
        command([*editor, "--quit-after", "100"], env=env)
        print("Active extension restart: OK", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Smoke test failed: {error}", file=sys.stderr)
        raise SystemExit(1)
