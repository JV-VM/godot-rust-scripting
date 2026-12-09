"""OS lock contention/death, bounded retention and reproducible staging write faults."""
from pathlib import Path
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'rust'),str(Path(__file__).resolve().parent)]
import library_transaction as tx
from build_editor import cargo_with_network
import test_transactions

class BuildOwnership(unittest.TestCase):
    fixture=test_transactions.Transactions.fixture
    check_old=test_transactions.Transactions.check_old
    def test_lock_is_exclusive_and_recovers_after_owner_death(self):
        with tempfile.TemporaryDirectory() as temp:
            marker=Path(temp)/'owner';lock=Path(temp)/'lock'
            source='import sys,time;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from build_editor import file_lock\nwith file_lock(Path(sys.argv[2])):\n Path(sys.argv[3]).write_text("owned");time.sleep(float(sys.argv[4]))\n'
            helper=str(Path(__file__).resolve().parents[1]/'rust')
            a=subprocess.Popen([sys.executable,'-c',source,helper,str(lock),str(marker),'30'],stdout=subprocess.DEVNULL)
            b=None
            try:
                deadline=time.monotonic()+5
                while not marker.exists() and time.monotonic()<deadline:time.sleep(.01)
                self.assertTrue(marker.exists())
                second=Path(temp)/'second'
                b=subprocess.Popen([sys.executable,'-c',source,helper,str(lock),str(second),'0'],stdout=subprocess.DEVNULL)
                time.sleep(.1);self.assertFalse(second.exists())
                a.kill();a.wait(timeout=5);b.wait(timeout=5)
                self.assertEqual(b.returncode,0);self.assertTrue(second.exists())
            finally:
                for process in (a,b):
                    if process and process.poll() is None:process.kill();process.wait()
    def test_seeded_disk_full_failure_never_loses_active_version(self):
        seed=6060801;rng=random.Random(seed)
        for iteration in range(24):
            with self.subTest(seed=seed,iteration=iteration),tempfile.TemporaryDirectory() as temp:
                root,dest,candidate=self.fixture(temp)
                original=tx.atomic_bytes;at=rng.choice(['.plugin-version','history.json']);fired=False
                def write(path,data):
                    nonlocal fired
                    if path.name==at and not fired:fired=True;raise OSError(28,'injected ENOSPC')
                    return original(path,data)
                with patch.object(tx,'atomic_bytes',side_effect=write):
                    with self.assertRaises(OSError):tx.promote(root,candidate,dest,version='new')
                self.check_old(root,dest)
    def test_network_policy_retries_only_cache_misses(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);script=root/'cargo.py';log=root/'calls'
            script.write_text('import os,sys\nfrom pathlib import Path\np=Path(os.environ["CALLS"])\nwith p.open("a") as f:f.write(" ".join(sys.argv)+"\\n")\nif "--offline" in sys.argv:\n print(os.environ.get("FAILURE","no matching package named cache_missing"));sys.exit(101)\n', encoding='utf-8')
            for policy,expected,count in [('offline',101,1),('auto',0,2),('online',0,1)]:
                log.unlink(missing_ok=True)
                env={**os.environ,'RUST_SCRIPTING_NETWORK':policy,'CALLS':str(log)}
                self.assertEqual(cargo_with_network([sys.executable,str(script)],env),expected)
                self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()),count)
            log.unlink()
            self.assertEqual(cargo_with_network([sys.executable,str(script)],{**env,'RUST_SCRIPTING_NETWORK':'auto','FAILURE':'linker cc not found'}),101)
            self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()),1)

    def test_rejected_candidates_do_not_accumulate_or_replace_rollback_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,candidate=self.fixture(temp)
            versions=dest.parent/'.versions';old=tx.digest(dest)
            (versions/(old+'.json')).write_text('{"plugin_version":"old-version"}', encoding='utf-8')
            for iteration in range(12):
                candidate.write_bytes(f'rejected-{iteration}'.encode())
                with patch.object(tx,'probe',side_effect=RuntimeError('rejected candidate')):
                    with self.assertRaisesRegex(RuntimeError,'rejected'):tx.promote(root,candidate,dest,godot='probe',version='new-version')
                self.check_old(root,dest)
                self.assertEqual(len(list(versions.glob('*.so'))),1)
                self.assertEqual((versions/(old+'.json')).read_text(encoding='utf-8'),'{"plugin_version":"old-version"}')
            # A killed probe can leave an orphan; the next promotion removes it.
            orphan=versions/('f'*64+'.so');orphan.write_bytes(b'orphan after killed validation')
            tx.promote(root,candidate,dest,version='new-version')
            self.assertFalse(orphan.exists())

    def test_same_binary_metadata_is_restored_when_stamp_commit_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root,dest,_=self.fixture(temp);versions=dest.parent/'.versions';key=tx.digest(dest)
            metadata=versions/(key+'.json');original='{"plugin_version":"old-version"}'
            metadata.write_text(original, encoding='utf-8');atomic=tx.atomic_bytes;fired=False
            def fail_once(path,data):
                nonlocal fired
                if path.name=='.plugin-version' and not fired:fired=True;raise OSError(28,'ENOSPC during version stamp')
                return atomic(path,data)
            with patch.object(tx,'atomic_bytes',side_effect=fail_once):
                with self.assertRaises(OSError):tx.promote(root,dest,dest,version='new-version')
            self.assertEqual(metadata.read_text(encoding='utf-8'),original);self.check_old(root,dest)

    def test_promotion_without_override_keeps_stamp_and_archive_versions_consistent(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            root,dest,candidate=self.fixture(temp)
            tx.promote(root,candidate,dest)
            self.assertEqual((dest.parent/'.plugin-version').read_text(encoding='utf-8'),'old-version\n')
            info=dest.parent/'.versions'/(tx.digest(dest)+'.json')
            self.assertEqual(json.loads(info.read_text(encoding='utf-8'))['plugin_version'],'old-version')

    def test_retention_protects_current_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'RUST_SCRIPTING_RETAIN_BUILDS':'2'}):
            root,dest,candidate=self.fixture(temp)
            for version in range(5):
                candidate.write_bytes(f'candidate-{version}'.encode());tx.promote(root,candidate,dest,version='same')
            versions=dest.parent/'.versions'
            import json
            history=json.loads((versions/'history.json').read_text(encoding='utf-8'))
            self.assertEqual(len(history),2);self.assertEqual(len(list(versions.glob('*.so'))),2)
            self.assertTrue(all((versions/(key+'.so')).is_file() for key in history))
            self.assertEqual(tx.digest(dest),history[-1])
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'RUST_SCRIPTING_RETAIN_BUILDS':'1'}):
            root,dest,candidate=self.fixture(temp)
            with self.assertRaises(ValueError):tx.promote(root,candidate,dest)
            self.check_old(root,dest)

if __name__=='__main__':unittest.main()
