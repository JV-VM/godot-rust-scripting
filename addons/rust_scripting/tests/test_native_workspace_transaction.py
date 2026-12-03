"""Native publication boundaries: opaque bytes, UIDs, faults and conflict recovery."""
import copy,json,sys,tempfile,unittest,struct,stat,subprocess
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import native_workspace_transaction as native
import workspace_transaction as legacy
SOURCE='// godot-rust-script\n// ação 🚀\n';UID='uid://cabc123\n'
SCENE=b'[gd_scene format=3]\n[ext_resource type="Script" path="res://a.rs" id="1"]\n[node name="Root" type="Node"]\nscript=ExtResource("1")\n'
AFTER=SCENE.replace(b'a.rs',b'longer.rs')
class NativeTransactions(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  (self.root/'a.rs').write_text(SOURCE, encoding='utf-8');(self.root/'a.rs.uid').write_text(UID, encoding='utf-8');(self.root/'level.tscn').write_bytes(SCENE)
  (self.root/'a.rs').chmod(0o640);(self.root/'a.rs.uid').chmod(0o600)
  self.plan={'before':{'res://a.rs':SOURCE,'res://longer.rs':None},'after':{'res://a.rs':None,'res://longer.rs':SOURCE},'moves':{'res://a.rs':'res://longer.rs'},'dependencies':{'res://level.tscn':native.digest(SCENE)},'uids':{'res://a.rs':UID.strip()},'uid_snapshots':{'res://a.rs.uid':UID,'res://longer.rs.uid':None}}
 def apply(self):
  with patch.object(native,'native_stage',return_value={'res://level.tscn':AFTER}):return native.apply(self.root,self.plan,'/engine')
 def original(self):
  self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),SOURCE);self.assertEqual((self.root/'a.rs.uid').read_text(encoding='utf-8'),UID)
  self.assertFalse((self.root/'longer.rs').exists());self.assertFalse((self.root/'longer.rs.uid').exists());self.assertEqual((self.root/'level.tscn').read_bytes(),SCENE)
 def test_move_preserves_uid_permissions_and_exact_undo_redo_bytes(self):
  identity=self.apply();self.assertEqual((self.root/'longer.rs.uid').read_text(encoding='utf-8'),UID)
  self.assertEqual(stat.S_IMODE((self.root/'longer.rs').stat().st_mode),0o640);self.assertEqual(stat.S_IMODE((self.root/'longer.rs.uid').stat().st_mode),0o600)
  self.assertEqual((self.root/'level.tscn').read_bytes(),AFTER)
  native.change(self.root,identity,'before');self.original();native.change(self.root,identity,'after')
  self.assertEqual((self.root/'level.tscn').read_bytes(),AFTER)
 def test_every_publication_failure_restores_sources_uids_and_dependencies(self):
  original=native.publish
  for position in range(1,6):
   calls=0
   def fail(project,name,row,side):
    nonlocal calls
    calls+=1
    if calls==position:raise OSError('simulated disk failure')
    return original(project,name,row,side)
   with patch.object(native,'native_stage',return_value={'res://level.tscn':AFTER}),patch.object(native,'publish',side_effect=fail):
    with self.assertRaises(OSError):native.apply(self.root,self.plan,'/engine')
   self.original()
 def test_mixed_legacy_pure_create_delete_preserves_existing_behavior(self):
  (self.root/'remove.rs').write_text('pure module', encoding='utf-8')
  self.plan['before'].update({'res://remove.rs':'pure module','res://new.rs':None})
  self.plan['after'].update({'res://remove.rs':None,'res://new.rs':'pub fn new() {}'})
  identity=self.apply();self.assertFalse((self.root/'remove.rs').exists());self.assertTrue((self.root/'new.rs').exists())
  native.change(self.root,identity,'before');self.assertEqual((self.root/'remove.rs').read_text(encoding='utf-8'),'pure module');self.assertFalse((self.root/'new.rs').exists())
 def test_staging_failure_leaves_authored_files_and_journals_untouched(self):
  with patch.object(native,'native_stage',side_effect=RuntimeError('native failure')):
   with self.assertRaises(RuntimeError):native.apply(self.root,self.plan,'/engine')
  self.original();self.assertFalse((self.root/'.godot').exists())
 def test_stale_source_uid_destination_or_dependency_refuses_before_stage(self):
  for path,data in [('a.rs',b'foreign source'),('a.rs.uid',b'uid://foreign\n'),('longer.rs.uid',b'uid://foreign\n'),('level.tscn',b'foreign scene')]:
   file=self.root/path;before=file.read_bytes() if file.exists() else None;file.write_bytes(data)
   with patch.object(native,'native_stage') as stage:
    with self.assertRaises((ValueError,RuntimeError)):native.apply(self.root,self.plan,'/engine')
    stage.assert_not_called()
   if before is None:file.unlink()
   else:file.write_bytes(before)
  self.original()
 def test_edits_during_native_staging_are_not_overwritten(self):
  def stage(*_):
   (self.root/'level.tscn').write_bytes(b'external edit');return {'res://level.tscn':AFTER}
  with patch.object(native,'native_stage',side_effect=stage):
   with self.assertRaises(RuntimeError):native.apply(self.root,self.plan,'/engine')
  self.assertEqual((self.root/'level.tscn').read_bytes(),b'external edit');self.assertTrue((self.root/'a.rs').exists())
 def test_undo_refuses_later_dependent_or_uid_edits(self):
  identity=self.apply();(self.root/'level.tscn').write_bytes(b'new work')
  with self.assertRaises(RuntimeError):native.change(self.root,identity,'before')
  self.assertEqual((self.root/'level.tscn').read_bytes(),b'new work');self.assertTrue((self.root/'longer.rs').exists())
 def test_interrupted_journal_is_recovered_by_regular_builder_entry(self):
  identity=self.apply();path,record=native.load(self.root,identity);record.update(state='applying',rollback_to='before');native.save(path,record)
  self.assertEqual(legacy.recover(self.root),['native:'+identity]);self.original()
 def test_recovery_conflict_retains_foreign_changes_and_journal(self):
  identity=self.apply();path,record=native.load(self.root,identity);record.update(state='applying',rollback_to='before');native.save(path,record)
  (self.root/'longer.rs.uid').write_text('uid://foreign', encoding='utf-8')
  with self.assertRaises(RuntimeError):native.recover(self.root)
  self.assertEqual((self.root/'longer.rs.uid').read_text(encoding='utf-8'),'uid://foreign');self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['state'],'recovery-conflict')
 def test_rejects_unsafe_catalog_symlinks_overwrites_and_unsupported_formats(self):
  for value in ['res://../x.rs','res://.godot/x.rs','res://addons/rust_scripting/x.rs','res://target/x.rs']:
   with self.assertRaises(ValueError):native.resource_path(self.root,value,'catalog')
  (self.root/'alias.rs.uid').symlink_to(self.root/'a.rs.uid')
  with self.assertRaises(ValueError):native.resource_path(self.root,'res://alias.rs.uid','uid')
  bad=copy.deepcopy(self.plan);bad['dependencies']={'res://shader.custom':'a'*64}
  with self.assertRaises(ValueError):native.source_plan(self.root,bad)
  bad=copy.deepcopy(self.plan);bad['moves']={'res://a.rs':'res://a.rs'}
  with self.assertRaises(ValueError):native.source_plan(self.root,bad)
 def test_native_fallback_materialization_is_not_accepted(self):
  for header in [b'[gd_scene format=2]\n',b'[gd_resource type="Resource" format=4]\n',b'[gd_resource script_class="format=3" format=2]\n']:
   with self.assertRaises(ValueError):native.guard_format(header,'res://x.tscn','/engine')
  native.guard_format(SCENE,'res://x.tscn','/engine')
  for version in [1,2,3,4,5,7]:
   with self.assertRaises(ValueError):native.guard_format(b'RSRC'+struct.pack('<IIIII',0,0,4,7,version)+b'RSRC','res://x.res','/engine')
 def test_pending_guard_blocks_older_builders_and_disappears_after_recovery(self):
  original=native.publish;calls=0
  def fail_with_incomplete_rollback(project,name,row,side):
   nonlocal calls
   calls+=1
   if calls>=2:raise OSError('persistent disk failure')
   return original(project,name,row,side)
  with patch.object(native,'native_stage',return_value={'res://level.tscn':AFTER}),patch.object(native,'publish',side_effect=fail_with_incomplete_rollback):
   with self.assertRaises(OSError):native.apply(self.root,self.plan,'/engine')
  guards=list(legacy.storage(self.root).glob('native-pending-*.json'));self.assertEqual(len(guards),1)
  # This is the old builder's schema-one validation, without the new recovery.
  with self.assertRaises(ValueError):legacy.load(self.root,guards[0])
  legacy.recover(self.root);self.original();self.assertFalse(guards[0].exists())
 def test_native_path_to_uid_upgrade_uses_the_same_identity(self):
  uids={'res://a.rs':'uid://cabc123','res://longer.rs':'uid://cabc123'};moves={'res://a.rs':'res://longer.rs'}
  old=native.dependency_identity('res://a.rs','res://level.tscn',moves,uids,True)
  new=native.dependency_identity('uid://cabc123::::res://longer.rs','res://level.tscn',moves,uids,False)
  self.assertEqual(old,new)
  foreign=native.dependency_identity('uid://foreign::::res://longer.rs','res://level.tscn',moves,uids,False)
  self.assertNotEqual(old,foreign)
  with self.assertRaises(ValueError):native.dependency_identity('uid://cabc123','res://level.tscn',moves,uids,False)
 def test_uid_adapter_deletion_and_autoload_removal_are_atomic(self):
  config=b'; keep\nconfig_version=5\n[autoload]\nRoot="*res://a.rs"\n'
  (self.root/'project.godot').write_bytes(config)
  self.plan.update(moves={},deletes=['res://a.rs'],settings={'Root':{'before':'*res://a.rs','after':None}},referrers={})
  self.plan['after']['res://longer.rs']=None;self.plan['dependencies']={};self.plan['uid_snapshots']={'res://a.rs.uid':UID}
  with patch.object(native,'native_stage',return_value={}):identity=native.apply(self.root,self.plan,'/engine')
  self.assertFalse((self.root/'a.rs').exists());self.assertFalse((self.root/'a.rs.uid').exists());self.assertNotIn(b'Root=',(self.root/'project.godot').read_bytes())
  native.change(self.root,identity,'before');self.assertEqual((self.root/'project.godot').read_bytes(),config);self.assertEqual((self.root/'a.rs.uid').read_text(encoding='utf-8'),UID)
 def test_referenced_deletion_is_rejected(self):
  self.plan.update(deletes=['res://a.rs'],moves={},referrers={'res://level.tscn':['res://a.rs']});self.plan['uid_snapshots']={'res://a.rs.uid':UID}
  with self.assertRaisesRegex(ValueError,'reference'):native.source_plan(self.root,self.plan)
 def test_swap_preserves_uid_and_both_file_modes_through_undo(self):
  (self.root/'longer.rs').write_text('other', encoding='utf-8');(self.root/'longer.rs').chmod(0o600);(self.root/'longer.rs.uid').write_text('uid://other\n', encoding='utf-8')
  self.plan['before']['res://longer.rs']='other';self.plan['after']={'res://a.rs':'other','res://longer.rs':SOURCE};self.plan['moves']['res://longer.rs']='res://a.rs';self.plan['uid_snapshots']['res://longer.rs.uid']='uid://other\n';self.plan['dependencies']={}
  with patch.object(native,'native_stage',return_value={}):identity=native.apply(self.root,self.plan,'/engine')
  self.assertEqual((self.root/'a.rs.uid').read_text(encoding='utf-8'),'uid://other\n');self.assertEqual((self.root/'longer.rs.uid').read_text(encoding='utf-8'),UID)
  self.assertEqual(stat.S_IMODE((self.root/'a.rs').stat().st_mode),0o600)
  native.change(self.root,identity,'before');self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),SOURCE);self.assertEqual(stat.S_IMODE((self.root/'a.rs').stat().st_mode),0o640)
 def test_abrupt_process_exit_at_each_publication_is_recovered(self):
  # No exception/finally runs in the child: exercise the persisted journal.
  module=str(Path(native.__file__).parent)
  for position in range(1,6):
   record=native.build_record
   with patch.object(native,'native_stage',return_value={'res://level.tscn':AFTER}):record=record(self.root,self.plan,'/engine')
   request=self.root/'fault-record.json';request.write_text(json.dumps(record), encoding='utf-8');identity=('%032x'%position)
   code="""import json,os,sys;from pathlib import Path
sys.path.insert(0,sys.argv[1]);import native_workspace_transaction as n
root=Path(sys.argv[2]);record=json.loads((root/'fault-record.json').read_text());original=n.publish;count=0
def publish(*args):
 global count
 original(*args);count+=1
 if count==int(sys.argv[4]):os._exit(73)
n.publish=publish;n.transition(root,n.storage(root)/(sys.argv[3]+'.json'),record,'after')
"""
   result=subprocess.run([sys.executable,'-c',code,module,str(self.root),identity,str(position)],capture_output=True,text=True)
   self.assertEqual(result.returncode,73,result.stderr);legacy.recover(self.root);self.original()
 def test_journal_tampering_cannot_write_an_arbitrary_project_file(self):
  identity=self.apply();path,record=native.load(self.root,identity)
  record['files']['res://project.godot']=record['files'].pop('res://longer.rs')
  record['sha256']=native.digest(json.dumps(record['files'],sort_keys=True).encode());native.save(path,record)
  with self.assertRaises(ValueError):native.change(self.root,identity,'before')
  self.assertFalse((self.root/'project.godot').exists())
if __name__=='__main__':unittest.main()
