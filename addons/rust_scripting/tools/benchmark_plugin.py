#!/usr/bin/env python3
"""Benchmark the packaged Rust editor plugin in disposable Godot projects."""

from __future__ import annotations

import argparse
import configparser
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from time import perf_counter, sleep
from zipfile import ZipFile


PREFIX = "RUST_PLUGIN_BENCH_JSON:"
RUNTIME_PREFIX = "RUST_RUNTIME_BENCH_JSON:"
FRAME_PREFIX = "RUST_FRAME_BENCH_JSON:"
DEBUG_PREFIX = "RUST_DEBUG_CALLBACK_JSON:"
BATCH_PREFIX = "RUST_BATCH_FRAME_JSON:"
BATCH_DEBUG_PREFIX = "RUST_BATCH_DEBUG_JSON:"
PROJECT = '''config_version=5
[application]
config/name="Rust Plugin Benchmark"
[editor_plugins]
enabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")
'''


def fixture(archive: ZipFile, root: Path, native_library: Path, samples: int) -> Path:
    archive.extractall(root)
    (root / "project.godot").write_text(PROJECT, encoding="utf-8")
    addon = root / "addons/rust_scripting"
    template = addon / "rust_scripting.gdextension.template"
    descriptor = addon / "rust_scripting.gdextension"
    if template.is_file():
        shutil.copy2(template, descriptor)
    if not descriptor.is_file():
        raise FileNotFoundError("Rust GDExtension descriptor missing from benchmark fixture")
    config = configparser.ConfigParser()
    config.read(addon / "plugin.cfg")
    version = config["plugin"]["version"].strip('"')
    staged = addon / "rust/staged/debug" / native_library.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.symlink_to(native_library)
    (staged.parent / ".plugin-version").write_text(version + "\n", encoding="utf-8")
    (root / "bench.rs").write_text("pub fn benchmark() -> usize { 1 }\n", encoding="utf-8")
    sources = root / "bench_sources"
    sources.mkdir()
    for index in range(samples):
        (sources / f"module_{index:04d}.rs").write_text(
            f"pub const VALUE: usize = {index};\n", encoding="utf-8"
        )
    # Keep the executing SceneTree script outside Godot's import scan. A first
    # scan can reload project scripts and cancel a suspended benchmark coroutine.
    probe = root.parent / f"performance_probe_{samples}.gd"
    shutil.copy2(root / "addons/rust_scripting/tests/performance_probe.gd", probe)
    return probe


def editor_measurement(godot: Path, root: Path, probe: Path, samples: int, lsp: bool) -> dict:
    env = dict(os.environ)
    env["RUST_BENCH_COUNT"] = str(samples)
    env["RUST_BENCH_LSP"] = "1" if lsp else "0"
    started = perf_counter()
    process = subprocess.run(
        [str(godot), "--headless", "--editor", "--path", str(root), "--script", str(probe)],
        env=env, text=True, capture_output=True, timeout=120,
    )
    elapsed_ms = round((perf_counter() - started) * 1000)
    records = [line[len(PREFIX):] for line in process.stdout.splitlines() if line.startswith(PREFIX)]
    if process.returncode or len(records) != 1:
        raise RuntimeError(
            f"Godot benchmark failed (exit {process.returncode}):\n"
            + (process.stdout + process.stderr)[-6000:]
        )
    result = json.loads(records[0])
    result["editor_process_ms"] = elapsed_ms
    return result


def runtime_measurement(
    godot: Path, project: Path, probe: Path, prefix: str = RUNTIME_PREFIX,
    debugger: bool = False, extra_env: dict[str, str] | None = None,
) -> dict:
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    process = subprocess.run(
        [str(godot), "--headless", *(["--debug"] if debugger else []),
         "--path", str(project), "--script", str(probe)],
        env=env, text=True, capture_output=True, timeout=120,
    )
    records = [
        line[len(prefix):]
        for line in process.stdout.splitlines()
        if line.startswith(prefix)
    ]
    errors = [line for line in (process.stdout + process.stderr).splitlines()
              if line.startswith(("ERROR:", "SCRIPT ERROR:"))]
    if process.returncode or len(records) != 1 or errors:
        raise RuntimeError(
            f"Runtime benchmark failed (exit {process.returncode}, errors {errors[-5:]}):\n"
            + (process.stdout + process.stderr)[-6000:]
        )
    return json.loads(records[0])


