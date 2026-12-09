"""Gate regressions: missing/foreign evidence must never qualify a release."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from release_evidence import audit_archive, evaluate


class ReleaseEvidenceTests(unittest.TestCase):
    def test_missing_evidence_is_blocked(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        result=evaluate(policy,'candidate-sha',{})
        self.assertEqual(result['status'],'blocked')
        self.assertTrue(any('previous-release' in message for message in result['failures']))
        self.assertTrue(any('editor' in message for message in result['failures']))

    def test_green_report_from_another_candidate_is_blocked(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        result=evaluate(policy,'new-sha',{'runtime':{'status':'pass','provenance':{'archive_sha256':'old-sha'}}})
        self.assertIn('runtime: evidence belongs to a different source archive',result['failures'])

    def valid_reports(self, policy):
        provenance={'archive_sha256':'candidate','godot':policy['godot'],'rust':policy['rust_prefix']+'test'}
        runtime={'status':'pass','provenance':provenance,'iterations':128,'repetitions':3,'records':[
            {'profile':profile,'mode':mode,'repeat':repeat,'iterations':128,'shutdown_joined':True,'pool_drained':True,'futures_drained':True,'live_baseline':1,'seed':6060801+repeat,'trace':[0,1,2,3]*32}
            for profile in ['debug','release'] for mode in ['individual','batch'] for repeat in range(3)]}
        reports={'runtime':runtime,'packages':{'status':'pass','provenance':provenance,
            'records':[{'zip':kind,'repeat':repeat,'source_only':True,'editor_ready':True} for kind in ['install','godot'] for repeat in range(3)],
            'previous_version':policy['previous_version'],'candidate_version':'new',
            'upgrade_preserved_user_data':True,'failed_upgrade_preserved_binary':True,'interrupted_build_recovered':True},
            'regression':{'status':'pass','provenance':provenance,'checks':{name:'pass' for name in policy['regression_checks']}}}
        for display in ['headless','x11']:
            metrics={'config':{'files':4096,'samples':64,'burst':512,'recoveries':3},
                     'rss_before_burst_kib':1000,'rss_after_burst_kib':1100,'duplicate_requests':0,'incremental_detection':True,'recoveries':3,
                     'after_burst':{'requests':{'pending':0,'peak_pending':2},'completion_contexts':2}}
            for key in ['periodic_scan_ms','completion_call_ms','completion_ms','diagnostic_ms']:
                metrics[key]={'samples':64 if key=='periodic_scan_ms' else 128,'p99':1}
            reports['editor-'+display]={'status':'pass','display':display,'provenance':provenance,'metrics':metrics}
        for display in policy.get('editor_action_displays',[]):
            metrics={'call_p99_ms':1,'heartbeat_p99_ms':16,'restart_call_ms':1,'scenarios':['case']*11}
            metrics.update({name:True for name in policy['editor_action_checks']})
            reports['editor-actions-'+display]={'status':'pass','display':display,'provenance':provenance,'metrics':metrics}
        for name,contract in policy.get('integration_contracts',{}).items():
            reports[name]={'status':'pass','provenance':provenance,**deepcopy(contract)}
        if 'debugger_versions' in policy:reports['iteration']['debugger']=policy['debugger_versions'][0]
        if 'workload_repetitions' in policy:
            reports['workloads']['worker_summaries']=[{'samples':120,'p99_us':1} for _ in range(24)]
            reports['workloads'].update(repetitions=3,hardware={'cpu':'fixture-cpu'},records=[
                {'profile':profile,'language':language,'mode':mode,'workload':kind,'nodes':count,'repeat':repeat,'samples':128,'completed_frames':144,'p99_us':1}
                for profile in ['debug','release'] for language in ['rust','gdscript'] for mode in ['individual','batch']
                for kind in range(8) for count in [32,256] for repeat in range(3)])
        return reports

    def test_complete_evidence_qualifies_but_latency_regression_blocks(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        reports=self.valid_reports(policy)
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'qualified')
        reports['editor-x11']['metrics']['completion_ms']['p99']=policy['max_warm_completion_p99_ms']+1
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked')

    def test_missing_rendered_editor_or_process_repetitions_blocks(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        reports=self.valid_reports(policy)
        del reports['editor-x11']
        reports['runtime']['records']=reports['runtime']['records'][:1]
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked')

    def test_missing_or_nonresponsive_editor_actions_block_release(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        reports=self.valid_reports(policy)
        del reports['editor-actions-x11']
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked')
        reports=self.valid_reports(policy)
        reports['editor-actions-headless']['metrics']['heartbeat_p99_ms']=10000
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked')

    def test_new_integration_contracts_cannot_use_missing_or_partial_reports(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        for name in policy['integration_contracts']:
            reports=self.valid_reports(policy);del reports[name]
            self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked',name)
        reports=self.valid_reports(policy);reports['persistence']['export']=False
        self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked')

    def test_workload_samples_and_replay_seed_are_mandatory(self):
        policy=json.loads((Path(__file__).resolve().parents[1]/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        for mutation in ['missing-cpu','missing-profile','few-samples','slow','wrong-callback-count','missing-seed']:
            reports=self.valid_reports(policy)
            if mutation=='missing-cpu':reports['workloads']['hardware']={}
            elif mutation=='missing-profile':reports['workloads']['records']=[r for r in reports['workloads']['records'] if r['profile']=='debug']
            elif mutation=='few-samples':reports['workloads']['records'][0]['samples']=1
            elif mutation=='wrong-callback-count':reports['workloads']['records'][0]['completed_frames']=143
            elif mutation=='slow':reports['workloads']['records'][0]['p99_us']=100001
            else:reports['runtime']['records'][0].pop('seed')
            self.assertEqual(evaluate(policy,'candidate',reports)['status'],'blocked',mutation)

    def test_archive_rejects_paths_artifacts_links_and_external_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            archive=Path(directory)/'bad.zip'
            with ZipFile(archive,'w') as package:
                package.writestr('../escape','unsafe')
                package.writestr('addons/rust_scripting/.install-generation','installation state')
                package.writestr('addons/rust_scripting/target/library.so','native')
                package.writestr('addons/rust_scripting/README.md','[missing](docs/missing.md)')
                package.writestr('addons/rust_scripting/rust/Cargo.toml','[dependencies]\nsecret={path="../../../../game"}\n')
            result=audit_archive(archive)
            self.assertEqual(result['status'],'fail')
            for phrase in ['unsafe path','generated/native artifact','broken link','external Cargo path']:
                self.assertTrue(any(phrase in value for value in result['errors']),phrase)

    def test_receipts_and_zips_ignore_filesystem_creation_order(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from upgrade_installation import make_receipt
        from package_rust_plugin import write_zip, ignored
        from install_rust_scripting import ignore_build_artifacts
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            files={"plugin.cfg":"version=1", "rust/Cargo.toml":"[package]\nname=\"example\"\nversion=\"1.0.0\"\n", "docs/a.md":"text", "docs/b.md":"text"}
            trees=[]
            for name,order in [("first",list(files)),("second",list(reversed(files)))]:
                tree=root/name
                for path in order:
                    file=tree/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(files[path], encoding='utf-8')
                (tree/".install-generation").write_text(name+"-private-install-token", encoding='utf-8')
                self.assertIn(".install-generation",ignore_build_artifacts(str(tree),[".install-generation"]))
                release=root/(name+"-release")
                shutil.copytree(tree,release,ignore=ignored)
                self.assertFalse((release/".install-generation").exists())
                make_receipt(release)
                write_zip(release,root/(name+".zip"),include_root_installer=False)
                trees.append(release)
            self.assertEqual((trees[0]/".package-manifest.json").read_bytes(),(trees[1]/".package-manifest.json").read_bytes())
            self.assertEqual((root/"first.zip").read_bytes(),(root/"second.zip").read_bytes())

    def test_native_retention_only_retires_finished_fixture_copies(self):
        from qualify_linux import retire_native_copies
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            files=['project/addons/rust_scripting/rust/staged/debug/lib.so','export/addons/rust_scripting/rust/export/linux/lib.so','cargo-target/debug/deps/lib.so','author.rs','result.json','game.log']
            for name in files:
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'evidence')
            retire_native_copies(root)
            record=json.loads((root/'native-retention.json').read_text(encoding='utf-8'))
            self.assertEqual(record['state'],'retired');self.assertEqual(len(record['files']),2)
            for item in record['files']:
                self.assertEqual(item['sha256'],hashlib.sha256(b'evidence').hexdigest());self.assertFalse((root/item['path']).exists())
            for name in files[2:]:self.assertEqual((root/name).read_bytes(),b'evidence')

    def test_duplicate_entries_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            archive=Path(directory)/'duplicate.zip'
            with ZipFile(archive,'w') as package:
                package.writestr('addons/rust_scripting/plugin.cfg','first')
                package.writestr('addons/rust_scripting/plugin.cfg','second')
            self.assertIn('duplicate ZIP entries',audit_archive(archive)['errors'])

if __name__=='__main__':unittest.main()
