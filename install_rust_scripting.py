#!/usr/bin/env python3
"""Install the Rust scripting add-on and build its native editor library."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from contextlib import contextmanager
if sys.version_info < (3,11):raise SystemExit('Rust Scripting installer requires Python 3.11 or newer')
sys.path.insert(0, str(Path(__file__).resolve().parent / 'addons' / 'rust_scripting'))
from upgrade_installation import prepare, commit, recover, make_receipt, RECEIPT


ADDON_RELATIVE = Path("addons") / "rust_scripting"
PROJECT_DEPS_BEGIN = "# BEGIN PROJECT RUST LIBRARIES\n"
PROJECT_DEPS_END = "# END PROJECT RUST LIBRARIES\n"


def source_addon() -> Path:
    script_dir = Path(__file__).resolve().parent
    for candidate in (script_dir, script_dir / ADDON_RELATIVE):
        if (candidate / "plugin.cfg").is_file() and (
            candidate / "rust" / "build_editor.py"
        ).is_file():
            return candidate
    raise FileNotFoundError("This installer needs the bundled addons/rust_scripting directory")


def ignore_build_artifacts(directory: str, names: list[str]) -> set[str]:
    folder = Path(directory)
    excluded: set[str] = set()
    for name in names:
        path = folder / name
        if path.is_dir() and name in {
            "target", "staged", "export", "__pycache__", ".git", ".godot"
        }:
            excluded.add(name)
        elif name in {
            "script_map.json", "invalid_scripts.json", "generated.rs", "Cargo.lock",
            "rust_scripting.gdextension", ".install-generation",
        }:
            excluded.add(name)
        elif folder.name == "bridge" and name == "scripts":
            excluded.add(name)
        elif name.endswith((".pyc", ".import", ".tmp")):
            excluded.add(name)
    return excluded


def remove_source_project_dependencies(manifest: Path) -> None:
    """Do not carry one project's synchronized Cargo libraries into another."""
    content = manifest.read_text(encoding="utf-8")
    begins = content.count(PROJECT_DEPS_BEGIN)
    ends = content.count(PROJECT_DEPS_END)
    if begins == ends == 0:
        return
    if begins != 1 or ends != 1:
        raise ValueError(f"Invalid project dependency section in {manifest}")
    start = content.index(PROJECT_DEPS_BEGIN)
    end = content.index(PROJECT_DEPS_END) + len(PROJECT_DEPS_END)
    if end < start:
        raise ValueError(f"Reversed project dependency section in {manifest}")
    manifest.write_text(content[:start] + content[end:], encoding="utf-8")


@contextmanager
def install_lock(project: Path):
    # A stable lock outside the replaced directory survives process termination.
    path = project/'.godot/rust_scripting/install.lock';path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as f:
        if os.name=='nt':
            import msvcrt
            f.write(b'0');f.flush();f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX)
        try:yield
        finally:
            if os.name=='nt':f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)


def install(project: Path, upgrade: bool = False, baseline: Path | None = None) -> Path:
    project = project.expanduser().resolve()
    if not (project / "project.godot").is_file():
        raise FileNotFoundError(f"Godot project.godot not found in {project}")
    cargo = os.environ.get("CARGO", "cargo")
    if shutil.which(cargo) is None:
        raise FileNotFoundError(f"Cargo executable not found: {cargo}")

    source = source_addon()
    destination = project / ADDON_RELATIVE
    if destination.is_symlink() or destination.parent.is_symlink():
        raise FileExistsError(f"Refusing to install through symlink: {destination}")
    with install_lock(project):
        recover(project)
        for orphan in destination.parent.glob('.rust_scripting.installing-*'):
            token=orphan.name.removeprefix('.rust_scripting.installing-')
            if len(token)==32 and all(c in '0123456789abcdef' for c in token) and orphan.is_dir() and not orphan.is_symlink():shutil.rmtree(orphan)
        if destination.exists() and destination.resolve()==source:
            if upgrade:raise RuntimeError('Run --upgrade from the extracted new release, not the installed add-on')
            _build(destination,project)
        else:
            if destination.exists() and not upgrade:
                raise FileExistsError(f'{destination} already exists. Use --upgrade from the new release after closing Godot; no files were overwritten.')
            addons_dir=destination.parent;addons_dir.mkdir(parents=True,exist_ok=True)
            token=uuid.uuid4().hex;staging=addons_dir/('.rust_scripting.installing-'+token)
            # Sanitize the source once without carrying game-specific dependencies.
            import tempfile
            with tempfile.TemporaryDirectory(prefix='rust-release-source-') as temp:
                vendor=Path(temp)/'addon';shutil.copytree(source,vendor,ignore=ignore_build_artifacts)
                remove_source_project_dependencies(vendor/'rust/Cargo.toml')
                make_receipt(vendor)
                expected=None
                try:
                    if destination.exists():
                        expected=prepare(destination,vendor,staging,ignore_build_artifacts,baseline)
                        descriptor=destination/'rust_scripting.gdextension'
                        if descriptor.exists():shutil.copy2(descriptor,staging/descriptor.name)
                        old_versions=destination/'rust/staged/debug'
                        if old_versions.exists():shutil.copytree(old_versions,staging/'rust/staged/debug',dirs_exist_ok=True)
                    else:shutil.copytree(vendor,staging)
                    _build(staging,project)
                    # Same lock as Build Rust/Build Editor; no stage/promotion may overlap the rename.
                    sys.path.insert(0,str(staging/'rust'))
                    import build_editor
                    with build_editor.build_lock():commit(project,staging,token,expected)
                finally:
                    if staging.exists():shutil.rmtree(staging)
            print(f'Installed validated Rust Scripting source: {destination}',flush=True)

    # A fresh editor scan with an active GDExtension but a disabled EditorPlugin
    # can abort on Godot 4.7.2 when the process exits immediately. Keep the
    # descriptor inactive until the plugin has loaded in the editor. Existing
    # installations retain their descriptor during a rebuild.
    print(
        "Rust library staged. Open Godot and enable Rust Scripting in "
        "Project Settings > Plugins; the plugin will activate the extension "
        "and restart the editor.",
        flush=True,
    )
    return destination


def _build(addon: Path, project: Path) -> None:
    print('Building and validating the native Rust editor library...',flush=True)
    result=subprocess.run([sys.executable,str(addon/'rust/build_editor.py')],cwd=project,check=False)
    if result.returncode:raise RuntimeError(f'Native build/validation failed (exit {result.returncode}); previous installation preserved.')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "project", nargs="?", type=Path, default=Path.cwd(),
        help="Godot project directory containing project.godot (default: current directory)",
    )
    parser.add_argument('--upgrade', action='store_true', help='Upgrade from an extracted release; close Godot first')
    parser.add_argument('--baseline', type=Path, help='Extracted previous release add-on for a legacy installation without a receipt')
    parser.add_argument('--godot', help='Godot editor executable used to validate the candidate')
    parser.add_argument('--recover', action='store_true', help='Recover an interrupted installation without building')
    args = parser.parse_args()
    if args.godot:os.environ['GODOT_BIN']=args.godot
    try:
        if args.recover:
            with install_lock(args.project.resolve()):recover(args.project.resolve())
        else:install(args.project,args.upgrade,args.baseline)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Rust Scripting installation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
