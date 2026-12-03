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
  result=self.build();proof=self.root/result['validated_contracts'][0]['evidence_file'];proof.write_text('{}', encoding='utf-8')
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
  self.build();self.path.write_text('{}', encoding='utf-8')
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
 def test_unreviewed_contract_and_unsafe_report_path_cannot_approve(self):
  self.report['contract_assertions'][0]['id']='Invented.contract';self.assertEqual(self.build()['status'],'blocked')
  value=json.loads(self.output.read_text(encoding='utf-8'));value['reports']['probe']['path']='../outside.json';self.output.write_bytes(encoded(value))
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
 def test_workflow_needs_all_reviewed_probe_checks(self):
  self.report['contract_assertions']=self.report['contract_assertions'][:1]
  rule=self.probes['contracts']['Native.required']
  rule.update(checks=['real-event','first-build'],probes={'linux-x86_64':['probe','binary']},probe_checks={'probe':['real-event'],'binary':['first-build']})
  # One successful half cannot approve the whole workflow.
  result=self.build();self.assertEqual(result['validated_contracts'],[])
  second=copy.deepcopy(self.report);second['checks']=['first-build'];second['contract_assertions'][0]['checks']=['first-build']
  (self.root/'binary.json').write_bytes(encoded(second))
  result=collect(self.output,SOURCE,ARCHIVE,'linux-x86_64',{'probe':self.path,'binary':self.root/'binary.json'},self.matrix,self.probes,self.policy)
  self.assertEqual(len(result['validated_contracts']),1)
  self.assertEqual(result['coverage']['mandatory_total'],2)
  self.assertEqual(result['coverage']['partial'],1)
  # Invalid policy cannot quietly drop the first-build gate.
  rule['probe_checks']['binary']=[]
  result=collect(self.output,SOURCE,ARCHIVE,'linux-x86_64',{'probe':self.path,'binary':self.root/'binary.json'},self.matrix,self.probes,self.policy)
  self.assertEqual(result['status'],'blocked');self.assertEqual(result['validated_contracts'],[])
 def test_export_checks_are_mandatory_when_required_by_the_profile(self):
  self.report['contract_assertions'] = self.report['contract_assertions'][:1]
  rule = self.probes['contracts']['Native.required']
  rule['additional_profile_checks'] = {'linux-x86_64': ['export-debug', 'export-release']}
  assertion = self.report['contract_assertions'][0]
  assertion['checks'] += ['export-debug', 'export-release']
  self.report['checks'] += ['export-debug']
  self.assertEqual(self.build()['status'], 'blocked')
  self.report['checks'] += ['export-release']
  proof = self.build()['validated_contracts'][0]
  self.assertEqual(proof['id'], 'Native.required')
  record = json.loads((self.root/proof['evidence_file']).read_text(encoding='utf-8'))
  self.assertEqual(record['observations']['probe']['checks'], ['export-debug', 'export-release', 'real-event'])

 def test_native_observation_is_required_and_not_a_boolean(self):
  self.probes['contracts']['Native.required']['native_observation']=True
  for calls in [None,False,True,0,-1,'1']:
   if calls is None:self.report['contract_assertions'][0].pop('observed_calls',None)
   else:self.report['contract_assertions'][0]['observed_calls']=calls
   result=self.build();self.assertEqual(result['status'],'blocked')
  self.report['contract_assertions'][0]['observed_calls']=1
  self.assertEqual(self.build()['status'],'partial')
 def test_immutable_legacy_schema_one_books_still_verify(self):
  result=self.build();self.assertEqual(result['schema'],2)
  result['schema']=1;result.pop('coverage');self.output.write_bytes(encoded(result))
  rows=verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
  self.assertEqual(len(rows),1)
  result['reports']['probe']['sha256']='0'*64;self.output.write_bytes(encoded(result))
  with self.assertRaises(ValueError):verify(self.output,SOURCE,ARCHIVE,'linux-x86_64',self.matrix,self.probes,self.policy)
if __name__=='__main__':unittest.main()
