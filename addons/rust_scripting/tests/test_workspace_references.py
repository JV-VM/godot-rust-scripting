import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
from workspace_references import rewrite_script,rust_parent,script_references,rewrite_autoloads,validate_settings_delta
class References(unittest.TestCase):
 def test_only_literal_load_references_change(self):
  data=b'# preload("res://a.rs")\nvar label="res://a.rs"\nvar x=preload( # comment\n "res://a.rs")\nvar y=ResourceLoader.load("res://a.rs")\n'
  after=rewrite_script(data,'res://owner.gd',{'res://a.rs':'res://new.rs'})
  self.assertIn(b'# preload("res://a.rs")',after);self.assertIn(b'label="res://a.rs"',after);self.assertEqual(after.count(b'res://new.rs'),2)
  self.assertEqual(script_references(after,'res://owner.gd'),{'res://new.rs'})
 def test_relative_paths_and_unicode_are_preserved(self):
  data='extends "../a.rs"\nvar label="ação 🚀"\n'.encode();after=rewrite_script(data,'res://folder/owner.gd',{'res://a.rs':'res://elsewhere.rs'})
  self.assertIn(b'extends "res://elsewhere.rs"',after);self.assertIn('ação 🚀'.encode(),after)
 def test_shader_include_scanner_ignores_line_and_multiline_comments(self):
  data=b'/*\n#include "res://a.rs"\n*/\n// #include "res://a.rs"\n#include "res://a.rs" // keep\n'
  after=rewrite_script(data,'res://owner.gdshader',{'res://a.rs':'res://b.rs'})
  self.assertEqual(after.count(b'res://b.rs'),1);self.assertEqual(after.count(b'res://a.rs'),2)
  self.assertEqual(script_references(after,'res://owner.gdshader'),{'res://b.rs'})
 def test_rust_parent_directive_does_not_rewrite_ordinary_comments(self):
  data=b'// godot-rust-script\n// godot-rust-extends: res://a.rs\n// res://a.rs\n';after=rust_parent(data,'res://child.rs',{'res://a.rs':'res://b.rs'})
  self.assertIn(b'extends: res://b.rs',after);self.assertTrue(after.endswith(b'// res://a.rs\n'))
 def test_autoload_edits_preserve_unrelated_bytes_and_comments(self):
  before=b'; engine settings\nconfig_version=5\n[application]\nname="untouched"\n[autoload]\nRoot="*res://a.rs" ; keep\nOther="res://other.gd"\n[rendering]\nmethod="gl_compatibility"\n'
  changes={'Root':{'before':'*res://a.rs','after':'*res://b.rs'}};after=rewrite_autoloads(before,changes)
  self.assertEqual(after,before.replace(b'*res://a.rs',b'*res://b.rs'));validate_settings_delta(before,after,changes)
  deleted=rewrite_autoloads(before,{'Root':{'before':'*res://a.rs','after':None}});self.assertNotIn(b'Root=',deleted);self.assertIn(b'Other="res://other.gd"',deleted)
 def test_autoload_header_inside_string_is_not_a_section(self):
  source=b'[application]\ndescription="text\n[autoload]\nFake=\\"x\\""\n[autoload]\nRoot="*res://a.rs"\n'
  after=rewrite_autoloads(source,{'Root':{'before':'*res://a.rs','after':'*res://b.rs'}})
  self.assertIn(b'Fake=\\"x\\"',after);self.assertIn(b'Root="*res://b.rs"',after)
 def test_stale_and_unrelated_settings_rewrites_are_rejected(self):
  before=b'[autoload]\nRoot="*res://a.rs"\n';changes={'Root':{'before':'wrong','after':'new'}}
  with self.assertRaises(RuntimeError):rewrite_autoloads(before,changes)
  with self.assertRaises(ValueError):validate_settings_delta(before,b'[application]\nname="tampered"\n',{})
if __name__=='__main__':unittest.main()
