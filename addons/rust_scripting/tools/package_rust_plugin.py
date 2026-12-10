#!/usr/bin/env python3
"""Create a source-only Godot add-on ZIP and a standalone GitHub repository tree."""

from __future__ import annotations

import configparser
import hashlib
import os
from pathlib import Path
import re
import shutil
import zipfile


SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[3] if SCRIPT.parents[1].name == "rust_scripting" else SCRIPT.parents[1]
ADDON = ROOT / "addons" / "rust_scripting"
PROJECT_DEPENDENCIES_BEGIN = "# BEGIN PROJECT RUST LIBRARIES\n"
PROJECT_DEPENDENCIES_END = "# END PROJECT RUST LIBRARIES\n"
DIST = Path(os.environ.get(
    "GODOT_RUST_SCRIPTING_DIST_DIR",
    str(ROOT.parent / "godot-rust-scripting-distribution"),
)).expanduser().resolve()


def ignored(directory: str, names: list[str]) -> set[str]:
    folder = Path(directory)
    excluded = set()
    for name in names:
        path = folder / name
        if path.is_dir() and name in {"target", "staged", "export", "__pycache__", ".git", ".godot"}:
            excluded.add(name)
        elif name in {"script_map.json", "invalid_scripts.json", "generated.rs", ".install-generation"}:
            excluded.add(name)
        elif name == "Cargo.lock":
            excluded.add(name)
        elif folder.name == "bridge" and name == "scripts":
            excluded.add(name)
        elif name.endswith((".pyc", ".import", ".tmp")):
            excluded.add(name)
    return excluded


def canonicalize_vendor_text(addon: Path) -> None:
    """Release text uses LF regardless of checkout settings; user projects are untouched."""
    suffixes={'.gd','.cfg','.toml','.rs','.cpp','.py','.md','.svg','.json','.yaml','.yml','.lock','.template','.example','.txt','.uid','.patch'}
    for path in addon.rglob('*'):
        if not path.is_file() or (path.suffix not in suffixes and path.name not in {'LICENSE','.gitignore','.gdignore'}):continue
        data=path.read_bytes();data.decode('utf-8')
        if b'\r\n' in data:path.write_bytes(data.replace(b'\r\n',b'\n'))


