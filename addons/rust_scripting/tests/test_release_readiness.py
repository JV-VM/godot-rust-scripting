from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
import subprocess,tempfile,zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from release_readiness import evaluate
from engine_profiles import godot_version,engine_spec
POLICY=json.loads((Path(__file__).resolve().parents[1]/'ci/release-policy.json').read_text(encoding='utf-8'))
SHA='a'*40;ARCHIVE='b'*64
class Readiness(unittest.TestCase):
    def report(self,name):
        spec=POLICY['profiles'][name]
        return {'status':'pass','source_sha':SHA,'archive_sha256':ARCHIVE,'godot':godot_version(POLICY,name),'rust':'rustc 1.99.1 pinned','target':{'os':spec['os'],'arch':spec['arch']},'execution':{'native':True,'physical':True,'model':'device','os_version':'15','os':spec['os'],'arch':spec['arch']},'checks':{key:True for key in spec['required']},'artifacts':[{'sha256':'c'*64,'bytes':1}]}
    def test_candidate_requires_target_execution_and_every_check(self):
        for name in POLICY['profiles']:
            reports={name:self.report(name)}
            optional=engine_spec(POLICY,name)
            if optional:
                reports[name].update(engine_evidence_verified=True,provenance={'engine_profile':optional['id'],'engine_source_commit':optional['source_commit'],'engine_patch_sha256':optional['patch_sha256'],'engine_sha256':'d'*64})
            self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,{},[],[name])['status'],'ready')
            for check in POLICY['profiles'][name]['required']:
                copy=deepcopy(reports);copy[name]['checks'].pop(check)
                self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,copy,{},[],[name])['status'],'blocked',check)
            reports[name]['execution']['native']=False
            self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,{},[],[name])['status'],'blocked')
    def test_emulator_stale_source_or_missing_profile_cannot_claim_mobile(self):
        for mutation in ['physical','source','archive','abi','absent']:
            report=self.report('android-arm64')
            if mutation=='physical':report['execution']['physical']=False
            elif mutation=='source':report['source_sha']='d'*40
            elif mutation=='archive':report['archive_sha256']='e'*64
            elif mutation=='abi':report['target']['arch']='x86_64'
            result=evaluate(POLICY,SHA,ARCHIVE,{} if mutation=='absent' else {'android-arm64':report},{},[],['android-arm64'])
            self.assertEqual(result['status'],'blocked',mutation)
    def test_stable_does_not_hide_mandatory_gaps_or_fake_human_acceptance(self):
        name='linux-x86_64';reports={name:self.report(name)}
        matrix={'rows':[{'id':'required','requirement':'mandatory_workflow','status':'blocked','note':'upstream'}]}
        result=evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[],[name],True)
        self.assertEqual(result['status'],'blocked');self.assertEqual(result['mandatory_blockers'][0]['id'],'required')
        matrix['rows'][0]['status']='implemented'
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[],[name],True)['status'],'blocked')
        acceptance={'source_sha':SHA,'archive_sha256':ARCHIVE,'operator_kind':'automated','reviewer':'CI','independent_project':True,'project_fingerprint':'external','explicit_reviewed':True,'checks':{k:True for k in ['install','pure-rust','godot-rust','cargo-library','scene-resource','debug','export','upgrade','rollback']},'evidence_sha256':'f'*64}
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[acceptance],[name],True)['status'],'blocked')
        acceptance.update(operator_kind='human',reviewer='independent reviewer')
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[acceptance],[name],True)['status'],'blocked')
        reports[name]['validated_contracts']=[{'id':'required','status':'pass','source_sha':SHA,'archive_sha256':ARCHIVE,'evidence_sha256':'e'*64}]
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[acceptance],[name],True)['status'],'blocked')
        reports[name]['contract_evidence_verified']=True
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[acceptance],[name],True)['status'],'ready')
        reports[name]['validated_contracts'][0]['source_sha']='d'*40
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[acceptance],[name],True)['status'],'blocked')
    def test_declared_limits_are_reported_and_need_a_decision_record(self):
        name='linux-x86_64';reports={name:self.report(name)};reports[name]['contract_evidence_verified']=True
        limit={'decided':'2026-12-02','decided_by':'project owner','reason':'engine has no public caller','scope':'all-profiles'}
        matrix={'rows':[{'id':'limited','requirement':'declared_limit','status':'blocked','limit':limit}]}
        result=evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[],[name],True)
        self.assertEqual(result['mandatory_blockers'],[])
        self.assertEqual(result['declared_limits'],[{'id':'limited','decided':'2026-12-02','reason':'engine has no public caller'}])
        self.assertFalse(any('missing source-bound' in f for f in result['failures']))
        for field in ('reason','decided','decided_by','scope'):
            with self.subTest(field=field):
                matrix['rows'][0]['limit']={k:v for k,v in limit.items() if k!=field}
                failures=evaluate(POLICY,SHA,ARCHIVE,reports,matrix,[],[name],True)['failures']
                self.assertIn('contracts: declared limit without an explicit decision record: limited',failures)
    def test_owner_declared_limits_in_the_inventory(self):
        matrix = json.loads((Path(__file__).resolve().parents[1]/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
        limited = {row['id'] for row in matrix['rows'] if row['requirement'] == 'declared_limit'}
        self.assertEqual(limited, {'EditorVCSInterface._get_line_diff', 'feature.arbitrary-reentrancy',
                                   'feature.native-default-arguments', 'feature.automatic-static-syntax',
                                   'feature.background-script-materialization',
                                   'TextServerExtension._shaped_text_get_glyphs',
                                   'TextServerExtension._shaped_text_get_ellipsis_glyphs',
                                   'TextServerExtension._shaped_text_sort_logical'})
    def test_desktop_qualification_contracts_are_required_on_their_own_profiles(self):
        matrix = json.loads((Path(__file__).resolve().parents[1]/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
        desktop = {'feature.windows-qualification', 'feature.macos-qualification'}
        matrix['rows'] = [row for row in matrix['rows'] if row['id'] in desktop]
        self.assertEqual({row['id'] for row in matrix['rows']}, desktop)
        for profile in ('linux-x86_64', 'windows-x86_64', 'macos-arm64'):
            with self.subTest(profile=profile):
                for row in matrix['rows']:
                    row['status'] = 'blocked'
                report = self.report(profile)
                report['contract_evidence_verified'] = True
                result = evaluate(POLICY, SHA, ARCHIVE, {profile: report}, matrix, [], [profile], True)
                system = profile.split('-')[0]
                expected = set() if system == 'linux' else {f'feature.{system}-qualification'}
                self.assertEqual({blocker['id'] for blocker in result['mandatory_blockers']}, expected)
                missing = [f for f in result['failures'] if ': missing source-bound mandatory contract evidence: ' in f]
                self.assertEqual(missing, [
                    f'{profile}: missing source-bound mandatory contract evidence: {identity}' for identity in sorted(expected)
                ])

    def test_cli_rejects_corrupt_or_missing_frozen_policy_with_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);archive=root/'candidate.zip';output=root/'result.json'
            for corrupt in [True,False]:
                if corrupt:archive.write_bytes(b'not a zip')
                else:
                    with zipfile.ZipFile(archive,'w') as package:package.writestr('addons/rust_scripting/plugin.cfg','[plugin]')
                result=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'tools/release_readiness.py'),
                    '--source-sha',SHA,'--archive',str(archive),'--profile','linux-x86_64','--output',str(output)],capture_output=True,text=True)
                self.assertEqual(result.returncode,1);self.assertNotIn('Traceback',result.stderr)
                self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['status'],'blocked')
    def test_empty_profiles_cannot_approve_a_release(self):
        self.assertEqual(evaluate(POLICY,SHA,ARCHIVE,{}, {}, [], [])['status'],'blocked')
if __name__=='__main__':unittest.main()
