from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import export_transaction as tx
from export_game import bundle_tree,target_presets

class ExportPublication(unittest.TestCase):
    def test_utf8_preset_name_is_compared_as_a_decoded_godot_string(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'export_presets.cfg').write_text('[preset.0]\nname="Distribuição"\nplatform="Linux"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n',encoding='utf-8')
            self.assertEqual(target_presets(root,'Distribuição','linux','x86_64'),['x86_64'])
    def fixture(self,temp):
        root=Path(temp);output=root/'game';stage=root/'.rust-export-test';payload=stage/'payload';payload.mkdir(parents=True)
        for name in ['game','game.pck','addons/native.so']:
            target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'previous-'+name.encode())
            new=payload/name;new.parent.mkdir(parents=True,exist_ok=True);new.write_bytes(b'new-'+name.encode())
        return root,output,stage,payload
    def test_every_partial_publish_failure_restores_previous_files(self):
        for failed in ['game','game.pck','native.so']:
            with tempfile.TemporaryDirectory() as temp:
                root,output,stage,payload=self.fixture(temp);replace=os.replace;fired=False
                def fail(source,target):
                    nonlocal fired
                    if Path(source).is_relative_to(payload) and Path(target).name==failed and not fired:fired=True;raise OSError(28,'ENOSPC')
                    return replace(source,target)
                with patch.object(tx.os,'replace',side_effect=fail):
                    with self.assertRaises(OSError):tx.publish(payload,stage,output)
                for name in ['game','game.pck','addons/native.so']:self.assertEqual((root/name).read_bytes(),b'previous-'+name.encode())
                self.assertFalse((stage/'publication.json').exists())
    def test_killed_publisher_is_recovered_by_next_invocation(self):
        with tempfile.TemporaryDirectory() as temp:
            root,output,stage,payload=self.fixture(temp)
            code='''import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import export_transaction as tx
stage=Path(sys.argv[2]);payload=stage/'payload';output=Path(sys.argv[3]);replace=os.replace
def killed(a,b):
 replace(a,b)
 if Path(a).is_relative_to(payload):os._exit(77)
tx.os.replace=killed;tx.publish(payload,stage,output)
'''
            result=subprocess.run([sys.executable,'-c',code,str(Path(__file__).resolve().parents[1]/'tools'),str(stage),str(output)])
            self.assertEqual(result.returncode,77);tx.recover(output)
            for name in ['game','game.pck','addons/native.so']:self.assertEqual((root/name).read_bytes(),b'previous-'+name.encode())
    @unittest.skipIf(os.name=='nt','symlinks require Windows privileges')
    def test_publication_resolves_an_alias_for_the_output_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            actual=root/'actual';actual.mkdir()
            alias=root/'alias';alias.symlink_to(actual,target_is_directory=True)
            _,output,stage,payload=self.fixture(alias)
            replace=os.replace
            def fail(source,target):
                if Path(source).is_relative_to(payload) and Path(target).name=='game.pck':
                    raise OSError(28,'ENOSPC')
                return replace(source,target)
            with patch.object(tx.os,'replace',side_effect=fail):
                with self.assertRaises(OSError):
                    tx.publish(payload,stage,output)
            self.assertEqual((actual/'addons/native.so').read_bytes(),b'previous-addons/native.so')
            self.assertEqual((actual/'game.pck').read_bytes(),b'previous-game.pck')
            self.assertFalse((stage/'publication.json').exists())
            outside=root/'outside';outside.mkdir()
            (actual/'addons').rename(actual/'original-addons')
            (actual/'addons').symlink_to(outside,target_is_directory=True)
            (payload/'addons/native.so').write_bytes(b'new-native.so')
            with self.assertRaisesRegex(ValueError,'symlink escapes publication root'):
                tx.publish(payload,stage,output)
            self.assertFalse((outside/'native.so').exists())
    @unittest.skipIf(os.name=='nt','symlinks require Windows privileges')
    def test_bundle_rejects_external_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);payload=root/'payload';payload.mkdir();(root/'private').write_text('not an artifact', encoding='utf-8')
            (payload/'escape').symlink_to(root/'private')
            with self.assertRaises(ValueError):bundle_tree(payload,root/'bundle.zip')
if __name__=='__main__':unittest.main()
