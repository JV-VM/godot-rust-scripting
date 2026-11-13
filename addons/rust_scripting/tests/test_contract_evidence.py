import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from contract_evidence import collect,verify,encoded
SOURCE='a'*40;ARCHIVE='b'*64

class ContractProofs(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  self.matrix={'rows':[{'id':'Native.required','requirement':'mandatory_protocol','status':'implemented'},{'id':'feature.partial','requirement':'mandatory_workflow','status':'partial'}]}
  self.probes={'contracts':{name:{'probes':{'linux-x86_64':['probe']},'checks':['real-event'],'delivery':'engine'} for name in ['Native.required','feature.partial']}}
  self.policy={'godot':'pinned-godot','rust_prefix':'rustc pinned','profiles':{'linux-x86_64':{'os':'linux','arch':'x86_64'}}}
  self.report={'status':'pass','provenance':{'source_sha':SOURCE,'archive_sha256':ARCHIVE,'godot':'pinned-godot','rust':'rustc pinned test','host_os':'linux','host_arch':'x86_64'},'checks':['real-event'],'contract_assertions':[{'id':name,'status':'pass','delivery':'engine','checks':['real-event']} for name in ['Native.required','feature.partial']]}
  self.path=self.root/'report.json';self.output=self.root/'book.json'
 def build(self):
  self.path.write_bytes(encoded(self.report))
  return collect(self.output,SOURCE,ARCHIVE,'linux-x86_64',{'probe':self.path},self.matrix,self.probes,self.policy)
 def test_only_proven_implemented_rows_can_be_validated(self):
  result=self.build();self.assertEqual(result['status'],'partial');self.assertEqual([r['id'] for r in result['validated_contracts']],['Native.required']);self.assertEqual(result['missing_contracts'],['feature.partial'])
  self.assertEqual(len(verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)),1)
 def test_stale_archive_or_binding_only_claim_is_blocked(self):
  for mutation in ['source','archive','delivery','check']:
   report=copy.deepcopy(self.report)
   if mutation in ['source','archive']:self.report['provenance']['source_sha' if mutation=='source' else 'archive_sha256']='c'*(40 if mutation=='source' else 64)
   elif mutation=='delivery':self.report['contract_assertions'][0]['delivery']='binding'
   else:self.report['checks']=[]
   result=self.build();self.assertEqual(result['status'],'blocked');self.report=report
 def test_report_or_proof_tampering_fails_verification(self):
  result=self.build();proof=self.root/result['validated_contracts'][0]['evidence_file'];proof.write_text('{}')
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
  self.build();self.path.write_text('{}')
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
 def test_unreviewed_contract_and_unsafe_report_path_cannot_approve(self):
  self.report['contract_assertions'][0]['id']='Invented.contract';self.assertEqual(self.build()['status'],'blocked')
  value=json.loads(self.output.read_text());value['reports']['probe']['path']='../outside.json';self.output.write_bytes(encoded(value))
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
if __name__=='__main__':unittest.main()
