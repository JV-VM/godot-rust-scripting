"""Engine-specific contracts never leak into official evidence or waive gates."""
import copy,hashlib,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from engine_profiles import engine_spec,project_matrix,godot_version,check_engine_report,check_build_record,mandatory_contracts
from contract_evidence import collect,verify,encoded
from release_readiness import evaluate
ADDON=Path(__file__).resolve().parents[1]
POLICY=json.loads((ADDON/'ci/release-policy.json').read_text(encoding='utf-8'))
PROFILE='linux-x86_64-contracts-v1';SOURCE='a'*40;ARCHIVE='b'*64
class EngineProfiles(unittest.TestCase):
 def test_projection_preserves_official_inventory_and_requirements(self):
  matrix=json.loads((ADDON/'ci/script-contract-matrix.json').read_text(encoding='utf-8'));before=copy.deepcopy(matrix)
  self.assertIs(project_matrix(matrix,POLICY,'linux-x86_64'),matrix)
  projected=project_matrix(matrix,POLICY,PROFILE)
  self.assertEqual(matrix,before)
  # Projection never lowers a requirement; it only restores stock-engine limits this engine implements.
  restored={a['id'] for a,r in zip(matrix['rows'],projected['rows']) if a['requirement']!=r['requirement']}
  self.assertEqual(restored,{'feature.native-default-arguments','feature.automatic-static-syntax'})
  for a,r in zip(matrix['rows'],projected['rows']):
   if a['id'] in restored:self.assertEqual((a['requirement'],a['limit']['scope'],r['requirement']),('declared_limit','stock-engine',a['limit']['requirement']))
  changes=[r['id'] for a,r in zip(matrix['rows'],projected['rows']) if a!=r]
  self.assertEqual(set(changes),{'feature.native-default-arguments','feature.automatic-static-syntax'})
 def test_overrides_cannot_waive_remove_or_self_validate(self):
  for change in [{'status':'validated'},{'status':'implemented','requirement':'optional'},{'status':'implemented','source':'code'}]:
   policy=copy.deepcopy(POLICY);policy['engine_profiles'][engine_spec(POLICY,PROFILE)['id']]['contract_implementations']={'known':change}
   with self.assertRaises(ValueError):project_matrix({'rows':[{'id':'known','requirement':'mandatory_workflow'}]},policy,PROFILE)
 def test_record_and_policy_pins_match_authored_patch(self):
  spec=engine_spec(POLICY,PROFILE);manifest=json.loads((ADDON/'engine/4.7.2-contracts-v1/manifest.json').read_text(encoding='utf-8'))
  self.assertEqual(spec['patch_sha256'],hashlib.sha256((ADDON/'engine/4.7.2-contracts-v1/script-contracts.patch').read_bytes()).hexdigest())
  self.assertEqual(spec['source_commit'],manifest['upstream_commit'])
  self.assertEqual(godot_version(POLICY,'linux-x86_64'),POLICY['godot'])
 def test_custom_proofs_require_matching_hashed_engine_record(self):
  with tempfile.TemporaryDirectory() as temporary:
   root=Path(temporary);spec=engine_spec(POLICY,PROFILE)
   identity='feature.native-default-arguments';matrix={'rows':[{'id':identity,'requirement':'mandatory_workflow','status':'blocked'}]}
   probes={'contracts':{identity:{'probes':{PROFILE:['native-profile']},'checks':['native-event'],'delivery':'workflow'}}}
   provenance={'source_sha':SOURCE,'archive_sha256':ARCHIVE,'godot':spec['godot'],'rust':POLICY['rust_prefix'],'host_os':'linux','host_arch':'x86_64','engine_profile':spec['id'],'engine_source_commit':spec['source_commit'],'engine_patch_sha256':spec['patch_sha256'],'engine_sha256':'c'*64}
   record={'status':'built-not-qualified','profile':spec['id'],'source_commit':spec['source_commit'],'source_sha256':spec['source_sha256'],'patch_sha256':spec['patch_sha256'],'binary_sha256':'c'*64,'version':spec['godot']}
   record_path=root/'engine.json';record_path.write_bytes(encoded(record))
   report={'status':'pass','provenance':provenance,'checks':['native-event'],'contract_assertions':[{'id':identity,'status':'pass','delivery':'workflow','checks':['native-event']}],'engine_evidence':{'file':'engine.json','sha256':hashlib.sha256(record_path.read_bytes()).hexdigest()}}
   path=root/'result.json';path.write_bytes(encoded(report));output=root/'book.json'
   # Projection includes another override: use the complete two-row inventory.
   matrix['rows'].append({'id':'feature.automatic-static-syntax','requirement':'mandatory_workflow','status':'blocked'})
   book=collect(output,SOURCE,ARCHIVE,PROFILE,{'native-profile':path},matrix,probes,POLICY)
   self.assertEqual(len(book['validated_contracts']),1);self.assertEqual(book['errors'],[])
   self.assertEqual(len(verify(output,SOURCE,ARCHIVE,PROFILE,matrix,probes,POLICY)),1)
   record_path.write_text('{}', encoding='utf-8')
   with self.assertRaises(ValueError):verify(output,SOURCE,ARCHIVE,PROFILE,matrix,probes,POLICY)
   self.assertFalse(check_build_record(spec,provenance,{}))
   provenance['engine_patch_sha256']='d'*64
   self.assertTrue(check_engine_report(POLICY,PROFILE,report))
 def test_smoke_report_cannot_replace_full_platform_qualification(self):
  spec=engine_spec(POLICY,PROFILE)
  report={'status':'pass','godot':spec['godot'],'source_sha':SOURCE,'archive_sha256':ARCHIVE,'provenance':{'engine_profile':spec['id'],'engine_source_commit':spec['source_commit'],'engine_patch_sha256':spec['patch_sha256'],'engine_sha256':'d'*64}}
  result=evaluate(POLICY,SOURCE,ARCHIVE,{PROFILE:report},{},[],[PROFILE])
  self.assertEqual(result['status'],'blocked')
  self.assertTrue(any('export-debug' in f for f in result['failures']))
  self.assertTrue(any('engine build evidence' in f for f in result['failures']))
class StockEngineLimits(unittest.TestCase):
    def test_engine_profile_restores_a_stock_engine_limit_it_implements(self):
        import json
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        matrix=json.loads((root/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
        policy=json.loads((root/'ci/release-policy.json').read_text(encoding='utf-8'))
        identity='feature.native-default-arguments'
        self.assertNotIn(identity, mandatory_contracts(project_matrix(matrix,policy,'linux-x86_64'),'linux-x86_64'))
        for profile in ('linux-x86_64-contracts-v1','linux-x86_64-contracts-v2'):
            projected={row['id']:row for row in project_matrix(matrix,policy,profile)['rows']}
            self.assertEqual(projected[identity]['requirement'],'mandatory_workflow')
            self.assertIn(identity, mandatory_contracts(project_matrix(matrix,policy,profile),profile))
        background='feature.background-script-materialization'
        self.assertNotIn(background, mandatory_contracts(project_matrix(matrix,policy,'linux-x86_64-contracts-v2'),'linux-x86_64-contracts-v2'))

if __name__=='__main__':unittest.main()
