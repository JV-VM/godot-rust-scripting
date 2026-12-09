#!/usr/bin/env python3
"""Exercise real rust-analyzer, including asynchronous completion in Godot."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from contextlib import nullcontext

from batch_semantics_smoke import ADDON


PROBE = """@tool
extends EditorPlugin

func _enter_tree() -> void:
    _run.call_deferred()

func _run() -> void:
    for i in range(10):
        await get_tree().process_frame
    var language: Object
    for i in range(Engine.get_script_language_count()):
        var candidate := Engine.get_script_language(i)
        if candidate.has_method("analyzer_metrics"):
            language = candidate
            break
    if language == null:
        push_error("Rust language unavailable")
        get_tree().quit(1)
        return
    language.call("analyzer_open_buffers", "{}")
    if JSON.parse_string(language.call("analyzer_metrics")).started:
        push_error("rust-analyzer started without an open Rust document")
        get_tree().quit(1)
        return
    for path in ["res://Scripts/worker.rs", "res://pure_core/src/lib.rs"]:
        var script: Script = load(path)
        if script == null:
            push_error("Unable to open " + path)
            get_tree().quit(1)
            return
        get_editor_interface().edit_script(script, 1, 1)
        await get_tree().process_frame
        var editor := get_editor_interface().get_script_editor().get_current_editor()
        var code := editor.get_base_editor() as CodeEdit
        code.set_line(code.get_line_count() - 1, "fn completion_probe() { let _ = String::; }")
        code.set_caret_line(code.get_line_count() - 1)
        code.set_caret_column(code.get_line(code.get_caret_line()).find("String::") + 8)
        code.grab_focus()
        await get_tree().process_frame
        var started := Time.get_ticks_msec()
        code.request_code_completion(true)
        print("LSP_EDITOR_FIRST_REQUEST_MS ", Time.get_ticks_msec() - started, " ", path)
        var deadline := Time.get_ticks_msec() + 120000
        var found := false
        while Time.get_ticks_msec() < deadline:
            for option in code.get_code_completion_options():
                if String(option.get("display_text", "")).begins_with("new — "):
                    found = true
                    break
            if found:
                break
            await get_tree().create_timer(0.05).timeout
        if not found:
            push_error("Asynchronous completion did not reach CodeEdit for " + path)
            get_tree().quit(1)
            return
        print("LSP_EDITOR_COMPLETION_PASS ", path)
    get_tree().quit(0)
"""


def main() -> None:
    env = os.environ.copy()
    destination = env.get("RUST_ANALYZER_TEST_DIR")
    if destination:
        Path(destination).mkdir(parents=True, exist_ok=False)
    context = nullcontext(destination) if destination else tempfile.TemporaryDirectory(prefix="rust-analyzer-smoke-")
    with context as temporary:
        root = Path(temporary).resolve()
        env["GODOT_RUST_SCRIPTING_DIST_DIR"] = str(root / "dist")
        godot = env["GODOT_BIN"]

        def run(name: str, args: list[str], timeout: int = 240) -> str:
            log = root / f"{name}.log"
            with log.open("w", encoding="utf-8") as output:
                result = subprocess.run(args, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=timeout)
            text = log.read_text(errors="replace", encoding='utf-8')
            if result.returncode:
                raise RuntimeError(f"{name}: exit {result.returncode}\n{text[-5000:]}")
            return text

        run("package", [sys.executable, str(ADDON / "tools/package_rust_plugin.py")])
        source = next((root / "dist").glob("godot-rust-scripting-v*/addons/rust_scripting"))
        project = root / "unrelated LSP project"
        addon = project / "addons/rust_scripting"
        shutil.copytree(source, addon)
        (project / "Scripts").mkdir()
        shutil.copyfile(addon / "examples/worker.rs.example", project / "Scripts/worker.rs")
        pure = project / "pure_core"
        (pure / "src").mkdir(parents=True)
        (pure / "Cargo.toml").write_text('[package]\nname="pure_core"\nversion="0.1.0"\nedition="2024"\n', encoding='utf-8')
        (pure / "src/lib.rs").write_text("pub fn value() -> i64 { 42 }\n", encoding='utf-8')
        config = project / "project.godot"
        config.write_text('config_version=5\n[application]\nconfig/name="Rust LSP validation"\n', encoding='utf-8')
        shutil.copyfile(addon / "ci/validation.Cargo.lock", addon / "rust/Cargo.lock")
        run("build", [sys.executable, str(addon / "rust/build_editor.py")])
        manifest = addon / "rust/Cargo.toml"
        run("live-analyzer", ["cargo", "test", "--locked", "--manifest-path", str(manifest), "--lib",
            "live_server_", "--", "--ignored", "--test-threads=1", "--nocapture"], timeout=600)
        print("Live analyzer: diagnostics, completion, definitions, rename and editor actions PASS", flush=True)
        shutil.copy2(addon / "rust_scripting.gdextension.template", addon / "rust_scripting.gdextension")
        run("import", [godot, "--headless", "--editor", "--path", str(project), "--import"])
        probe = project / "addons/lsp_probe"
        probe.mkdir()
        (probe / "plugin.gd").write_text(PROBE, encoding='utf-8')
        (probe / "plugin.cfg").write_text('[plugin]\nname="LSP Probe"\nscript="plugin.gd"\n', encoding='utf-8')
        with config.open("a", encoding='utf-8') as settings:
            settings.write('\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg", "res://addons/lsp_probe/plugin.cfg")\n')
        output = run("editor", [godot, "--headless", "--editor", "--path", str(project)], timeout=270)
        if "SCRIPT ERROR:" in output or "ERROR:" in output or output.count("LSP_EDITOR_COMPLETION_PASS") != 2:
            raise RuntimeError(output[-5000:])
        print("Godot CodeEdit: asynchronous completion for attached and pure Rust PASS", flush=True)


if __name__ == "__main__":
    main()
