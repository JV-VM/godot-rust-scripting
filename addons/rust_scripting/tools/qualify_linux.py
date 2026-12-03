#!/usr/bin/env python3
"""Run the complete, fail-closed Linux qualification against a frozen source package."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import re
from pathlib import Path
import subprocess
import sys

ADDON=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ADDON/'tests'))
from qualification_common import Fixture, write_json
from qualification_display import virtual_display
from release_evidence import audit_archive, evaluate


def retire_native_copies(case: Path) -> None:
    """Retire finished fixture binaries; source/log evidence and Cargo caches stay."""
    if not case.is_dir():return
    rows=[]
    for path in sorted(case.rglob('*.so')):
        if path.is_symlink() or not {'staged','export'}.intersection(path.relative_to(case).parts):continue
        with path.open('rb') as file:digest=hashlib.file_digest(file,'sha256').hexdigest()
        rows.append({'path':str(path.relative_to(case)),'bytes':path.stat().st_size,'sha256':digest})
    if not rows:return
    manifest={'purpose':'Regenerable native copies of a completed fixture; not user/game files or Cargo caches.', 'state':'planned','files':rows}
    # Record every digest before deletion, including if cleanup is interrupted.
    write_json(case/'native-retention.json',manifest)
    for row in rows:(case/row['path']).unlink()
    manifest['state']='retired';write_json(case/'native-retention.json',manifest)


def run_contract_cases(root, fixture, source, reports, *, xvfb, graph_export=False):
    sdk_packages = json.loads(fixture.run(
        'locked-sdk', ['cargo', 'metadata', '--offline', '--locked', '--format-version', '1',
                       '--manifest-path', str(fixture.addon/'rust/Cargo.toml')]
    ))['packages']
    sdk = next(Path(pkg['manifest_path']).parent for pkg in sdk_packages
               if pkg['name'] == 'godot-core' and pkg['version'] == '0.5.5')
    canonical_env = {**fixture.env, 'RUST_QUALIFICATION_ARCHIVE': str(fixture.archive),
                     'RUST_QUALIFICATION_ARCHIVE_SHA256': fixture.provenance['archive_sha256']}
    cases = [
        ('core-native', 'core_contract_smoke.py', ['--sdk', sdk]),
        ('core-remaining', 'core_remaining_smoke.py', ['--sdk', sdk]),
        ('native-spaces', 'native_space_smoke.py', []),
        ('native-physics-consumers', 'native_physics_consumers_smoke.py', []),
        ('native-physics-manager', 'native_physics_manager_smoke.py', ['--xvfb', xvfb] if xvfb else []),
        ('native-movie', 'native_movie_smoke.py', ['--xvfb', xvfb] if xvfb else []),
        ('native-audio', 'native_audio_smoke.py', []),
        ('native-spatial-audio', 'native_physics_audio_smoke.py', []),
        ('parallel-group', 'parallel_group_smoke.py', []),
        ('resource-graph', 'resource_graph_smoke.py', ['--export'] if graph_export else []),
        ('batch-mutation', 'batch_mutation_smoke.py', []),
        ('native-forwarding', 'native_forwarding_smoke.py', []),
        ('native-import', 'native_import_smoke.py', []),
        ('native-media', 'native_media_smoke.py', []),
        ('native-script-protocol', 'native_script_protocol_smoke.py', []),
        ('native-static-visibility', 'native_static_visibility_smoke.py', []),
        ('native-export-customization', 'native_export_customization_smoke.py', []),
        ('native-export-platform-contracts', 'native_export_platform_contract_smoke.py', []),
        ('release-gate', 'release_gate_smoke.py', []),
        ('native-language-catalogs', 'language_catalog_smoke.py', []),
        ('native-language-editor', 'native_language_editor_smoke.py', []),
        ('native-navigation', 'native_script_editor_navigation_smoke.py', ['--xvfb', xvfb] if xvfb else []),
        ('native-material', 'native_material_smoke.py', ['--xvfb', xvfb] if xvfb else []),
        ('native-xr-editor', 'native_xr_editor_smoke.py', []),
        ('native-language-runtime', 'native_language_runtime_smoke.py', []),
        ('native-vcs', 'native_vcs_smoke.py', []),
        ('native-mesh-consumers', 'native_mesh_consumers_smoke.py', []),
        ('native-scene-editor', 'native_scene_editor_smoke.py', ['--xvfb', xvfb] if xvfb else []),
        ('language-services', 'language_contract_smoke.py', []),
        ('debug-instance', 'debug_instance_smoke.py', []),
        ('native-buffer-guards', 'native_buffer_guard_smoke.py', []),
    ]
    if cpp_source := os.environ.get('GODOT_CONTRACT_CPP_SOURCE'):
        cases.append(('native-cpp-consumer', 'native_cpp_contract_smoke.py',
                      ['--godot-source-archive', cpp_source]))
    for name, script, extra in cases:
        print('QUALIFICATION', name, flush=True)
        fixture.run(name, [sys.executable, str(source/'tests'/script), '--output', str(root/name),
                           *map(str, extra)], env=canonical_env, timeout=1200)
        reports[name] = json.loads((root/name/'result.json').read_text(encoding='utf-8'))
        if reports[name]['status'] != 'pass':
            raise RuntimeError(f'{name} reported {reports[name]["status"]}')
        retire_native_copies(root/name)

def collect_contracts(root, fixture, source, names):
    from contract_evidence import collect, verify
    def load(name):
        return json.loads((source/'ci'/name).read_text(encoding='utf-8'))
    source_sha = fixture.provenance['source_sha']
    archive_sha = fixture.provenance['archive_sha256']
    inputs = {name: root/name/'result.json' for name in sorted(names)}
    book = root/'contract-evidence.json'
    matrix = load('script-contract-matrix.json')
    probes = load('contract-probes.json')
    policy = load('release-policy.json')
    collect(book, source_sha, archive_sha, 'linux-x86_64', inputs,
            matrix, probes, policy)
    return verify(book, source_sha, archive_sha, 'linux-x86_64',
                  matrix, probes, policy)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--previous-install-zip',type=Path)
    parser.add_argument('--contracts-only', action='store_true',
                        help='Replay core/native contracts from the pinned RUST_QUALIFICATION_ARCHIVE')
    parser.add_argument('--xvfb',help='Optional Xvfb binary; an isolated display is always created')
    args=parser.parse_args()
    if args.output.resolve().is_relative_to(ADDON.parents[1]):parser.error('evidence must be outside the source project')
    if args.contracts_only:
        if not os.environ.get('RUST_QUALIFICATION_ARCHIVE') or not re.fullmatch(
                '[0-9a-f]{40}', os.environ.get('GITHUB_SHA', '')):
            parser.error('contract replay requires the canonical archive, digest and immutable GITHUB_SHA')
        root = args.output.resolve()
        root.mkdir(parents=True, exist_ok=False)
        fixture = Fixture(root/'runner')
        source = fixture.root/'canonical-source/addons/rust_scripting'
        reports = {}
        run_contract_cases(root, fixture, source, reports, xvfb=args.xvfb,
                           graph_export=bool(os.environ.get('GODOT_EXPORT_RELEASE_TEMPLATE')))
        names = reports.keys()
        proven = collect_contracts(root, fixture, source, names)
        print(f'{len(proven)} mandatory contracts verified; targeted campaign')
        return
    if not os.environ.get('GODOT_EXPORT_RELEASE_TEMPLATE'):parser.error('release template is required')
    if not args.previous_install_zip or not args.previous_install_zip.is_file():parser.error('previous release ZIP missing')
    root=args.output.resolve();root.mkdir(parents=True,exist_ok=False)
    fixture=None;reports={};audits=[]
    try:
        fixture=Fixture(root/'runner')
        source=next((fixture.root/'dist').glob('godot-rust-scripting-v*/addons/rust_scripting'))
        policy=json.loads((source/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        for path in (fixture.root/'dist').glob('*.zip'):
            result=audit_archive(path);audits.append(result)
            if result['status']!='pass':raise RuntimeError(str(result['errors']))
        if audit_archive(args.previous_install_zip)['status']!='pass':raise RuntimeError('Previous release archive failed audit')
        package_sha=fixture.provenance['archive_sha256']
        baseline={'sha256':hashlib.sha256(args.previous_install_zip.read_bytes()).hexdigest()}
        sidecar=args.previous_install_zip.with_suffix('.provenance.json')
        if sidecar.is_file():baseline['origin']=json.loads(sidecar.read_text(encoding='utf-8'))
        write_json(root/'previous-baseline.json',baseline)
        fixture.run('contract-matrix',[sys.executable,str(source/'tools/contract_matrix.py'),'--check'])
        fixture.build()
        def execute(name, script, extra=(), env=None, timeout=1200):
            print('QUALIFICATION',name,flush=True)
            return fixture.run(name,[sys.executable,str(source/'tests'/script),*map(str,extra)],timeout=timeout,env=env)
        run_contract_cases(root, fixture, source, reports, xvfb=args.xvfb, graph_export=True)
        # New authoring/runtime/persistence must qualify their own source, including export.
        for name,script,extra in [('path-state','path_state_smoke.py',[]),('native-profile-official','native_profile_smoke.py',['--profile','official']),('embedded-binary','embedded_binary_smoke.py',[]),('embedded-editor','embedded_editor_smoke.py',[]),('embedded-editor-binary','embedded_editor_smoke.py',['--binary']),('resource-edits-headless','resource_edits_smoke.py',[]),('native-export-headless','native_export_smoke.py',[]),('authoring','authoring_smoke.py',[]),('native-headless','native_runtime_smoke.py',[]),('persistence','persistence_smoke.py',['--export']),('persistence-editor-headless','persistence_editor_smoke.py',[]),('guarded-export-headless','guarded_export_smoke.py',[])]:
            execute(name,script,['--output',root/name,*extra])
            reports[name]=json.loads((root/name/'result.json').read_text(encoding='utf-8'))
            if reports[name]['status']=='pass':retire_native_copies(root/name)
        for name,script,extra in [('iteration','iteration_smoke.py',[]),('workloads','workload_campaign.py',['--repetitions',policy['workload_repetitions']])]:
            execute(name,script,['--output',root/name,*extra],timeout=1500)
            reports[name]=json.loads((root/name/'result.json').read_text(encoding='utf-8'))
            if reports[name]['status']=='pass':retire_native_copies(root/name)
        # Block 1: repeated runtime behavior and real shutdown in debug/release.
        execute('runtime-campaign','runtime_campaign.py',['--output',root/'runtime','--iterations',policy['runtime_iterations'],'--repetitions',policy['runtime_repetitions']])
        reports['runtime']=json.loads((root/'runtime/result.json').read_text(encoding='utf-8'))
        if reports['runtime']['status']=='pass':retire_native_copies(root/'runtime')
        # Block 2: the same editor workload in headless and rendered X11 modes.
        common=['--files',policy['editor_files'],'--samples',policy['editor_samples_per_kind'],
                '--burst',policy['editor_burst'],'--recoveries',policy['editor_recoveries']]
        execute('editor-headless','editor_scale.py',['--output',root/'editor-headless',*common])
        reports['editor-headless']=json.loads((root/'editor-headless/result.json').read_text(encoding='utf-8'))
        if reports['editor-headless']['status']=='pass':retire_native_copies(root/'editor-headless')
        execute('editor-actions-headless','editor_actions_smoke.py',['--output',root/'editor-actions-headless'])
        reports['editor-actions-headless']=json.loads((root/'editor-actions-headless/result.json').read_text(encoding='utf-8'))
        if reports['editor-actions-headless']['status']=='pass':retire_native_copies(root/'editor-actions-headless')
        with virtual_display(root,args.xvfb) as display:
            env={**fixture.env,'DISPLAY':display,'LIBGL_ALWAYS_SOFTWARE':'1','__GLX_VENDOR_LIBRARY_NAME':'mesa'}
            for name,script in [('resource-edits-x11','resource_edits_smoke.py'),('native-export-x11','native_export_smoke.py'),('native-x11','native_runtime_smoke.py'),('persistence-editor-x11','persistence_editor_smoke.py'),('guarded-export-x11','guarded_export_smoke.py')]:
                execute(name,script,['--output',root/name,'--gui'],env=env)
                reports[name]=json.loads((root/name/'result.json').read_text(encoding='utf-8'))
                if reports[name]['status']=='pass':retire_native_copies(root/name)
            execute('editor-x11','editor_scale.py',['--output',root/'editor-x11',*common,'--gui'],env=env)
            execute('editor-actions-x11','editor_actions_smoke.py',['--output',root/'editor-actions-x11','--gui'],env=env)
            reports['editor-actions-x11']=json.loads((root/'editor-actions-x11/result.json').read_text(encoding='utf-8'))
        reports['editor-x11']=json.loads((root/'editor-x11/result.json').read_text(encoding='utf-8'))
        for name in ['editor-x11','editor-actions-x11']:
            if reports[name]['status']=='pass':retire_native_copies(root/name)
        # Block 3: both archives, a genuine older installation, abrupt kill and
        # the existing contract regressions remain mandatory release evidence.
        execute('package-campaign','package_campaign.py',['--output',root/'packages','--previous-install-zip',args.previous_install_zip.resolve(),'--repetitions',policy['install_repetitions_per_zip']])
        reports['packages']=json.loads((root/'packages/result.json').read_text(encoding='utf-8'))
        if reports['packages']['status']=='pass':retire_native_copies(root/'packages')
        checks={'contract-matrix':'pass'}
        fixture.run('rust-unit',['cargo','test','--locked','--manifest-path',str(fixture.addon/'rust/Cargo.toml'),'--lib'])
        checks['rust-unit']='pass'
        fixture.run('instrumentation',['cargo','test','--offline','--manifest-path',str(fixture.addon/'rust/rust_script_debug/Cargo.toml')])
        checks['instrumentation']='pass'
        retire_native_copies(fixture.root)
        cases=[('cargo-sync','test_cargo_sync.py',None),('build-ownership','test_build_ownership.py',None),('native-debugger','test_native_debugger.py',None),('export-gate','test_export_gate.py',None),('export-publication','test_export_publication.py',None),('export-syntax','test_export_syntax.py',None),('stable-readiness','test_release_readiness.py',None),('android-prepared','test_android_prepared.py',None),('transactions','test_transactions.py',None),
               ('release-gate-tests','test_release_evidence.py',None),('baseline','test_baseline.py',None),('formatter','test_format_buffer.py',None),
               ('analyzer','analyzer_smoke.py','RUST_ANALYZER_TEST_DIR'),
               ('inspector-debugger','editor_integration_smoke.py','RUST_EDITOR_INTEGRATION_DIR'),
               ('runtime-contract','runtime_contract_smoke.py','RUST_RUNTIME_CONTRACT_DIR'),
               ('reliability','reliability_smoke.py','RUST_RELIABILITY_TEST_DIR'),
               ('portable','portable_smoke.py','RUST_PORTABLE_TEST_DIR'),
               ('contracts','contracts_smoke.py','RUST_CONTRACT_TEST_DIR'),
               ('batch','batch_semantics_smoke.py',None),('clean-install','clean_install_smoke.py',None)]
        cases += [('workspace-async','test_workspace_async.py',None),('workspace-control','test_workspace_control.py',None),('workspace-references','test_workspace_references.py',None),('native-workspace-transactions','test_native_workspace_transaction.py',None),('custom-engine-builder','test_custom_engine.py',None),('engine-profile-evidence','test_engine_profiles.py',None),('custom-export-guard','test_custom_export_guard.py',None),('binary-source-reader','test_binary_sources.py',None),('workspace-transactions','test_workspace_transaction.py',None),('contract-evidence','test_contract_evidence.py',None)]
        for name,script,key in cases:
            env={**fixture.env,'CARGO_NET_OFFLINE':'true'}
            if key:env[key]=str(root/('regression-'+name))
            execute(name,script,env=env)
            checks[name]='pass'
            if key:retire_native_copies(root/('regression-'+name))
        reports['regression']={'status':'pass','provenance':fixture.provenance,'checks':checks}
        write_json(root/'regression-result.json',reports['regression'])
        result=evaluate(policy,package_sha,reports)
        result.update(archives=audits,previous_baseline=baseline,source_sha=os.environ.get('GITHUB_SHA','local-working-tree'),
                      reports={key:str((root/key/'result.json').relative_to(root)) for key in reports if key!='regression'})
        write_json(root/'qualification.json',result)
        # This projection is approved only by the complete candidate policy,
        # never by a subset of reports. It deliberately adds no human or
        # per-contract attestation for stable promotion.
        host_arch=platform.machine().lower()
        native=sys.platform=='linux' and host_arch in ['x86_64','amd64']
        profile={'schema':1,'status':'pass' if result['status']=='qualified' and native else 'blocked',
                 'source_sha':result['source_sha'],'archive_sha256':package_sha,
                 'godot':fixture.provenance['godot'],'rust':fixture.provenance['rust'],
                 'target':{'os':'linux','arch':'x86_64'},'execution':{'native':native,'os':sys.platform,'arch':host_arch},
                 'checks':{name:result['status']=='qualified' for name in ['bootstrap','rendered-editor','upgrade','rollback','native-debugger','export-debug','export-release','gui-export-failure','cli-export-failure']},
                 'artifacts':[{'name':row['archive'],'sha256':row['sha256'],'bytes':next((fixture.root/'dist').glob(row['archive'])).stat().st_size} for row in audits],
                 'qualification_sha256':hashlib.sha256((root/'qualification.json').read_bytes()).hexdigest()}
        matrix=json.loads((source/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
        probe_policy=json.loads((source/'ci/contract-probes.json').read_text(encoding='utf-8'))
        release_policy=json.loads((source/'ci/release-policy.json').read_text(encoding='utf-8'))
        required_probes = {name for contract in probe_policy['contracts'].values()
                           for name in contract['probes'].get('linux-x86_64', [])}
        profile['validated_contracts'] = collect_contracts(root, fixture, source, required_probes)
        profile['contract_evidence_verified']=True
        profile['contract_evidence_file']='contract-evidence.json'
        write_json(root/'platform-result.json',profile)
        from release_readiness import evaluate as readiness
        release_policy=json.loads((source/'ci/release-policy.json').read_text(encoding='utf-8'))
        matrix=json.loads((source/'ci/script-contract-matrix.json').read_text(encoding='utf-8'))
        evidence={'linux-x86_64':profile}
        candidate=readiness(release_policy,result['source_sha'],package_sha,evidence,matrix,[],['linux-x86_64'])
        stable=readiness(release_policy,result['source_sha'],package_sha,evidence,matrix,[],['linux-x86_64'],True)
        write_json(root/'candidate-readiness.json',candidate)
        write_json(root/'stable-readiness.json',stable)
        if candidate['status']!='ready':raise RuntimeError('Candidate platform readiness blocked: '+str(candidate['failures']))
        print(json.dumps(result,indent=2),flush=True)
        if result['status']!='qualified':raise SystemExit(1)
    except Exception as error:
        write_json(root/'qualification.json',{'status':'blocked','error':str(error),'completed_reports':list(reports),'archives':audits})
        raise

if __name__=='__main__':main()
