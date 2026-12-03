#!/usr/bin/env python3
"""Cold headless startup, invalid native candidates and source upgrades in an unrelated project."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import nullcontext

ADDON=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ADDON))
from upgrade_installation import make_receipt


def main():
    env=os.environ.copy();godot=env['GODOT_BIN']
    destination=env.get('RUST_RELIABILITY_TEST_DIR')
    if destination:Path(destination).mkdir(parents=True,exist_ok=False)
    context=nullcontext(destination) if destination else tempfile.TemporaryDirectory(prefix='rust-reliability-')
    with context as tmp:
        root=Path(tmp);project=root/'unrelated project';project.mkdir()
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust reliability"\n', encoding='utf-8')
        def run(name,args,success=True,environment=env):
            result=subprocess.run(args,capture_output=True,text=True,env=environment,timeout=180)
            output=result.stdout+result.stderr;(root/(name+'.log')).write_text(output, encoding='utf-8')
            if (result.returncode==0)!=success:raise RuntimeError(f'{name}: exit {result.returncode}\n'+output[-6000:])
            return output
        installer=ADDON.parents[1]/'install_rust_scripting.py'
        if not installer.exists():installer=ADDON/'install_rust_scripting.py'
        run('install',[sys.executable,str(installer),str(project)])
        installed=project/'addons/rust_scripting';rust=installed/'rust'
        descriptor=installed/'rust_scripting.gdextension'
        shutil.copy2(installed/'rust_scripting.gdextension.template',descriptor)
        # Native EditorPlugin protection must work with the GDScript UI plugin disabled.
        for index in range(10):
            shutil.rmtree(project/'.godot',ignore_errors=True)
            arguments=['--editor','--quit'] if index%2==0 else ['--editor','--import']
            output=run('cold-'+str(index),[godot,'--headless','--path',str(project),*arguments])
            if 'Rust headless documentation barrier: ready' not in output:raise RuntimeError('Missing native documentation barrier')
        print('Cold native startup: 10/10 quick quit/import runs passed with UI plugin disabled',flush=True)
        # Native rollback uses the same transaction and validates before restoration.
        native=next((rust/'staged/debug').glob('*.so'));initial=native.read_bytes()
        (project/'probe.rs').write_text('// godot-rust-script\nuse godot::prelude::*;\nuse godot::classes::Object;\nuse crate::bridge::RustNodeScript;\n#[derive(Default)] pub struct Script;\nimpl RustNodeScript for Script { fn ready(&mut self,_owner:&mut Gd<Object>) {godot_print!("rollback fixture");} }\n', encoding='utf-8')
        run('new-native',[sys.executable,str(rust/'build_editor.py'),'--godot',godot,'--activate'])
        if native.read_bytes()==initial:raise RuntimeError('Changed Rust source produced no candidate change')
        run('native-rollback',[sys.executable,str(rust/'build_editor.py'),'--rollback','--godot',godot,'--activate'])
        if native.read_bytes()!=initial:raise RuntimeError('Native rollback did not restore previous library')
        (project/'probe.rs').unlink()
        print('Native rollback: previous library revalidated and restored',flush=True)
        # Save exact project-specific TOML and unmanaged files through a source upgrade.
        core=project/'core';(core/'src').mkdir(parents=True)
        (core/'Cargo.toml').write_text('[package]\nname="portable_core"\nversion="0.1.0"\nedition="2024"\n', encoding='utf-8')
        (core/'src/lib.rs').write_text('pub fn value()->u64 {42}\n', encoding='utf-8')
        manifest=rust/'Cargo.toml';original=manifest.read_text(encoding='utf-8').replace('[build-dependencies]','portable_core={path="../../../core"}\n\n[build-dependencies]')
        manifest.write_text(original, encoding='utf-8');(installed/'my_notes.md').write_text('User-owned notes, preserve exactly.\n', encoding='utf-8')
        # A real rejected native library must not alter the active installation.
        native=next((rust/'staged/debug').glob('*.so'))
        before=native.read_bytes();stamp=(native.parent/'.plugin-version').read_bytes();desc=descriptor.read_bytes()
        corrupt=root/'invalid.so';corrupt.write_bytes(b'not a native library')
        run('invalid-native',[sys.executable,str(rust/'build_editor.py'),'--stage',str(corrupt),'--godot',godot,'--activate'],success=False)
        if native.read_bytes()!=before or (native.parent/'.plugin-version').read_bytes()!=stamp or descriptor.read_bytes()!=desc:raise RuntimeError('Invalid candidate changed active installation')
        print('Invalid native candidate: rejected, active binary/version/descriptor preserved',flush=True)
        # Prepare a new release with different metadata, retaining the same native requirements.
        vendor=root/'next-release';shutil.copytree(ADDON,vendor,ignore=shutil.ignore_patterns('target','staged','export','__pycache__','.godot','Cargo.lock'))
        # Standalone test sources are already sanitized by the packager.
        cfg=vendor/'plugin.cfg';cfg.write_text(cfg.read_text(encoding='utf-8').replace('version="','version="upgrade-test-',1), encoding='utf-8');make_receipt(vendor)
        # Deterministic Cargo failure while preparing must leave the installed source intact.
        cargo=root/'failed-cargo';cargo.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cargo test wrapper"; exit 0; fi\necho "injected upgrade build failure" >&2\nexit 37\n', encoding='utf-8');cargo.chmod(0o755)
        run('failed-upgrade',[sys.executable,str(vendor/'install_rust_scripting.py'),str(project),'--upgrade'],success=False,environment={**env,'CARGO':str(cargo)})
        if native.read_bytes()!=before or manifest.read_text(encoding='utf-8')!=original or (installed/'plugin.cfg').read_bytes()!=(ADDON/'plugin.cfg').read_bytes():raise RuntimeError('Failed upgrade changed installed source/binary')
        run('successful-upgrade',[sys.executable,str(vendor/'install_rust_scripting.py'),str(project),'--upgrade'])
        if manifest.read_text(encoding='utf-8')!=original or (installed/'my_notes.md').read_text(encoding='utf-8')!='User-owned notes, preserve exactly.\n':raise RuntimeError('Upgrade lost custom Cargo/user files')
        previous=project/'addons/.rust_scripting.previous'
        if not previous.is_dir() or (previous/'rust/Cargo.toml').read_text(encoding='utf-8')!=original:raise RuntimeError('Previous installation backup missing')
        after_upgrade=native.read_bytes()
        run('cross-version-rollback-rejected',[sys.executable,str(rust/'build_editor.py'),'--rollback','--godot',godot],success=False)
        if native.read_bytes()!=after_upgrade:raise RuntimeError('Rejected cross-version rollback changed active binary')
        # No native library or backup source should accidentally be discovered as a user script.
        run('post-upgrade-import',[godot,'--headless','--editor','--path',str(project),'--import'])
        print('Source upgrade: build failure preserved old install; successful upgrade kept Cargo dependencies/user files and full previous installation',flush=True)
        (project/'library_probe.gd').write_text('''extends SceneTree
func _initialize():
    var result=load("res://addons/rust_scripting/library_sync.gd").libraries()
    if result.has("error") or result.items.size()!=1 or result.items[0].name!="portable_core":
        push_error("Backup/pending crates leaked into discovery");quit(1);return
    print("RUST_LIBRARY_DISCOVERY_PASS");quit(0)
''', encoding='utf-8')
        output=run('library-discovery',[godot,'--headless','--path',str(project),'--script','res://library_probe.gd'])
        if 'RUST_LIBRARY_DISCOVERY_PASS' not in output:raise RuntimeError(output)
        # Exercise the real editor callback and preserve source-location diagnostics on a rejected build.
        probe=project/'addons/build_probe';probe.mkdir()
        (probe/'plugin.cfg').write_text('[plugin]\nname="Build diagnostic probe"\ndescription="test"\nauthor="test"\nversion="1"\nscript="plugin.gd"\n', encoding='utf-8')
        (probe/'plugin.gd').write_text('''@tool
extends EditorPlugin
func _enter_tree():call_deferred("verify_build")
func rust_plugin(node):
    if node is EditorPlugin and node.get_script()!=null and node.get_script().resource_path=="res://addons/rust_scripting/plugin.gd":return node
    for child in node.get_children():
        var found=rust_plugin(child)
        if found!=null:return found
    return null
func verify_build():
    var plugin=rust_plugin(get_tree().root)
    var library="res://addons/rust_scripting/rust/staged/debug/libgodot_rust_scripting.so"
    var before=FileAccess.get_sha256(library)
    var ok=false
    if plugin!=null and not plugin.call("_run_build_now"):
        var items=plugin.get("_diagnostics")
        for i in range(items.item_count):
            if "Rust syntax:" in items.get_item_text(i):ok=true
    if not ok or before!=FileAccess.get_sha256(library):
        push_error("Invalid build lost its source diagnostic or changed the native library");get_tree().quit(1);return
    print("RUST_EDITOR_BUILD_FAILURE_PASS");get_tree().quit(0)
''', encoding='utf-8')
        (project/'invalid.rs').write_text('// godot-rust-script\npub struct {\n', encoding='utf-8')
        with (project/'project.godot').open('a', encoding='utf-8') as f:f.write('[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg","res://addons/build_probe/plugin.cfg")\n')
        output=run('editor-build-failure',[godot,'--headless','--editor','--path',str(project),'--quit-after','1000000'])
        if 'RUST_EDITOR_BUILD_FAILURE_PASS' not in output:raise RuntimeError(output)
        print('Editor Build Rust: syntax diagnostics preserved and failed build did not replace native library; backup crates excluded from discovery',flush=True)
        (root/'PASS').write_text('cold-start, native rejection and source upgrades passed\n', encoding='utf-8')

if __name__=='__main__':main()
