import difflib, hashlib, io, json, sys, tarfile, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import custom_engine as engine

def sha(data):return hashlib.sha256(data).hexdigest()

class CustomEngine(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
 def spec(self,unsafe=False):
  cache=self.root/'cache';cache.mkdir();folder=self.root/'spec';folder.mkdir()
  before=b'original\n';after=b'patched\n';archive=cache/'godot-source.tar.gz'
  with tarfile.open(archive,'w:gz') as package:
   info=tarfile.TarInfo('../escaped' if unsafe else 'root/core/test.cpp');info.size=len(before);package.addfile(info,io.BytesIO(before))
  text=''.join(difflib.unified_diff(before.decode().splitlines(True),after.decode().splitlines(True),fromfile='a/core/test.cpp',tofile='b/core/test.cpp'))
  (folder/'change.patch').write_text(text, encoding='utf-8')
  spec={'source_url':'unused','source_sha256':engine.digest(archive),'patch':'change.patch','patch_sha256':sha(text.encode()),'files':{'core/test.cpp':{'before_sha256':sha(before),'after_sha256':sha(after)}}}
  return cache,folder,spec
 def test_cached_hash_mismatch_never_uses_network_or_overwrites(self):
  p=self.root/'archive';p.write_bytes(b'user bytes')
  with patch.object(engine.urllib.request,'urlopen') as network:
   with self.assertRaisesRegex(RuntimeError,'hash mismatch'):engine.fetch('unused',p,'0'*64)
   network.assert_not_called()
  self.assertEqual(p.read_bytes(),b'user bytes')
 def test_bad_download_never_publishes_archive(self):
  p=self.root/'archive'
  with patch.object(engine.urllib.request,'urlopen',return_value=io.BytesIO(b'wrong')):
   with self.assertRaisesRegex(RuntimeError,'hash mismatch'):engine.fetch('unused',p,sha(b'expected'))
  self.assertFalse(p.exists());self.assertEqual(p.with_suffix('.partial').read_bytes(),b'wrong')
 def test_pinned_patch_is_idempotent_and_local_edits_are_preserved(self):
  cache,folder,spec=self.spec()
  with patch.object(engine,'SPEC',folder):
   source=engine.source_tree(cache,spec);path=source/'core/test.cpp';self.assertEqual(path.read_text(encoding='utf-8'),'patched\n')
   stamp=path.stat().st_mtime_ns;engine.source_tree(cache,spec);self.assertEqual(path.stat().st_mtime_ns,stamp)
   path.write_text('user edit\n', encoding='utf-8')
   with self.assertRaisesRegex(RuntimeError,'preserved'):engine.source_tree(cache,spec)
   self.assertEqual(path.read_text(encoding='utf-8'),'user edit\n')
 def test_unreviewed_patch_is_refused_before_apply(self):
  cache,folder,spec=self.spec();(folder/'change.patch').write_text('tampered', encoding='utf-8')
  with patch.object(engine,'SPEC',folder):
   with self.assertRaisesRegex(RuntimeError,'Patch hash mismatch'):engine.source_tree(cache,spec)
  self.assertEqual((cache/'source/core/test.cpp').read_text(encoding='utf-8'),'original\n')
 def test_edit_outside_patch_targets_is_detected_and_preserved(self):
  cache,folder,spec=self.spec()
  # Add a second pinned file that is not changed by the profile patch.
  archive=cache/'godot-source.tar.gz'
  with tarfile.open(archive,'r:gz') as tar:original=tar.extractfile('root/core/test.cpp').read()
  with tarfile.open(archive,'w:gz') as tar:
   for name,data in [('root/core/test.cpp',original),('root/core/other.cpp',b'upstream')]:
    item=tarfile.TarInfo(name);item.size=len(data);tar.addfile(item,io.BytesIO(data))
  spec['source_sha256']=engine.digest(archive)
  with patch.object(engine,'SPEC',folder):
   source=engine.source_tree(cache,spec);(source/'core/other.cpp').write_text('local change', encoding='utf-8')
   with self.assertRaisesRegex(RuntimeError,'Modified pinned source preserved'):engine.source_tree(cache,spec)
  self.assertEqual((source/'core/other.cpp').read_text(encoding='utf-8'),'local change')
 def test_unsafe_source_archive_cannot_escape_cache(self):
  cache,folder,spec=self.spec(unsafe=True)
  with patch.object(engine,'SPEC',folder):
   with self.assertRaisesRegex(RuntimeError,'Unsafe source archive'):engine.source_tree(cache,spec)
  self.assertFalse((self.root/'escaped').exists());self.assertFalse((cache/'source').exists())
 def test_unsafe_pinned_wheel_cannot_escape_tooling(self):
  cache=self.root/'cache';cache.mkdir();wheel=cache/'scons-test.whl'
  with zipfile.ZipFile(wheel,'w') as package:package.writestr('../escaped.py','bad')
  spec={'scons':{'version':'test','wheel_url':'unused','wheel_sha256':engine.digest(wheel)}}
  with self.assertRaisesRegex(RuntimeError,'Unsafe SCons wheel'):engine.tooling(cache,spec)
  self.assertFalse((cache/'escaped.py').exists())
if __name__=='__main__':unittest.main()