def build_measurement(
    archive: ZipFile, root: Path, target: Path, godot: Path | None = None,
    release_runtime: bool = False, batch_only: bool = False,
) -> dict:
    # This build fixture contains one attachable Rust script. It never loads the
    # project's game code and is outside both the game and the release tree.
    build_root = root / "build_fixture"
    archive.extractall(build_root)
    (build_root / "project.godot").write_text(PROJECT, encoding="utf-8")
    script = build_root / "attached.rs"
    script.write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script { value: i64, restored: i64 }\n"
        "impl RustNodeScript for Script {\n"
        "    crate::rust_script_properties!(value: i64, restored: i64);\n"
        "    fn ready(&mut self, _owner: &mut Gd<Object>) {}\n"
        "    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {}\n"
        "    fn save_state(&self) -> Vec<(String, Variant)> {\n"
        "        vec![(\"value\".to_owned(), self.value.to_variant())]\n"
        "    }\n"
        "    fn restore_state(&mut self, state: &[(String, Variant)]) -> bool {\n"
        "        let Some((_, value)) = state.iter().find(|(name, _)| name == \"value\") else { return false };\n"
        "        let Ok(value) = value.try_to::<i64>() else { return false };\n"
        "        self.value = value;\n"
        "        self.restored = 1;\n"
        "        true\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (build_root / "ready_only.rs").write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script;\n"
        "impl RustNodeScript for Script { fn ready(&mut self, _owner: &mut Gd<Object>) {} }\n",
        encoding="utf-8",
    )
    (build_root / "base.rs").write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script;\n"
        "impl RustNodeScript for Script { fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {} }\n",
        encoding="utf-8",
    )
    (build_root / "child.rs").write_text(
        "// godot-rust-script\n"
        "// godot-rust-extends: res://base.rs\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script;\n"
        "impl RustNodeScript for Script { fn ready(&mut self, _owner: &mut Gd<Object>) {} }\n",
        encoding="utf-8",
    )
    (build_root / "debug_probe.rs").write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script { depth: i64 }\n"
        "impl RustNodeScript for Script {\n"
        "    crate::rust_script_properties!(depth: i64);\n"
        "    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {\n"
        "        self.depth = crate::debug::level_count() as i64;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (build_root / "gd_process.gd").write_text(
        "extends Node\nfunc _process(_delta: float) -> void:\n\tpass\n",
        encoding="utf-8",
    )
    (build_root / "batch_counter.rs").write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script { frames: i64, physics_ticks: i64 }\n"
        "impl RustNodeScript for Script {\n"
        "    crate::rust_script_properties!(frames: i64, physics_ticks: i64);\n"
        "    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) { self.frames += 1; }\n"
        "    fn physics_process(&mut self, _owner: &mut Gd<Object>, _delta: f64) { self.physics_ticks += 1; }\n"
        "}\n",
        encoding="utf-8",
    )
    (build_root / "batch_attached.rs").write_text(
        "// godot-rust-script\n"
        "use godot::classes::Object;\n"
        "use godot::prelude::*;\n"
        "use crate::bridge::RustNodeScript;\n"
        "#[derive(Default)] pub struct Script { calls: i64 }\n"
        "impl RustNodeScript for Script {\n"
        "    crate::rust_script_properties!(calls: i64);\n"
        "    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) { self.calls += 1; }\n"
        "}\n",
        encoding="utf-8",
    )
    rust_dir = build_root / "addons/rust_scripting/rust"
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(target)

    def cargo_build() -> tuple[int, bool]:
        started = perf_counter()
        process = subprocess.run(
            ["cargo", "build", "--offline", "--manifest-path", str(rust_dir / "Cargo.toml")],
            env=env, text=True, capture_output=True, timeout=600,
        )
        if process.returncode:
            raise RuntimeError(f"Benchmark Cargo build failed:\n{process.stderr[-6000:]}")
        rebuilt = "Compiling godot_rust_scripting v" in process.stderr
        return round((perf_counter() - started) * 1000), rebuilt

    helper_path = rust_dir / "build_editor.py"
    spec = importlib.util.spec_from_file_location("benchmark_build_editor", helper_path)
    assert spec is not None and spec.loader is not None
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    built = target / "debug" / helper.library_name()
    staged = rust_dir / "staged/debug" / helper.library_name()

    def stage() -> int:
        started = perf_counter()
        helper.stage(built, staged)
        return round((perf_counter() - started) * 1000)

    first_ms, first_rebuilt = cargo_build()
    result = {"first_build_ms": first_ms, "first_build_recompiled": first_rebuilt, "first_stage_ms": stage()}
    history = staged.parent / ".versions/history.json"
    history_mtime = history.stat().st_mtime_ns
    unchanged_ms, unchanged_rebuilt = cargo_build()
    result["unchanged_build_ms"] = unchanged_ms
    result["unchanged_build_recompiled"] = unchanged_rebuilt
    result["unchanged_stage_ms"] = stage()
    result["unchanged_stage_preserved_history"] = history.stat().st_mtime_ns == history_mtime
    settled_ms, settled_rebuilt = cargo_build()
    result["second_unchanged_build_ms"] = settled_ms
    result["second_unchanged_build_recompiled"] = settled_rebuilt
    sleep(1.2)  # Allow filesystems with coarse timestamps to notice the edit.
    script.write_text(
        script.read_text(encoding="utf-8").replace(
            "fn ready(&mut self, _owner: &mut Gd<Object>) {}",
            'fn ready(&mut self, _owner: &mut Gd<Object>) { godot_print!("benchmark changed"); }',
        ),
        encoding="utf-8",
    )
    edited_ms, edited_rebuilt = cargo_build()
    result["edited_script_build_ms"] = edited_ms
    result["edited_script_build_recompiled"] = edited_rebuilt
    result["edited_script_stage_ms"] = stage()
    helper.record_plugin_version()
    addon = build_root / "addons/rust_scripting"
    shutil.copy2(addon / "rust_scripting.gdextension.template",
                 addon / "rust_scripting.gdextension")
    if not first_rebuilt or not edited_rebuilt or not result["unchanged_stage_preserved_history"]:
        raise RuntimeError(f"Cargo rebuild detection failed: {result}")
    if godot is not None:
        probe = root / "runtime_performance_probe.gd"
        shutil.copy2(build_root / "addons/rust_scripting/tests/runtime_performance_probe.gd", probe)
        frame_probe = root / "frame_performance_probe.gd"
        shutil.copy2(build_root / "addons/rust_scripting/tests/frame_performance_probe.gd", frame_probe)
        batch_probe = root / "batch_frame_probe.gd"
        shutil.copy2(build_root / "addons/rust_scripting/tests/batch_frame_probe.gd", batch_probe)
        debug_probe = root / "debug_callback_probe.gd"
        shutil.copy2(build_root / "addons/rust_scripting/tests/debug_callback_probe.gd", debug_probe)
        batch_debug_probe = root / "batch_debug_probe.gd"
        shutil.copy2(build_root / "addons/rust_scripting/tests/batch_debug_probe.gd", batch_debug_probe)
        # A fresh source-only project needs an editor scan to register its
        # .gdextension before a headless game process can load .rs resources.
        import_run = subprocess.run(
            [str(godot), "--headless", "--editor", "--path", str(build_root), "--quit-after", "100"],
            text=True, capture_output=True, timeout=120,
        )
        if import_run.returncode or "Rust script language registration: OK" not in import_run.stdout:
            raise RuntimeError(f"Runtime fixture did not register Rust:\n{(import_run.stdout + import_run.stderr)[-6000:]}")
        if not batch_only:
            result["runtime_callback_debug"] = runtime_measurement(godot, build_root, probe)
            result["runtime_frames_debug"] = runtime_measurement(godot, build_root, frame_probe, FRAME_PREFIX)
        result["batch_frames_debug"] = {
            mode: runtime_measurement(godot, build_root, batch_probe, BATCH_PREFIX,
                                      extra_env={"RUST_BATCH_MODE": mode})
            for mode in ("direct", "batch")
        }
        result["batch_debugger"] = runtime_measurement(
            godot, build_root, batch_debug_probe, BATCH_DEBUG_PREFIX, debugger=True,
        )
        if not batch_only:
            result["active_debugger"] = runtime_measurement(
                godot, build_root, debug_probe, DEBUG_PREFIX, debugger=True,
            )
        if release_runtime:
            started = perf_counter()
            release_build = subprocess.run(
                ["cargo", "build", "--release", "--offline", "--manifest-path", str(rust_dir / "Cargo.toml")],
                env=env, text=True, capture_output=True, timeout=1200,
            )
            if release_build.returncode:
                raise RuntimeError(f"Release Cargo build failed:\n{release_build.stderr[-6000:]}")
            result["release_build_ms"] = round((perf_counter() - started) * 1000)
            shutil.copy2(target / "release" / helper.library_name(), staged)
            if not batch_only:
                result["runtime_callback_release"] = runtime_measurement(godot, build_root, probe)
                result["runtime_frames_release"] = runtime_measurement(godot, build_root, frame_probe, FRAME_PREFIX)
            result["batch_frames_release"] = {
                mode: runtime_measurement(godot, build_root, batch_probe, BATCH_PREFIX,
                                          extra_env={"RUST_BATCH_MODE": mode})
                for mode in ("direct", "batch")
            }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, type=Path, help="Source-only add-on install ZIP")
    parser.add_argument("--godot", type=Path, help="Godot 4.7 editor executable")
    parser.add_argument("--native-library", type=Path, help="Already-built matching debug GDExtension")
    parser.add_argument("--counts", default="0,500", help="Comma-separated extra pure Rust file counts")
    parser.add_argument("--build", action="store_true", help="Also time isolated Cargo builds and staging")
    parser.add_argument("--build-only", action="store_true", help="Time Cargo builds without launching the editor")
    parser.add_argument("--runtime", action="store_true", help="After building, compare empty Rust and GDScript callback dispatch")
    parser.add_argument("--release-runtime", action="store_true", help="Also benchmark a release Rust library; requires --runtime")
    parser.add_argument("--batch-only", action="store_true", help="Run only direct versus batched Rust frame probes")
    parser.add_argument("--target-dir", type=Path, help="Reuse a Cargo target cache; default is a temporary clean target")
    parser.add_argument("--output", type=Path, help="Write JSON results outside the Godot project")
    args = parser.parse_args()
    if args.release_runtime and not args.runtime:
        parser.error("--release-runtime requires --runtime")
    if args.batch_only and not args.runtime:
        parser.error("--batch-only requires --runtime")
    counts = [int(value) for value in args.counts.split(",")]
    if not counts or any(value < 0 for value in counts):
        parser.error("--counts must contain nonnegative integers")
    required_files = [args.zip]
    if not args.build_only:
        if args.godot is None or args.native_library is None:
            parser.error("--godot and --native-library are required for editor measurements")
        required_files.extend((args.godot, args.native_library))
    elif args.runtime:
        if args.godot is None:
            parser.error("--godot is required with --runtime")
        required_files.append(args.godot)
    for path in required_files:
        if not path.is_file():
            parser.error(f"Missing file: {path}")
    results = {"package": str(args.zip.resolve()), "runs": []}
    with tempfile.TemporaryDirectory(prefix="godot_rust_plugin_bench_") as temp:
        temporary = Path(temp)
        with ZipFile(args.zip) as archive:
            if not args.build_only:
                for count in counts:
                    root = temporary / f"editor_{count}"
                    probe = fixture(archive, root, args.native_library.resolve(), count)
                    print(f"Measuring editor with {count} extra Rust files...", flush=True)
                    results["runs"].append(editor_measurement(args.godot, root, probe, count, count == max(counts)))
            if args.build or args.build_only or args.runtime:
                print("Measuring isolated Cargo builds and staging...", flush=True)
                target = args.target_dir.resolve() if args.target_dir else temporary / "cargo_target"
                results["build"] = build_measurement(
                    archive, temporary, target, args.godot if args.runtime else None,
                    args.release_runtime, args.batch_only,
                )
                results["build"]["target_cache"] = "reused" if args.target_dir else "clean"
    output = json.dumps(results, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
        print(f"Wrote {args.output}")
    print(output)


if __name__ == "__main__":
    main()
