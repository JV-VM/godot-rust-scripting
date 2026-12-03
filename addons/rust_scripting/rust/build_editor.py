#!/usr/bin/env python3
"""Build the Rust GDExtension and stage it for Godot without rewriting its loaded file."""

from __future__ import annotations

import hashlib
import argparse
import sys
if sys.version_info < (3,11):raise SystemExit('Rust Scripting native builder requires Python 3.11 or newer')
from library_transaction import promote, recover, atomic_bytes
from script_inputs import prepare
import configparser
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


RUST_DIR = Path(__file__).resolve().parent


@contextmanager
def file_lock(path: Path, wait: bool = True):
    """OS-released lock: process death cannot leave a stale ownership marker."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            if not lock.read(1):
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not wait: raise RuntimeError("A Rust build/export owns Cargo.toml; retry synchronization when it finishes")
                print("Another Rust editor build is running; waiting for it.", flush=True)
                deadline = time.monotonic() + 600
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Timed out waiting for the Rust editor build lock")
                    time.sleep(0.2)
                    lock.seek(0)
                    try:
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        continue
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if not wait: raise RuntimeError("A Rust build/export owns Cargo.toml; retry synchronization when it finishes")
                print("Another Rust editor build is running; waiting for it.", flush=True)
                deadline = time.monotonic() + 600
                while True:
                    try:
                        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline: raise TimeoutError("Timed out waiting for Rust build ownership")
                        time.sleep(0.2)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


@contextmanager
def build_lock():
    """Serialize compile/validate/promotion, including an explicitly shared Cargo cache."""
    path=RUST_DIR.parents[2]/'.godot/rust_scripting/.build-editor.lock'
    with file_lock(path):
        shared=os.environ.get('CARGO_TARGET_DIR')
        if shared:
            with file_lock(Path(shared).expanduser().resolve()/'.rust-scripting-artifact.lock'):yield
        else:yield


def offline_cache_missing(output: str) -> bool:
    message = output.lower()
    return (
        "no matching package named" in message
        or "attempting to make an http request, but --offline was specified" in message
        or ("failed to download" in message and "offline" in message)
    )


def run_cargo_build(cargo: str, json_messages: bool = False) -> int:
    os.environ["RUST_SCRIPT_PYTHON"] = sys.executable
    os.environ["RUST_SCRIPT_INPUTS"] = str(prepare(RUST_DIR))
    command = [cargo, "build", "--manifest-path", str(RUST_DIR / "Cargo.toml")]
    if json_messages: command.append("--message-format=json")
    return cargo_with_network(command)


def cargo_with_network(command: list[str], environment: dict | None = None) -> int:
    policy = (environment or os.environ).get("RUST_SCRIPTING_NETWORK", "auto")
    if policy not in ("auto", "offline", "online"):
        raise ValueError("RUST_SCRIPTING_NETWORK must be auto, offline or online")
    if policy == "online":
        return subprocess.run(command, env=environment, check=False).returncode
    with subprocess.Popen(
        [*command, "--offline"], stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, bufsize=1, env=environment,
    ) as offline:
        output = []
        assert offline.stdout is not None
        for line in offline.stdout:
            output.append(line)
            print(line, end="", flush=True)
        status = offline.wait()
    if policy == "offline" or status == 0 or not offline_cache_missing("".join(output)):
        return status
    print("Cargo cache is incomplete; retrying with network access.", flush=True)
    return subprocess.run(command, env=environment, check=False).returncode


def library_name() -> str:
    if sys.platform == "win32":
        return "godot_rust_scripting.dll"
    if sys.platform == "darwin":
        return "libgodot_rust_scripting.dylib"
    if sys.platform.startswith("linux"):
        return "libgodot_rust_scripting.so"
    raise RuntimeError(f"Unsupported editor platform: {sys.platform}")


def file_hash(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def stage(source: Path, destination: Path) -> None:
    promote(RUST_DIR, source, destination)


def report_toolchain(cargo: str) -> None:
    """Print executable selection into the Rust dock before Cargo diagnostics."""
    for label, executable in (("Cargo", cargo), ("Rustc", os.environ.get("RUSTC", "rustc"))):
        path = shutil.which(executable) or executable
        version = subprocess.check_output([executable, "--version"], text=True).strip()
        print(f"Rust toolchain {label}: {path} ({version})", flush=True)


def build_and_stage(activate: bool = False, json_messages: bool = False) -> int:
    cargo = os.environ.get("CARGO", "cargo")
    report_toolchain(cargo)
    configured_target = os.environ.get("CARGO_TARGET_DIR")
    target_dir = Path(configured_target).expanduser().resolve() if configured_target else RUST_DIR / "target"
    # A shared CARGO_TARGET_DIR can reuse this crate's build-script fingerprint
    # from another Godot project. The generated bridge lives in this project's
    # source tree, so require Cargo to run build.rs for a new installation.
    if not (RUST_DIR / "src" / "bridge" / "generated.rs").is_file():
        os.utime(RUST_DIR / "build.rs", None)
    recover(RUST_DIR, RUST_DIR / "staged" / "debug" / library_name())
    build_status = run_cargo_build(cargo, json_messages)
    if build_status:
        return build_status
    invalid = RUST_DIR/'invalid_scripts.json'
    if invalid.exists() and json.loads(invalid.read_text(encoding='utf-8')):
        raise RuntimeError('Invalid Rust script syntax; previous library preserved')
    name = library_name()
    try:
        config = configparser.ConfigParser(); config.read(RUST_DIR.parent / "plugin.cfg")
        promote(RUST_DIR, target_dir / "debug" / name, RUST_DIR / "staged" / "debug" / name,
                godot=godot_executable(), activate=activate, version=config["plugin"]["version"].strip('"'))
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not stage Rust library: {error}", file=sys.stderr)
        print("If Godot is holding the staged library open, close the editor and run this again.", file=sys.stderr)
        return 1
    return 0


def godot_executable() -> str:
    executable = os.environ.get('GODOT_BIN') or shutil.which('godot') or shutil.which('godot4')
    if not executable: raise RuntimeError('Set GODOT_BIN or pass --godot to validate the native candidate before staging')
    return executable


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--network', choices=['auto','offline','online'], default=os.environ.get('RUST_SCRIPTING_NETWORK','auto'))
    parser.add_argument('--retain-builds', type=int, default=int(os.environ.get('RUST_SCRIPTING_RETAIN_BUILDS','3')))
    parser.add_argument('--json', action='store_true', help='Emit Cargo JSON diagnostics for the editor')
    parser.add_argument('--cargo', help='Explicit Cargo executable')
    parser.add_argument('--godot')
    parser.add_argument('--activate', action='store_true')
    parser.add_argument('--recover', action='store_true')
    parser.add_argument('--rollback', action='store_true')
    options = parser.parse_args()
    if not 2 <= options.retain_builds <= 32: parser.error("--retain-builds must be between 2 and 32 (current and rollback are protected)")
    os.environ["RUST_SCRIPTING_RETAIN_BUILDS"] = str(options.retain_builds)
    os.environ["RUST_SCRIPTING_NETWORK"] = options.network
    if options.godot: os.environ['GODOT_BIN'] = options.godot
    if options.cargo: os.environ['CARGO'] = options.cargo
    with build_lock():
        from workspace_transaction import recover as recover_workspace
        recover_workspace(RUST_DIR.parents[2])
        destination = RUST_DIR/'staged/debug'/library_name()
        recover(RUST_DIR, destination)
        if options.recover: return 0
        source = options.stage
        if options.rollback:
            history = json.loads((destination.parent/'.versions/history.json').read_text(encoding='utf-8'))
            if len(history) < 2: raise RuntimeError('No earlier Rust library is archived')
            key=history[-2]
            if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):raise RuntimeError('Invalid rollback digest')
            info=destination.parent/'.versions'/(key+'.json')
            config=configparser.ConfigParser();config.read(RUST_DIR.parent/'plugin.cfg')
            if not info.exists() or json.loads(info.read_text(encoding='utf-8')).get('plugin_version') != config['plugin']['version'].strip('"'):
                raise RuntimeError('Rollback belongs to another/unknown plugin version. Restore the full previous installation instead of mixing native/editor APIs.')
            source = destination.parent/'.versions'/(key+destination.suffix)
            if not source.is_file() or file_hash(source).hex() != history[-2]: raise RuntimeError('Rollback library missing/damaged')
        if source:
            config = configparser.ConfigParser(); config.read(RUST_DIR.parent/'plugin.cfg')
            promote(RUST_DIR, source, destination, godot=godot_executable(),
                    activate=options.activate, version=config['plugin']['version'].strip('"'))
            return 0
        return build_and_stage(options.activate, options.json)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, TimeoutError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        print(f"Rust editor build failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
