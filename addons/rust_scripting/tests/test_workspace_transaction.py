import copy,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import workspace_transaction as transaction

class WorkspaceTransaction(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  (self.root/'a.rs').write_text('pub fn a() {}\n', encoding='utf-8');(self.root/'keep.txt').write_text('user data', encoding='utf-8')
  self.plan={'before':{'res://a.rs':'pub fn a() {}\n','res://b.rs':None},'after':{'res://a.rs':None,'res://b.rs':'pub fn b() {}\n'}}
 def test_move_edit_undo_redo_and_guard_later_user_edits(self):
  identity=transaction.apply(self.root,self.plan)
  self.assertFalse((self.root/'a.rs').exists());self.assertEqual((self.root/'b.rs').read_text(encoding='utf-8'),'pub fn b() {}\n')
  transaction.change(self.root,identity,'before');self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),'pub fn a() {}\n');self.assertFalse((self.root/'b.rs').exists())
  transaction.change(self.root,identity,'after');(self.root/'b.rs').write_text('new user edit', encoding='utf-8')
  with self.assertRaises(RuntimeError):transaction.change(self.root,identity,'before')
  self.assertEqual((self.root/'b.rs').read_text(encoding='utf-8'),'new user edit');self.assertEqual((self.root/'keep.txt').read_text(encoding='utf-8'),'user data')
 def test_write_failure_restores_all_original_files(self):
  original=transaction.publish_file;calls=0
  def fail_second(path,source,mode):
   nonlocal calls
   calls+=1
   if calls==2:raise OSError('injected disk failure')
   return original(path,source,mode)
  with patch.object(transaction,'publish_file',side_effect=fail_second):
   with self.assertRaises(OSError):transaction.apply(self.root,self.plan)
  self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),'pub fn a() {}\n');self.assertFalse((self.root/'b.rs').exists())
 def test_interrupted_commit_recovers_without_overwriting_foreign_edits(self):
  identity=transaction.apply(self.root,self.plan);journal=transaction.storage(self.root)/(identity+'.json')
  record=transaction.load(self.root,journal);record.update(state='applying',rollback_to='before');transaction.save(journal,record)
  self.assertEqual(transaction.recover(self.root),[identity]);self.assertTrue((self.root/'a.rs').exists())
  transaction.change(self.root,identity,'after');record.update(state='applying',rollback_to='before');transaction.save(journal,record)
  (self.root/'b.rs').write_text('external edit', encoding='utf-8')
  with self.assertRaises(RuntimeError):transaction.recover(self.root)
  self.assertEqual((self.root/'b.rs').read_text(encoding='utf-8'),'external edit');self.assertTrue(journal.exists())
 def test_rejects_traversal_symlinks_generated_files_stale_source_and_script_removal(self):
  for path in ['res://../bad.rs','res://.godot/a.rs','res://target/a.rs','res://addons/rust_scripting/a.rs','res://new/folder.rs']:
   with self.assertRaises(ValueError):transaction.target(self.root,path)
  (self.root/'alias.rs').symlink_to(self.root/'a.rs')
  with self.assertRaises(ValueError):transaction.target(self.root,'res://alias.rs')
  bad=copy.deepcopy(self.plan);bad['before']['res://a.rs']='stale'
  with self.assertRaises(RuntimeError):transaction.apply(self.root,bad)
  marked='// godot-rust-script\npub struct Script;\n';(self.root/'a.rs').write_text(marked, encoding='utf-8')
  bad['before']['res://a.rs']=marked
  with self.assertRaises(ValueError):transaction.apply(self.root,bad)
  self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),marked)
 def test_bad_journal_integrity_blocks_recovery(self):
  identity=transaction.apply(self.root,self.plan);path=transaction.storage(self.root)/(identity+'.json')
  record=json.loads(path.read_text(encoding='utf-8'));record['state']='applying';record['plan']['before']['res://a.rs']='tampered';path.write_text(json.dumps(record), encoding='utf-8')
  with self.assertRaises(ValueError):transaction.recover(self.root)
  self.assertEqual((self.root/'b.rs').read_text(encoding='utf-8'),'pub fn b() {}\n')
 def test_recovery_does_not_rewrite_unchanged_or_locked_targets(self):
  identity=transaction.apply(self.root,self.plan);path=transaction.storage(self.root)/(identity+'.json')
  record=transaction.load(self.root,path);record.update(state='applying',rollback_to='after');transaction.save(path,record)
  with patch.object(transaction,'publish_file',side_effect=OSError('locked unchanged source')) as publish:
   self.assertEqual(transaction.recover(self.root),[identity])
   publish.assert_not_called()
 def test_completed_history_does_not_block_build_after_later_folder_moves(self):
  (self.root/'module').mkdir();(self.root/'module/a.rs').write_text('old', encoding='utf-8')
  transaction.apply(self.root,{'before':{'res://module/a.rs':'old'},'after':{'res://module/a.rs':'new'}})
  (self.root/'module').rename(self.root/'moved')
  self.assertEqual(transaction.recover(self.root),[])
  self.assertEqual((self.root/'moved/a.rs').read_text(encoding='utf-8'),'new')

if __name__=='__main__':unittest.main()
