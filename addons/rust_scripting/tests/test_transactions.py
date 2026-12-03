"""Failure injection and abrupt-process-death tests for native/install transactions."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ADDON=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ADDON/'rust'),str(ADDON)]
import library_transaction as tx
import upgrade_installation as upgrade

class Transactions(unittest.TestCase):
    def fixture(self, temp):
        root=Path(temp)/'addons/rust_scripting/rust';dest=root/'staged/debug/library.so'
        dest.parent.mkdir(parents=True);dest.write_bytes(b'previous-good')
        (root.parent/'rust_scripting.gdextension').write_text('old descriptor', encoding='utf-8')
        (dest.parent/'.plugin-version').write_text('old-version\n', encoding='utf-8')
        versions=dest.parent/'.versions';versions.mkdir();key=tx.digest(dest)
        (versions/(key+'.so')).write_bytes(dest.read_bytes());(versions/'history.json').write_text(json.dumps([key]), encoding='utf-8')
        candidate=Path(temp)/'candidate.so';candidate.write_bytes(b'new-candidate')
        return root,dest,candidate

    def check_old(self, root, dest, descriptor=True):
        self.assertEqual(dest.read_bytes(),b'previous-good')
        self.assertEqual((dest.parent/'.plugin-version').read_text(encoding='utf-8'),'old-version\n')
        if descriptor:self.assertEqual((root.parent/'rust_scripting.gdextension').read_text(encoding='utf-8'),'old descriptor')
        else:self.assertFalse((root.parent/'rust_scripting.gdextension').exists())
        self.assertEqual(json.loads((dest.parent/'.versions/history.json').read_text(encoding='utf-8')),[tx.digest(dest)])

    def test_candidate_failure_preserves_every_active_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,candidate=self.fixture(temp)
            with patch.object(tx,'probe',side_effect=RuntimeError('rejected candidate')):
                with self.assertRaisesRegex(RuntimeError,'rejected'):
                    tx.promote(root,candidate,dest,godot='isolated-godot',version='new-version')
            self.check_old(root,dest)
            self.assertFalse((root/'staged/.transaction.json').exists())

    def test_each_metadata_failure_rolls_back_binary_and_history(self):
        for filename in ('.plugin-version','rust_scripting.gdextension','history.json'):
            with self.subTest(filename=filename),tempfile.TemporaryDirectory() as temp:
                root,dest,candidate=self.fixture(temp);original=tx.atomic_bytes;failed=False
                if filename=='rust_scripting.gdextension':
                    (root.parent/filename).unlink();(root.parent/(filename+'.template')).write_text('new descriptor', encoding='utf-8')
                def fail_once(path,data):
                    nonlocal failed
                    if path.name==filename and not failed:failed=True;raise OSError('injected write failure')
                    return original(path,data)
                with patch.object(tx,'atomic_bytes',side_effect=fail_once):
                    with self.assertRaises(OSError):tx.promote(root,candidate,dest,version='new-version',activate=True)
                self.assertTrue(failed);self.check_old(root,dest,filename!='rust_scripting.gdextension')
                self.assertFalse((root/'staged/.transaction.json').exists())

    def test_abrupt_death_after_promotion_recovers_on_next_process(self):
        for boundary in ('library','.plugin-version','history.json'):
            with self.subTest(boundary=boundary),tempfile.TemporaryDirectory() as temp:
                root,dest,candidate=self.fixture(temp)
                code='''import sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import library_transaction as t
root,dest,source=map(Path,sys.argv[2:5]);boundary=sys.argv[5]
copy=t.copy_checked;atomic=t.atomic_bytes
def copied(a,b):
 copy(a,b)
 if boundary=='library' and b==dest:os._exit(77)
def written(p,data):
 atomic(p,data)
 if p.name==boundary:os._exit(77)
t.copy_checked=copied;t.atomic_bytes=written
t.promote(root,source,dest,version='new-version')
'''
                result=subprocess.run([sys.executable,'-c',code,str(ADDON/'rust'),str(root),str(dest),str(candidate),boundary],capture_output=True,text=True)
                self.assertEqual(result.returncode,77,result.stderr)
                tx.recover(root,dest);self.check_old(root,dest)

    def test_failed_recovery_keeps_journal_and_archive_for_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,candidate=self.fixture(temp)
            original=tx.copy_checked
            original_atomic=tx.atomic_bytes
            def fail_active(a,b):
                if b==dest and a.read_bytes()==b'previous-good':raise OSError('rollback destination unavailable')
                return original(a,b)
            def fail_new_stamp(path,data):
                if path.name=='.plugin-version' and data==b'new\n':raise OSError('injected stamp failure')
                return original_atomic(path,data)
            with patch.object(tx,'copy_checked',side_effect=fail_active),patch.object(tx,'atomic_bytes',side_effect=fail_new_stamp):
                with self.assertRaises(OSError):tx.promote(root,candidate,dest,version='new')
            self.assertTrue((root/'staged/.transaction.json').is_file())
            tx.recover(root,dest);self.check_old(root,dest)

    def test_unchanged_stage_does_not_write_history_or_replace_library(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,_=self.fixture(temp)
            before=[p.stat().st_mtime_ns for p in (dest,dest.parent/'.versions/history.json')]
            tx.promote(root,dest,dest,version='old-version')
            self.assertEqual(before,[p.stat().st_mtime_ns for p in (dest,dest.parent/'.versions/history.json')])

    def test_existing_descriptor_bytes_are_preserved_during_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,candidate=self.fixture(temp)
            path=root.parent/'rust_scripting.gdextension';data=b'# custom comment\r\nold descriptor\r\n';path.write_bytes(data)
            tx.promote(root,candidate,dest,version='new-version',activate=True)
            self.assertEqual(path.read_bytes(),data)

    def test_source_commit_process_death_restores_old_installation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);old=root/'addons/rust_scripting';old.mkdir(parents=True)
            (old/'user.rs').write_text('original user content', encoding='utf-8')
            token='b'*32;pending=root/'addons'/('.rust_scripting.installing-'+token);pending.mkdir()
            (pending/'user.rs').write_text('candidate content', encoding='utf-8')
            code='''import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import upgrade_installation as u
root=Path(sys.argv[2]);token=sys.argv[3];pending=root/'addons'/('.rust_scripting.installing-'+token)
rename=Path.rename
def interrupted(self,target):
 result=rename(self,target)
 if self==pending:os._exit(78)
 return result
Path.rename=interrupted
u.commit(root,pending,token,None)
'''
            result=subprocess.run([sys.executable,'-c',code,str(ADDON),str(root),token],capture_output=True,text=True)
            self.assertEqual(result.returncode,78,result.stderr)
            upgrade.recover(root)
            self.assertEqual((old/'user.rs').read_text(encoding='utf-8'),'original user content')
            self.assertFalse((root/'.godot/rust_scripting/install-transaction.json').exists())

    def test_prepare_preserves_user_files_and_exact_cargo_text(self):
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);vendor=root/'vendor';(vendor/'rust').mkdir(parents=True)
            (vendor/'plugin.cfg').write_text('new plugin', encoding='utf-8')
            (vendor/'rust/Cargo.toml').write_text('[dependencies]\ngodot="=0.5.5"\n', encoding='utf-8')
            upgrade.make_receipt(vendor)
            old=root/'old';shutil.copytree(vendor,old)
            text=(old/'rust/Cargo.toml').read_text(encoding='utf-8')+'# user dependency\nlocal_core={path="../../../core"}\n'
            (old/'rust/Cargo.toml').write_text(text, encoding='utf-8');(old/'user.rs').write_text('user code', encoding='utf-8')
            pending=root/'pending';expected=upgrade.prepare(old,vendor,pending,lambda d,n:set(),None)
            self.assertEqual((pending/'rust/Cargo.toml').read_text(encoding='utf-8'),text)
            self.assertEqual((pending/'user.rs').read_text(encoding='utf-8'),'user code')
            self.assertIn('user.rs',expected)
            (old/'plugin.cfg').write_text('user changed managed file', encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError,'modified'):upgrade.prepare(old,vendor,root/'rejected',lambda d,n:set(),None)

    def test_source_restore_failure_retains_backup_and_journal(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);token='c'*32;addons=root/'addons'
            dest=addons/'rust_scripting';dest.mkdir(parents=True)
            (dest/upgrade.GENERATION).write_text(token, encoding='utf-8');(dest/'user.rs').write_text('new', encoding='utf-8')
            backup=addons/('.rust_scripting.previous-'+token);backup.mkdir();(backup/'user.rs').write_text('old', encoding='utf-8')
            journal=root/'.godot/rust_scripting/install-transaction.json'
            upgrade.atomic(journal,{'format':1,'token':token,'had_previous':True,'committed':False})
            rename=Path.rename
            def blocked(path,target):
                if path==backup:raise OSError('rollback filesystem unavailable')
                return rename(path,target)
            with patch.object(Path,'rename',blocked):
                with self.assertRaises(OSError):upgrade.recover(root)
            self.assertEqual((backup/'user.rs').read_text(encoding='utf-8'),'old');self.assertTrue(journal.exists())
            upgrade.recover(root);self.assertEqual((dest/'user.rs').read_text(encoding='utf-8'),'old');self.assertFalse(journal.exists())

    def test_legacy_baseline_and_changed_vendor_cargo_requirements(self):
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);baseline=root/'baseline';(baseline/'rust').mkdir(parents=True)
            (baseline/'plugin.cfg').write_text('old plugin', encoding='utf-8')
            (baseline/'rust/Cargo.toml').write_text('[dependencies]\ngodot="=0.5.5"\n', encoding='utf-8')
            old=root/'old';shutil.copytree(baseline,old)
            vendor=root/'vendor';shutil.copytree(baseline,vendor);upgrade.make_receipt(vendor)
            with self.assertRaisesRegex(RuntimeError,'baseline'):upgrade.prepare(old,vendor,root/'no-baseline',lambda d,n:set(),None)
            upgrade.prepare(old,vendor,root/'accepted',lambda d,n:set(),baseline)
            manifest=vendor/'rust/Cargo.toml';manifest.write_text(manifest.read_text(encoding='utf-8').replace('0.5.5','0.5.6'), encoding='utf-8');upgrade.make_receipt(vendor)
            with self.assertRaisesRegex(RuntimeError,'Upstream Cargo.toml changed'):upgrade.prepare(old,vendor,root/'rejected',lambda d,n:set(),baseline)
            self.assertEqual((old/'rust/Cargo.toml').read_text(encoding='utf-8'),(baseline/'rust/Cargo.toml').read_text(encoding='utf-8'))

if __name__=='__main__':unittest.main()
