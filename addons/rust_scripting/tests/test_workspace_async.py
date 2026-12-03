import copy,json,os,sys,tempfile,time,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import workspace_async as jobs
import native_workspace_transaction as native
from workspace_control import Cancelled,birth
class PreparedWorkspace(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  (self.root/'a.rs').write_text('old source', encoding='utf-8');self.plan={'before':{'res://a.rs':'old source','res://b.rs':None},'after':{'res://a.rs':None,'res://b.rs':'new source'}};self.request={'native':False,'plan':self.plan};self.id='a'*32
 def prepare(self):return jobs.prepare(self.root,self.request,None,self.id)
 def test_preparation_does_not_publish_and_commit_is_single_use(self):
  self.prepare();self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),'old source');self.assertFalse((self.root/'b.rs').exists())
  jobs.commit(self.root,self.id,jobs.seal(self.request));self.assertFalse((self.root/'a.rs').exists());self.assertEqual((self.root/'b.rs').read_text(encoding='utf-8'),'new source')
  with self.assertRaises(FileNotFoundError):jobs.commit(self.root,self.id,jobs.seal(self.request))
  native.change(self.root,self.id,'before');self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),'old source')
 def test_changed_disk_or_request_hash_blocks_commit(self):
  self.prepare()
  with self.assertRaises(RuntimeError):jobs.commit(self.root,self.id,'0'*64)
  (self.root/'a.rs').write_text('external edit', encoding='utf-8')
  with self.assertRaises(RuntimeError):jobs.commit(self.root,self.id,jobs.seal(self.request))
  self.assertEqual((self.root/'a.rs').read_text(encoding='utf-8'),'external edit');self.assertFalse((self.root/'b.rs').exists())
 def test_discard_and_expired_or_dead_owner_cleanup_leave_sources(self):
  self.prepare();jobs.discard(self.root,self.id);self.assertFalse(jobs.ticket_path(self.root,self.id).exists())
  self.prepare();path=jobs.ticket_path(self.root,self.id);value=json.loads(path.read_text(encoding='utf-8'));value['payload']['expires']=time.time()-1;value['sha256']=jobs.seal(value['payload']);path.write_text(json.dumps(value), encoding='utf-8')
  jobs.cleanup_prepared(self.root);self.assertFalse(path.exists());self.assertTrue((self.root/'a.rs').exists())
 def test_owner_identity_is_checked_before_publication(self):
  jobs.prepare(self.root,self.request,None,self.id,{'pid':os.getpid(),'birth':'not-current'})
  with self.assertRaises(Cancelled):jobs.commit(self.root,self.id,jobs.seal(self.request))
  self.assertTrue((self.root/'a.rs').exists())
 def test_catalog_changes_and_new_references_are_detected(self):
  catalog={'res://a.rs':native.digest((self.root/'a.rs').read_bytes())};snapshot=jobs.capture_catalog(self.root,{'catalog':catalog})
  (self.root/'new.tscn').write_text('[gd_scene format=3]', encoding='utf-8')
  with self.assertRaises(RuntimeError):jobs.check_catalog(self.root,snapshot)
  (self.root/'new.tscn').unlink();(self.root/'a.rs').write_text('changed', encoding='utf-8')
  with self.assertRaises(RuntimeError):jobs.check_catalog(self.root,snapshot)
 def test_new_process_cleanup_discards_dead_editor_ticket(self):
  owner=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
  try:jobs.prepare(self.root,self.request,None,self.id,{'pid':owner.pid,'birth':birth(owner.pid)})
  finally:owner.terminate();owner.wait()
  module=str(Path(jobs.__file__).parent)
  code='import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import workspace_transaction as t;t.recover(Path(sys.argv[2]))'
  subprocess.run([sys.executable,'-c',code,module,str(self.root)],check=True,capture_output=True)
  self.assertFalse(jobs.ticket_path(self.root,self.id).exists());self.assertTrue((self.root/'a.rs').exists())
 def test_commit_lock_contention_fails_without_wait_or_writes(self):
  self.prepare()
  from build_editor import file_lock
  with file_lock(self.root/'.godot/rust_scripting/.build-editor.lock',wait=False):
   started=time.monotonic();result=subprocess.run([sys.executable,str(Path(jobs.__file__)),'--project',str(self.root),'--action','commit','--identity',self.id,'--request-sha256',jobs.seal(self.request)],capture_output=True,text=True,timeout=3)
  self.assertNotEqual(result.returncode,0);self.assertLess(time.monotonic()-started,2);self.assertTrue((self.root/'a.rs').exists())
 def test_worker_discovers_literal_references_missing_from_engine_catalog(self):
  (self.root/'consumer.gd').write_text('extends Node\nconst Adapter=preload("res://a.rs")\n', encoding='utf-8')
  plan={'moves':{'res://a.rs':'res://b.rs'},'deletes':[],'uids':{},'dependencies':{},'catalog':{'res://consumer.gd':'unused'}}
  jobs.complete_text_references(self.root,plan);self.assertIn('res://consumer.gd',plan['dependencies'])
  plan['deletes']=['res://a.rs'];plan['moves']={}
  with self.assertRaisesRegex(ValueError,'reference'):jobs.complete_text_references(self.root,plan)
 def test_prepared_ticket_tampering_is_rejected(self):
  self.prepare();path=jobs.ticket_path(self.root,self.id);value=json.loads(path.read_text(encoding='utf-8'));value['payload']['plan']['after']['res://b.rs']='tampered';path.write_text(json.dumps(value), encoding='utf-8')
  with self.assertRaises(ValueError):jobs.commit(self.root,self.id,jobs.seal(self.request))
if __name__=='__main__':unittest.main()
