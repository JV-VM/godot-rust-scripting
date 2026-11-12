#!/usr/bin/env python3
"""Build attached Rust scripts in a disposable project and test batch semantics."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ADDON = Path(__file__).resolve().parents[1]

COUNTER = '''// godot-rust-script
use godot::classes::Object;
use godot::prelude::*;
use crate::bridge::RustNodeScript;

#[derive(Default)]
pub struct Script { calls: i64, physics_ticks: i64, restored: i64 }

impl RustNodeScript for Script {
    crate::rust_script_properties!(calls: i64, physics_ticks: i64, restored: i64);
    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) { self.calls += 1; }
    fn physics_process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {
        self.physics_ticks += 1;
    }
    fn save_state(&self) -> Vec<(String, Variant)> {
        vec![("calls".into(), self.calls.to_variant()),
             ("physics_ticks".into(), self.physics_ticks.to_variant())]
    }
    fn restore_state(&mut self, state: &[(String, Variant)]) -> bool {
        for (name, value) in state {
            match name.as_str() {
                "calls" => self.calls = value.to::<i64>(),
                "physics_ticks" => self.physics_ticks = value.to::<i64>(),
                _ => return false,
            }
        }
        self.restored = 1;
        true
    }
}
'''

PANIC = '''// godot-rust-script
use godot::classes::Object;
use godot::prelude::*;
use crate::bridge::RustNodeScript;

#[derive(Default)]
pub struct Script { calls: i64 }

impl RustNodeScript for Script {
    crate::rust_script_properties!(calls: i64);
    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {
        self.calls += 1;
        if self.calls == 1 { panic!("intentional callback panic"); }
    }
}
'''


def run(args: list[str], env: dict[str, str], timeout: int = 180) -> str:
    result = subprocess.run(args, text=True, capture_output=True, env=env, timeout=timeout)
    output = result.stdout + result.stderr
    if result.returncode:
        raise RuntimeError(f"Exit {result.returncode}: {' '.join(args)}\n{output[-6000:]}")
    return output


def main() -> None:
    godot = os.environ.get("GODOT_BIN")
    if not godot or not Path(godot).is_file():
        raise RuntimeError("Set GODOT_BIN to a Godot 4.7 editor executable")
    with tempfile.TemporaryDirectory(prefix="rust-batch-semantics-") as temporary:
        root = Path(temporary)
        release = root / "release"
        project = root / "project"
        target = Path(os.environ.get("CARGO_TARGET_DIR", str(root / "target"))).resolve()
        env = {**os.environ, "GODOT_RUST_SCRIPTING_DIST_DIR": str(release),
               "CARGO_TARGET_DIR": str(target)}
        run([sys.executable, str(ADDON / "tools" / "package_rust_plugin.py")], env)
        trees = list(release.glob("godot-rust-scripting-v*/addons/rust_scripting"))
        if len(trees) != 1:
            raise RuntimeError("Packager did not produce exactly one add-on tree")
        shutil.copytree(trees[0], project / "addons" / "rust_scripting")
        (project / "project.godot").write_text(
            'config_version=5\n[application]\nconfig/name="Rust Batch Semantics"\n',
            encoding="utf-8",
        )
        (project / "batch_counter.rs").write_text(COUNTER, encoding="utf-8")
        (project / "batch_panic.rs").write_text(PANIC, encoding="utf-8")
        addon = project / "addons" / "rust_scripting"
        print("Building disposable Rust script fixture...", flush=True)
        run([sys.executable, str(addon / "rust" / "build_editor.py")], env)
        shutil.copy2(addon / "rust_scripting.gdextension.template",
                     addon / "rust_scripting.gdextension")
        run([godot, "--headless", "--editor", "--path", str(project),
             "--quit-after", "100"], env)
        probe = root / "batch_semantics_probe.gd"
        shutil.copy2(ADDON / "tests" / "batch_semantics_probe.gd", probe)
        output = run([godot, "--headless", "--path", str(project), "--script", str(probe)], env)
        if "RUST_BATCH_SEMANTICS_PASS" not in output:
            raise RuntimeError(f"Regression probe did not finish:\n{output[-6000:]}")
        if "Rust batch callback _process" not in output or "Rust script callback _process" not in output:
            raise RuntimeError(f"Expected panic recovery diagnostics were missing:\n{output[-6000:]}")
        print("Batch flags, panic recovery and revision refresh: OK", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Batch semantics smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1)