def write_zip(source: Path, destination: Path, *, include_root_installer: bool) -> None:
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        if include_root_installer:
            installer = zipfile.ZipInfo("install_rust_scripting.py")
            installer.create_system = 3
            installer.date_time = (2026, 1, 1, 0, 0, 0)
            installer.compress_type = zipfile.ZIP_DEFLATED
            installer.external_attr = 0o644 << 16
            archive.writestr(
                installer, (source / "install_rust_scripting.py").read_bytes(),
                compress_type=zipfile.ZIP_DEFLATED, compresslevel=9,
            )
        for file in sorted(source.rglob("*"), key=lambda path: path.relative_to(source).as_posix()):
            if not file.is_file():
                continue
            relative = file.relative_to(source).as_posix()
            item = zipfile.ZipInfo(f"addons/rust_scripting/{relative}")
            item.create_system = 3
            item.date_time = (2026, 1, 1, 0, 0, 0)
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = 0o644 << 16
            archive.writestr(item, file.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(destination) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("The generated ZIP failed its integrity check")


def validate_package(addon: Path) -> None:
    required = (
        "tests/workspace_async_smoke.py", "tests/workspace_operations_smoke.py", "tests/test_workspace_async.py", "tests/test_workspace_control.py", "tests/test_workspace_references.py", "docs/WORKSPACE_TRANSACTIONS.md",
        "rust/workspace_async.py", "rust/workspace_control.py", "rust/workspace_references.py", "rust_workspace_job.gd",
        "rust/native_workspace_transaction.py", "tests/path_state_smoke.py", "tests/native_resource_edits_smoke.py", "docs/NEXT_CONTRACT_STEPS.md", "tests/test_native_workspace_transaction.py",
        "engine/4.7.2-contracts-v2/manifest.json", "engine/4.7.2-contracts-v2/script-contracts.patch",
        "tools/engine_profiles.py", "tools/custom_engine.py", "rust/src/native_profile.rs",
        "tests/native_profile_smoke.py", "tests/test_custom_engine.py", "tests/test_engine_profiles.py", "tests/test_custom_export_guard.py", "docs/CUSTOM_ENGINE_PROFILE.md",
        "engine/4.7.2-contracts-v1/manifest.json", "engine/4.7.2-contracts-v1/script-contracts.patch",
        "native_debugger.gd", "tools/native_debugger.py", "tools/lldb_session.py", "tools/fetch_native_debugger.py", "rust/sync_libraries.py", "rust/script_inputs.py", "rust/binary_sources.py",
        "tests/debug_instance_smoke.py", "tests/embedded_binary_smoke.py", "tests/embedded_editor_smoke.py", "tests/test_binary_sources.py",
        "tests/iteration_smoke.py", "tests/workload_campaign.py", "docs/ITERATION_AND_DEBUGGING.md",
        "plugin.cfg",
        "docs/AUTHORING_API.md",
        "docs/PERSISTENCE_AND_LOADING.md",
        "rust/src/native_virtuals.rs",
        "rust/src/source_identity.rs",
        "rust/src/source_load.rs",
        "rust/rust_script_debug/src/authoring.rs",
        "tests/authoring_smoke.py",
        "tests/native_runtime_smoke.py",
        "tests/persistence_smoke.py",
        "tests/persistence_editor_smoke.py",
        "tests/persistence_editor_probe.gd",
        "install_rust_scripting.py",
        "plugin.gd",
        "rust_editor_actions.gd",
        "rust_workspace_edit.gd",
        "rust/src/analyzer_actions.rs",
        "ci/baselines.json",
        "ci/release-profile.json",
        "ci/script-api.json",
        "ci/script-contract-matrix.json",
        "tools/contract_matrix.py",
        "tools/format_buffer.py",
        "tests/editor_actions_smoke.py",
        "tests/editor_actions_probe.gd",
        "tests/test_format_buffer.py",
        "tests/test_baseline.py",
        "docs/SCRIPT_CONTRACT_MATRIX.md",
        "docs/EDITOR_ACTIONS.md",
        "library_sync.gd",
        "pure_library.gd",
        "pure_module_menu.gd",
        "pure-rust.svg",
        "gd-rust.svg",
        "rust_scripting.gdextension.template",
        "rust/Cargo.toml",
        "rust/build.rs",
        "rust/build_editor.py",
        "rust/build_export.py",
        "tools/export_game.py", "tools/export_transaction.py", "guarded_export.gd",
        "tools/release_readiness.py", "tools/fetch_native_godot.py", "ci/release-policy.json",
        "tests/guarded_export_smoke.py", "tests/android_device_campaign.py", "tests/desktop_campaign.py",
        "tests/native_dap_smoke.py", "tests/desktop_lifecycle.py", "tests/test_native_dap.py", "tests/test_package_identity.py",
        "tests/test_export_publication.py", "tests/test_export_syntax.py", "tests/test_release_readiness.py", "tests/test_android_prepared.py",
        "docs/RELEASE_ACCEPTANCE.md", "ci/native-desktop.yml",
        "tests/object_export_smoke.py",
        "tests/android_export_smoke.py",
        "templates/godot_resource.rs.template",
        "templates/godot_refcounted.rs.template",
        "docs/EXPORTING.md",
        "tools/benchmark_plugin.py",
        "rust/src/lib.rs",
        "rust/src/async_scope.rs",
        "rust/src/dispatch_state.rs",
        "rust/src/ownership.rs",
        "rust/src/class_callbacks.rs",
        "tests/runtime_contract_smoke.py",
        "tests/lifetime_contract_sources.py",
        "tests/worker_contract_sources.py",
        "tests/class_callback_sources.py",
        "rust/src/properties.rs",
        "tests/editor_integration_smoke.py",
        "tests/inspector_contract_sources.py",
        "tests/debugger_contract_sources.py",
        "tests/remote_debug_probe.py",
        "docs/INSPECTOR_DEBUGGER.md",
        "docs/SAFETY_WORKERS_CALLBACKS.md",
        "rust/src/startup.rs",
        "rust/library_transaction.py",
        "upgrade_installation.py",
        "tests/test_transactions.py",
        "tests/reliability_smoke.py",
        "rust/src/script_api.rs",
        "tests/portable_smoke.py",
        "tests/portable_sources.py",
        "ci/validate.yml",
        "tests/contracts_smoke.py",
        "docs/IMPLEMENTATION_STEPS.md",
        "docs/PORTABLE_PLUGIN.md",
        "templates/godot_node.rs.template",
        "templates/pure_module.rs.template",
        "docs/LANGUAGE_EDITOR_SUPPORT.md",
        "docs/ROADMAP.md",
        "docs/RELIABILITY_PLAN.md",
        "docs/OPTIMIZATION.md",
        "docs/PERFORMANCE.md",
        "docs/REFERENCES.md",
        "docs/UPGRADING.md",
        "docs/INSTALLATION_SAFETY.md",
        "docs/TROUBLESHOOTING.md",
        "tests/performance_probe.gd",
        "tests/clean_install_smoke.py",
        "tests/batch_semantics_probe.gd",
        "tests/batch_semantics_smoke.py",
        "tests/runtime_performance_probe.gd",
        "tests/frame_performance_probe.gd",
        "tests/batch_frame_probe.gd",
        "tests/batch_debug_probe.gd",
        "tests/debug_callback_probe.gd",
        "LICENSE",
        "CHANGELOG.md",
    )
    for relative in required:
        if not (addon / relative).is_file():
            raise RuntimeError(f"Missing release file: {relative}")
    if (addon / "rust_scripting.gdextension").exists():
        raise RuntimeError("The source-only package must activate its GDExtension after staging")
    for file in addon.rglob("*"):
        relative = file.relative_to(addon)
        if file.is_dir() and file.name in {"target", "staged", "export", ".godot"}:
            raise RuntimeError(f"Build directory leaked into source package: {relative}")
        if not file.is_file():
            continue
        if file.suffix in {".so", ".dll", ".dylib", ".rlib", ".rmeta", ".o", ".pyc"}:
            raise RuntimeError(f"Native build artifact leaked into source package: {relative}")
        if file.name == "Cargo.lock":
            raise RuntimeError(f"Project Cargo.lock leaked into source package: {relative}")
        if file.name == "Cargo.toml":
            for dependency_path in re.findall(r'\bpath\s*=\s*["\']([^"\']+)["\']', file.read_text(encoding="utf-8")):
                resolved = (file.parent / dependency_path).resolve()
                if not resolved.is_relative_to(addon.resolve()) or not (resolved / "Cargo.toml").is_file():
                    raise RuntimeError(f"Unpackaged Cargo path dependency in {relative}: {dependency_path}")
        if file.suffix == ".md":
            for match in re.finditer(r'(?<!!)\[[^]]+\]\(([^)]+)\)', file.read_text(encoding="utf-8")):
                target = match.group(1).split("#", 1)[0]
                if not target or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
                    continue
                if target.startswith("/") or not (file.parent / target).is_file():
                    raise RuntimeError(f"Broken local documentation link in {relative}: {target}")


def remove_project_dependencies(manifest: Path) -> None:
    """Keep game-specific path dependencies in the project, not the add-on release."""
    content = manifest.read_text(encoding="utf-8")
    begin_count = content.count(PROJECT_DEPENDENCIES_BEGIN)
    end_count = content.count(PROJECT_DEPENDENCIES_END)
    if begin_count == end_count == 0:
        return
    if begin_count != 1 or end_count != 1:
        raise RuntimeError("Cargo.toml must contain one project dependency section")
    start = content.index(PROJECT_DEPENDENCIES_BEGIN)
    end = content.index(PROJECT_DEPENDENCIES_END) + len(PROJECT_DEPENDENCIES_END)
    if end < start:
        raise RuntimeError("Project dependency section is out of order")
    manifest.write_text(content[:start] + content[end:], encoding="utf-8")


def main() -> None:
    if DIST.is_relative_to(ROOT.resolve()):
        raise ValueError("Release output must be outside the Godot project directory")
    config = configparser.ConfigParser()
    config.read(ADDON / "plugin.cfg")
    version = config["plugin"]["version"].strip('"')
    if not version or "/" in version or "\\" in version:
        raise ValueError("Invalid plugin version")

    DIST.mkdir(parents=True, exist_ok=True)
    (DIST / ".gdignore").touch()
    repository = DIST / f"godot-rust-scripting-v{version}"
    if repository.exists():
        shutil.rmtree(repository)
    packaged_addon = repository / "addons" / "rust_scripting"
    shutil.copytree(ADDON, packaged_addon, ignore=ignored)
    (packaged_addon / "rust_scripting.gdextension").unlink(missing_ok=True)
    remove_project_dependencies(packaged_addon / "rust" / "Cargo.toml")
    canonicalize_vendor_text(packaged_addon)
    validate_package(packaged_addon)
    import sys
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(packaged_addon))
    from upgrade_installation import make_receipt
    make_receipt(packaged_addon)
    validate_package(packaged_addon)
    (repository / ".github" / "workflows").mkdir(parents=True)
    for workflow in ["validate.yml","native-desktop.yml"]:
        shutil.copy2(packaged_addon / "ci" / workflow, repository / ".github" / "workflows" / workflow)
    (repository / "tools").mkdir()
    shutil.copy2(__file__, repository / "tools" / "package_rust_plugin.py")
    shutil.copy2(packaged_addon / "install_rust_scripting.py", repository / "install_rust_scripting.py")
    shutil.copy2(ADDON / "LICENSE", repository / "LICENSE")
    (repository / "README.md").write_text(
        "# Rust Scripting for Godot\n\n"
        "Installable Godot 4.7 Rust script language add-on. "
        "See the [installation guide](addons/rust_scripting/README.md), "
        "[language and editor support](addons/rust_scripting/docs/LANGUAGE_EDITOR_SUPPORT.md), "
        "[upgrading](addons/rust_scripting/docs/UPGRADING.md), "
        "[troubleshooting](addons/rust_scripting/docs/TROUBLESHOOTING.md), "
        "[reliability gates](addons/rust_scripting/docs/RELIABILITY_PLAN.md), "
        "and [references](addons/rust_scripting/docs/REFERENCES.md).\n\n"
        "Install into a closed Godot project with "
        "`python3 install_rust_scripting.py /path/to/project`. "
        "This copies the add-on and runs its native build helper before the editor opens.\n\n"
        "Use the `-godot.zip` archive for Godot's AssetLib install dialog. "
        "It contains only `addons/rust_scripting/` and avoids placing a CLI installer "
        "in the project root. Use the `-install.zip` archive when installing with Python.\n\n"
        "Run `python3 tools/package_rust_plugin.py` to create both ZIPs "
        "in a sibling `godot-rust-scripting-distribution/` directory.\n",
        encoding="utf-8",
    )
    (repository / ".gitignore").write_text("/.godot/\n", encoding="utf-8")

    print(f"GitHub repository tree: {repository}")
    for suffix, include_root_installer, label in (
        ("install", True, "CLI installer ZIP"),
        ("godot", False, "Godot AssetLib ZIP"),
    ):
        archive = DIST / f"godot-rust-scripting-v{version}-{suffix}.zip"
        write_zip(packaged_addon, archive, include_root_installer=include_root_installer)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        print(f"{label}: {archive} ({archive.stat().st_size:,} bytes)")
        print(f"SHA-256: {digest}")


if __name__ == "__main__":
    main()
