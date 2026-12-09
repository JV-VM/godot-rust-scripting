import hashlib,importlib.util,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'));sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
from upgrade_installation import make_receipt,canonical_receipt
from package_rust_plugin import canonicalize_vendor_text,write_zip
from library_transaction import windows_descriptor,retain_symbols,prune_archives
from lldb_session import symbol_search_paths

class PackageIdentity(unittest.TestCase):
 def test_crlf_checkout_and_lf_checkout_produce_identical_archive(self):
  with tempfile.TemporaryDirectory() as tmp:
   roots=[]
   for index,newline in enumerate([b'\n',b'\r\n']):
    root=Path(tmp)/str(index);(root/'rust').mkdir(parents=True)
    (root/'rust/Cargo.toml').write_bytes(newline.join([b'[package]',b'name="example"',b'version="0.1.0"',b'']))
    (root/'plugin.cfg').write_bytes(newline.join([b'[plugin]',b'name="Example"',b'']))
    (root/'plugin.gd.uid').write_bytes(b'uid://abcd'+newline)
    (root/'rust/.gdignore').write_bytes(newline)
    (root/'tests').mkdir()
    (root/'tests/native_cpp_contract_client.cpp').write_bytes(b'int main() { return 0; }'+newline)
    canonicalize_vendor_text(root);r=make_receipt(root);self.assertIn('rust/Cargo.toml',r['files'])
    self.assertIn('tests/native_cpp_contract_client.cpp',r['files'])
    output=Path(tmp)/(str(index)+'.zip');write_zip(root,output,include_root_installer=False);roots.append(output.read_bytes())
   self.assertEqual(roots[0],roots[1])
 def test_legacy_windows_receipt_paths_are_normalized_safely(self):
  self.assertEqual(canonical_receipt({'files':{'rust\\Cargo.toml':'sha'}})['files'],{'rust/Cargo.toml':'sha'})
  for keys in [{'..\\other':'a'},{'C:\\other':'a'},{'rust\\lib.rs':'a','rust/lib.rs':'b'}]:
   with self.assertRaises(RuntimeError):canonical_receipt({'files':keys})
 def test_pdb_retention_matches_generation_rejects_mutation_and_protects_current(self):
  with tempfile.TemporaryDirectory() as tmp:
   project=Path(tmp);source=project/'compile/godot_rust_scripting.dll';source.parent.mkdir();source.write_bytes(b'PE generation')
   pdb=source.with_suffix('.pdb');pdb.write_bytes(b'PDB generation');key=hashlib.sha256(source.read_bytes()).hexdigest()
   native=project/'addons/rust_scripting/rust/staged/debug/godot_rust_scripting.dll';native.parent.mkdir(parents=True);native.write_bytes(source.read_bytes());versions=native.parent/'.versions'
   retain_symbols(source,versions,key);folder=versions/'symbols'/key
   self.assertEqual(symbol_search_paths(project),[folder])
   pdb.write_bytes(b'conflicting PDB')
   with self.assertRaisesRegex(RuntimeError,'Conflicting'):retain_symbols(source,versions,key)
   self.assertEqual((folder/pdb.name).read_bytes(),b'PDB generation')
   orphan=versions/'symbols'/('0'*64);orphan.mkdir();(orphan/'symbols.pdb').write_bytes(b'orphan')
   unmanaged=versions/'symbols'/'notes';unmanaged.mkdir();prune_archives(versions,'.dll',{key})
   self.assertTrue(folder.exists());self.assertFalse(orphan.exists());self.assertTrue(unmanaged.exists())
   (folder/pdb.name).write_bytes(b'mutated')
   with self.assertRaisesRegex(ValueError,'changed'):symbol_search_paths(project)
 def test_windows_descriptor_uses_hash_but_preserves_unmanaged_entries(self):
  key='a'*64;prefix='res://addons/rust_scripting/rust/staged/debug/'
  source='[libraries]\r\nwindows.debug.x86_64 = "'+prefix+'godot_rust_scripting.dll" # preserved\r\nwindows.release.x86_64 = "res://custom.dll"\r\n'
  value=windows_descriptor(source,Path('godot_rust_scripting.dll'),key)
  self.assertIn(prefix+'.versions/'+key+'.dll',value);self.assertIn(' # preserved\r\n',value);self.assertIn('"res://custom.dll"',value)
  self.assertEqual(windows_descriptor(value,Path('godot_rust_scripting.dll'),'b'*64),value.replace(key,'b'*64))
if __name__=='__main__':unittest.main()
