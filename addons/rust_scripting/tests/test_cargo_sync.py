"""Cargo text belongs to the user, including aliases, workspace/target policies."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import sync_libraries as sync
from script_inputs import prepare

class CargoSync(unittest.TestCase):
    def fixture(self, directory):
        root=Path(directory);manifest=root/'addons/rust_scripting/rust/Cargo.toml'
        manifest.parent.mkdir(parents=True);manifest.write_text('[package]\nname="bridge"\nversion="0.1.0"\n[dependencies]\n', encoding='utf-8')
        return root,manifest
    def crate(self,root,path,name,extra=''):
        p=root/path;(p/'src').mkdir(parents=True)
        (p/'Cargo.toml').write_text(f'[package]\nname="{name}"\nversion="0.1.0"\n'+extra, encoding='utf-8')
        (p/'src/lib.rs').write_text('pub fn run() {}\n', encoding='utf-8');return p
    def test_workspace_alias_target_features_and_exact_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory)
            self.crate(root,'members/core','core')
            self.crate(root,'members/ai','ai')
            self.crate(root,'members/tools','tools','[package.metadata.rust-scripting]\nsync=false\n')
            (root/'Cargo.toml').write_text('[workspace]\nmembers=["members/*"]\n[workspace.dependencies]\nengine_core={package="core",path="members/core",features=["custom"]}\n', encoding='utf-8')
            original=p.read_text(encoding='utf-8')+'engine_core={workspace=true,default-features=false}\n[target.\'cfg(unix)\'.dependencies.brain]\npackage="ai"\npath="../../../members/ai"\nfeatures=["a", "b"] # retain comment\n'
            p.write_text(original, encoding='utf-8')
            self.assertFalse(sync.synchronize(root)['changed']);self.assertEqual(p.read_text(encoding='utf-8'),original)
    def test_idempotence_move_and_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory);crate=self.crate(root,'core','logic')
            self.assertTrue(sync.synchronize(root)['changed'])
            before=p.read_bytes();stamp=p.stat().st_mtime_ns
            self.assertFalse(sync.synchronize(root)['changed']);self.assertEqual(p.stat().st_mtime_ns,stamp)
            crate.rename(root/'relocated');sync.synchronize(root)
            self.assertIn('../../../relocated',p.read_text(encoding='utf-8'));self.assertNotIn('../../../core',p.read_text(encoding='utf-8'))
            (root/'relocated/Cargo.toml').write_text('[package]\nname="logic"\nversion="0.1.0"\n[package.metadata.rust-scripting]\nsync=false\n', encoding='utf-8')
            sync.synchronize(root);self.assertNotIn('"logic" =',p.read_text(encoding='utf-8'))
            self.assertNotEqual(before,p.read_bytes())
    def test_moved_user_dependency_and_duplicate_names_fail_without_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory);self.crate(root,'new','core')
            text=p.read_text(encoding='utf-8')+'alias={package="core",path="../../../old",optional=true}\n';p.write_text(text, encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'moved/missing'):sync.synchronize(root)
            self.assertEqual(p.read_text(encoding='utf-8'),text)
            self.crate(root,'other','core')
            with self.assertRaisesRegex(ValueError,'Multiple project crates'):sync.synchronize(root)
    def test_dev_dependency_and_multiline_paths_are_authoritative(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory);self.crate(root,'core','core')
            text=p.read_text(encoding='utf-8')+'[dev-dependencies.renamed]\npackage="core"\npath="../../../core"\nfeatures=[\n "special",\n]\n';p.write_text(text, encoding='utf-8')
            self.assertFalse(sync.synchronize(root)['changed']);self.assertEqual(p.read_text(encoding='utf-8'),text)
    def test_invalid_marker_cannot_corrupt_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory);text=p.read_text(encoding='utf-8')+sync.AUTO_BEGIN;p.write_text(text, encoding='utf-8')
            with self.assertRaises(ValueError):sync.synchronize(root)
            self.assertEqual(p.read_text(encoding='utf-8'),text)
    def test_marker_like_text_inside_multiline_string_is_never_modified(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory)
            content='[package]\nname="bridge"\nversion="0.1.0"\ndescription="""\n'+sync.PROJECT_BEGIN+sync.AUTO_BEGIN+'User description; not generated data.\n'+sync.AUTO_END+sync.PROJECT_END+'"""\n[dependencies]\n'
            p.write_text(content, encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'user TOML data'):sync.synchronize(root)
            self.assertEqual(p.read_text(encoding='utf-8'),content)

    def test_workspace_bridge_isolation_and_user_unlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory);crate=self.crate(root,'core','logic')
            (root/'Cargo.toml').write_text('[workspace]\nmembers=["core"]\n', encoding='utf-8')
            sync.synchronize(root)
            self.assertIn('[workspace]',p.read_text(encoding='utf-8'))
            self.assertFalse(sync.synchronize(root)['changed'])
            original=p.read_text(encoding='utf-8');(root/'.godot').mkdir();crate.rename(root/'.godot/removed')
            result=sync.unlink_removed(root,'res://core')
            self.assertEqual(result['original'],original);self.assertNotIn('"logic" =',p.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            root,p=self.fixture(directory)
            p.write_text(p.read_text(encoding='utf-8')+'alias={package="logic",path="../../../core"}\n', encoding='utf-8')
            before=p.read_bytes()
            with self.assertRaisesRegex(ValueError,'user-owned'):sync.unlink_removed(root,'res://core')
            self.assertEqual(before,p.read_bytes())

    def test_inventory_ignores_outputs_and_pure_crate_source(self):
        with tempfile.TemporaryDirectory() as directory:
            project,manifest=self.fixture(directory);root=manifest.parent
            script=project/'adapter.rs';script.write_text('// godot-rust-script\nstruct Script;\n', encoding='utf-8')
            inventory=prepare(root);stamp=inventory.stat().st_mtime_ns
            (root/'staged').mkdir();(root/'staged/library.so').write_bytes(b'not an input')
            (project/'pure.rs').write_text('pub struct Core;\n', encoding='utf-8')
            self.assertEqual(prepare(root).stat().st_mtime_ns,stamp)
            Path(str(script)+'.uid').write_text('uid://abc', encoding='utf-8')
            prepare(root);self.assertEqual(json.loads(inventory.read_text(encoding='utf-8'))[0]['uid'],'uid://abc')
            script.unlink();prepare(root);self.assertEqual(json.loads(inventory.read_text(encoding='utf-8')),[])

    def test_inventory_preserves_markers_split_across_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            project, manifest = self.fixture(directory)
            included = {
                'attached.rs': b' ' * 34 + b'// godot-rust-script' + b'\t' * 24 + b'\r\nstruct Script;\n',
                'packed.tscn': b'x' * 35 + b'type="RustScript"\n' + b'x' * 100,
                'packed.tres': b'type="RustScript"',
            }
            ignored = {
                'pure.rs': b'\n// godot-rust-script\n',
                'wrong_marker.rs': b'// godot-rust-script extra\n',
                'unrelated.tscn': b'x' * 150,
            }
            for name, data in (included | ignored).items():
                (project / name).write_bytes(data)
            with patch('script_inputs.CHUNK_SIZE', 37):
                inventory = prepare(manifest.parent)
            rows = json.loads(inventory.read_text(encoding='utf-8'))
            self.assertEqual(
                {row['path']: row['sha256'] for row in rows},
                {name: hashlib.sha256(data).hexdigest() for name, data in included.items()},
            )

if __name__=='__main__':unittest.main()
