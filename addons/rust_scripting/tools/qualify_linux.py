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
import shutil
import subprocess
import sys
import threading

ADDON=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ADDON/'tests'))
from qualification_common import Fixture, write_json
from qualification_display import virtual_display
from release_evidence import audit_archive, evaluate


def retire_native_copies(case: Path) -> None:
    """Retire finished fixture binaries; source/log evidence and Cargo caches stay."""
    if not case.is_dir():return
    rows=[]
    # Every host's native library (and Windows debug symbols): retaining only
    # *.so let each Windows fixture keep hundreds of MB of .dll/.pdb copies.
    natives=sorted({path for pattern in ('*.so','*.dll','*.dylib','*.pdb') for path in case.rglob(pattern)})
    for path in natives:
        if path.is_symlink() or not {'staged','export'}.intersection(path.relative_to(case).parts):continue
        with path.open('rb') as file:digest=hashlib.file_digest(file,'sha256').hexdigest()
        rows.append({'path':str(path.relative_to(case)),'bytes':path.stat().st_size,'sha256':digest})
    if not rows:return
    manifest={'purpose':'Regenerable native copies of a completed fixture; not user/game files or Cargo caches.', 'state':'planned','files':rows}
    # Record every digest before deletion, including if cleanup is interrupted.
    write_json(case/'native-retention.json',manifest)
    for row in rows:(case/row['path']).unlink()
    manifest['state']='retired';write_json(case/'native-retention.json',manifest)


# Probes that most often caught regressions late in a full campaign; the
# preflight runs them (plus any probe whose script changed) before the hour.
PREFLIGHT = ('release-gate', 'path-state', 'native-cpp-consumer', 'native-buffer-guards', 'iteration',
             'resource-graph', 'parallel-group')


class Steps:
    """Runs named qualification steps.

    Official mode is fail-fast: the first failure aborts, as the gate requires.
    Diagnostic modes (keep-going, preflight, only) record every failure and
    continue; they never produce a qualified result or accepted evidence.
    """

    def __init__(self, keep_going=False, only=None, changed_scripts=()):
        self.keep_going = keep_going or only is not None
        self.only = None if only is None else set(only)
        self.changed = set(changed_scripts)
        self.failures, self.passed, self.skipped = [], [], []

    @property
    def diagnostic(self):
        return self.keep_going

    def selected(self, name, script=None):
        return self.only is None or name in self.only or (script is not None and script in self.changed)

    def run(self, name, action, script=None, always=False):
        if not always and not self.selected(name, script):
            self.skipped.append(name)
            return None
        try:
            value = action()
        except Exception as error:
            if not self.keep_going:
                raise
            print('QUALIFICATION-FAILED', name, flush=True)
            self.failures.append({'step': name, 'error': str(error)[-4000:]})
            return None
        self.passed.append(name)
        return value

    def summary(self):
        return {'mode': 'diagnostic', 'status': 'blocked' if self.failures else 'diagnostic-pass',
                'note': 'Diagnostic run: never a qualification. Rerun the official fail-fast mode for evidence.',
                'failures': self.failures, 'passed': self.passed, 'skipped': self.skipped}



def prepare_workers(root, count):
    """Isolated environments for parallel probes.

    Each worker gets its own self-contained Godot (a hardlink of the pinned
    binary, so the bytes and SHA-256 are identical) with a private editor_data;
    export templates are shared read-only. Concurrent editors therefore never
    write the same editor settings, including the user's own editor.

    Each worker also gets its own persistent Cargo target dir. Cargo derives a
    local crate's identity from its workspace-relative path, so every fixture's
    plug-in crate maps to the same artifacts; interleaved fixtures in one
    target dir would reuse each other's build scripts and libraries. A worker
    runs its fixtures one after another, which is the serial guarantee.
    Worker 0 keeps the configured (warm) CARGO_TARGET_DIR; others use
    `<CARGO_TARGET_DIR>-w<N>` so they stay warm across runs. A shared build-dir
    is not used either: unhashed cdylib outputs would overwrite each other.
    """
    godot = Path(os.environ['GODOT_BIN']).resolve()
    home = godot.parent
    target = os.environ.get('CARGO_TARGET_DIR')
    workers = []
    for index in range(count):
        base = root/'workers'/f'w{index}'
        (base/'editor_data').mkdir(parents=True)
        binary = base/godot.name
        # Windows' *_console.exe is a launcher for the sibling GUI executable.
        companions = [godot]
        if '_console' in godot.stem:
            gui = godot.with_name(godot.name.replace('_console', ''))
            if gui.is_file():
                companions.append(gui)
        for source in companions:
            try:
                os.link(source, base/source.name)
            except OSError:
                shutil.copy2(source, base/source.name)
        # Windows Godot otherwise shares %APPDATA% settings between workers; its
        # probes pass export templates explicitly, so a private profile is safe.
        if os.name == 'nt' or (home/'._sc_').exists() or (home/'_sc_').exists():
            (base/'._sc_').touch()
        templates = home/'editor_data'/'export_templates'
        if templates.is_dir():
            try:
                (base/'editor_data'/'export_templates').symlink_to(templates, target_is_directory=True)
            except OSError:
                pass  # Windows symlinks need a privilege; templates are passed explicitly.
        env = {'GODOT_BIN': str(binary)}
        if target:
            env['CARGO_TARGET_DIR'] = target if index == 0 else f'{target}-w{index}'
        else:
            env['CARGO_TARGET_DIR'] = str(base/'cargo-target')
        workers.append(env)
    return workers


def run_tasks(tasks, steps, jobs=1, workers=None):
    """Run (name, script, action(worker_env)) tasks.

    jobs == 1 keeps the historical serial order. In parallel, each running task
    holds one worker environment; in official mode the first failure stops new
    tasks and is re-raised after the running ones finish.
    """
    if jobs <= 1 or not workers:
        for name, script, action in tasks:
            steps.run(name, lambda action=action: action({}), script=script)
        return
    import queue
    from concurrent.futures import ThreadPoolExecutor, as_completed
    free = queue.Queue()
    for env in workers[:jobs]:
        free.put(env)
    stop = threading.Event()

    def work(name, script, action):
        if stop.is_set():
            return
        env = free.get()
        try:
            steps.run(name, lambda: action(env), script=script)
        except BaseException:
            stop.set()
            raise
        finally:
            free.put(env)

    error = None
    with ThreadPoolExecutor(max_workers=min(jobs, len(workers))) as pool:
        for future in as_completed([pool.submit(work, *task) for task in tasks]):
            try:
                future.result()
            except Exception as exc:
                error = error or exc
    if error:
        raise error


def run_contract_cases(root, fixture, source, reports, *, xvfb, graph_export=False, steps=None, defer=False):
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
    steps = steps or Steps()
    tasks = []
    for name, script, extra in cases:
        def case(worker, name=name, script=script, extra=extra):
            print('QUALIFICATION', name, flush=True)
            fixture.run(name, [sys.executable, str(source/'tests'/script), '--output', str(root/name),
                               *map(str, extra)], env={**canonical_env, **worker}, timeout=1200)
            reports[name] = json.loads((root/name/'result.json').read_text(encoding='utf-8'))
            if reports[name]['status'] != 'pass':
                raise RuntimeError(f'{name} reported {reports[name]["status"]}')
            retire_native_copies(root/name)
        tasks.append((name, script, case))
    if defer:
        return tasks
    run_tasks(tasks, steps)


def run_probe(fixture, source, name, script, extra=(), env=None, timeout=1200):
    print('QUALIFICATION', name, flush=True)
    return fixture.run(name, [sys.executable, str(source/'tests'/script), *map(str, extra)], timeout=timeout, env=env)


def probe_task(root, fixture, source, reports, xvfb, name, script, extra, report=None, env=None, timeout=1200, display=False):
    """A probe as a (name, script, action(worker_env)) task: run it, load its report, retire its natives."""
    report = report or name
    def action(worker):
        def launch(extra_env):
            run_probe(fixture, source, name, script, ['--output', root/report, *extra],
                      {**(env or fixture.env), **worker, **extra_env}, timeout)
        if display:
            # Each rendered probe owns an isolated X11 display (the desktop on Windows).
            screen = root/'workers'/('display-'+name)
            screen.mkdir(parents=True, exist_ok=True)
            with virtual_display(screen, xvfb) as number:
                launch({'DISPLAY': number, 'LIBGL_ALWAYS_SOFTWARE': '1', '__GLX_VENDOR_LIBRARY_NAME': 'mesa'})
        else:
            launch({})
        reports[report] = json.loads((root/report/'result.json').read_text(encoding='utf-8'))
        if reports[report]['status'] == 'pass':
            retire_native_copies(root/report)
    return (name, script, action)


AUTHORING_PROBES = [('path-state', 'path_state_smoke.py', []), ('native-profile-official', 'native_profile_smoke.py', ['--profile', 'official']),
                    ('embedded-binary', 'embedded_binary_smoke.py', []), ('embedded-editor', 'embedded_editor_smoke.py', []),
                    ('embedded-editor-binary', 'embedded_editor_smoke.py', ['--binary']), ('resource-edits-headless', 'resource_edits_smoke.py', []),
                    ('native-export-headless', 'native_export_smoke.py', []), ('authoring', 'authoring_smoke.py', []),
                    ('native-headless', 'native_runtime_smoke.py', []), ('persistence', 'persistence_smoke.py', ['--export']),
                    ('persistence-editor-headless', 'persistence_editor_smoke.py', []), ('guarded-export-headless', 'guarded_export_smoke.py', [])]
RENDERED_PROBES = [('resource-edits-x11', 'resource_edits_smoke.py'), ('native-export-x11', 'native_export_smoke.py'),
                   ('native-x11', 'native_runtime_smoke.py'), ('persistence-editor-x11', 'persistence_editor_smoke.py'),
                   ('guarded-export-x11', 'guarded_export_smoke.py')]


def independent_tasks(root, fixture, source, reports, steps, xvfb):
    """Contract, authoring and non-timing rendered probes; safe to run in parallel."""
    tasks = run_contract_cases(root, fixture, source, reports, xvfb=xvfb, graph_export=True, steps=steps, defer=True)
    # New authoring/runtime/persistence must qualify their own source, including export.
    tasks += [probe_task(root, fixture, source, reports, xvfb, name, script, extra) for name, script, extra in AUTHORING_PROBES]
    tasks += [probe_task(root, fixture, source, reports, xvfb, name, script, ['--gui'], display=True) for name, script in RENDERED_PROBES]
    return tasks

def collect_contracts(root, fixture, source, names, profile='linux-x86_64', book_name='contract-evidence.json'):
    from contract_evidence import collect, verify
    def load(name):
        return json.loads((source/'ci'/name).read_text(encoding='utf-8'))
    source_sha = fixture.provenance['source_sha']
    archive_sha = fixture.provenance['archive_sha256']
    inputs = {name: root/name/'result.json' for name in sorted(names)}
    book = root/book_name
    matrix = load('script-contract-matrix.json')
    probes = load('contract-probes.json')
    policy = load('release-policy.json')
    collect(book, source_sha, archive_sha, profile, inputs,
            matrix, probes, policy)
    return verify(book, source_sha, archive_sha, profile,
                  matrix, probes, policy)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--previous-install-zip',type=Path)
    parser.add_argument('--contracts-only', action='store_true',
                        help='Replay core/native contracts from the pinned RUST_QUALIFICATION_ARCHIVE')
    parser.add_argument('--xvfb',help='Optional Xvfb binary; an isolated display is always created')
    parser.add_argument('--keep-going',action='store_true',
                        help='Diagnostic: run every step and list all failures; never a qualification')
    parser.add_argument('--preflight',action='store_true',
                        help='Diagnostic: run only the historically fragile probes (implies --keep-going)')
    parser.add_argument('--only',action='append',default=[],
                        help='Diagnostic: comma-separated step names to run (implies --keep-going)')
    parser.add_argument('--changed-since',metavar='REF',
                        help='Diagnostic: also run steps whose test script changed since REF (implies --keep-going)')
    parser.add_argument('--jobs',type=int,default=1,
                        help='Run independent probes on N isolated workers; timing-sensitive probes still run alone')
    args=parser.parse_args()
    if args.jobs<1:parser.error('--jobs must be at least 1')
    only=set(PREFLIGHT) if args.preflight else None
    if args.only:only=(only or set())|{name for value in args.only for name in value.split(',') if name}
    changed=[]
    if args.changed_since:
        diff=subprocess.run(['git','-C',str(ADDON),'diff','--name-only',args.changed_since,'HEAD','--','tests'],
                            capture_output=True,text=True,check=True).stdout
        changed=[Path(line).name for line in diff.splitlines() if line.endswith('.py')]
        only=only or set()
    steps=Steps(args.keep_going,only,changed)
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
                           graph_export=bool(os.environ.get('GODOT_EXPORT_RELEASE_TEMPLATE')), steps=steps)
        if steps.diagnostic:
            write_json(root/'diagnostic.json',steps.summary());print(json.dumps(steps.summary(),indent=2))
            raise SystemExit(1 if steps.failures else 0)
        names = reports.keys()
        proven = collect_contracts(root, fixture, source, names)
        print(f'{len(proven)} mandatory contracts verified; targeted campaign')
        return
    if not os.environ.get('GODOT_EXPORT_RELEASE_TEMPLATE'):parser.error('release template is required')
    if not args.previous_install_zip or not args.previous_install_zip.is_file():parser.error('previous release ZIP missing')
    root=args.output.resolve();root.mkdir(parents=True,exist_ok=False)
    workers=None
    if args.jobs>1:
        workers=prepare_workers(root,args.jobs)
        # Every step, including the serial ones, uses an isolated worker editor.
        os.environ.update(workers[0])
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
        steps.run('contract-matrix',lambda:fixture.run('contract-matrix',[sys.executable,str(source/'tools/contract_matrix.py'),'--check']),always=True)
        steps.run('build',fixture.build,always=True)
        execute=lambda name,script,extra=(),env=None,timeout=1200:run_probe(fixture,source,name,script,extra,env,timeout)
        def probe(name, script, extra, **options):
            name,script,action=probe_task(root,fixture,source,reports,args.xvfb,name,script,extra,**options)
            steps.run(name,lambda:action({}),script=script)
        # Phase 1: independent probes, in parallel when --jobs > 1.
        tasks=independent_tasks(root,fixture,source,reports,steps,args.xvfb)
        run_tasks(tasks,steps,args.jobs,workers)
        # Phase 2: timing-sensitive probes run alone.
        for name,script,extra in [('iteration','iteration_smoke.py',[]),('workloads','workload_campaign.py',['--repetitions',policy['workload_repetitions']])]:
            probe(name,script,extra,timeout=1500)
        # Block 1: repeated runtime behavior and real shutdown in debug/release.
        probe('runtime-campaign','runtime_campaign.py',['--iterations',policy['runtime_iterations'],'--repetitions',policy['runtime_repetitions']],report='runtime')
        # Block 2: the same editor workload in headless and rendered X11 modes.
        common=['--files',policy['editor_files'],'--samples',policy['editor_samples_per_kind'],
                '--burst',policy['editor_burst'],'--recoveries',policy['editor_recoveries']]
        probe('editor-headless','editor_scale.py',common)
        probe('editor-actions-headless','editor_actions_smoke.py',[])
        probe('editor-x11','editor_scale.py',[*common,'--gui'],display=True)
        probe('editor-actions-x11','editor_actions_smoke.py',['--gui'],display=True)
        # Block 3: both archives, a genuine older installation, abrupt kill and
        # the existing contract regressions remain mandatory release evidence.
        probe('package-campaign','package_campaign.py',['--previous-install-zip',args.previous_install_zip.resolve(),'--repetitions',policy['install_repetitions_per_zip']],report='packages')
        checks={'contract-matrix':'pass'}
        def unit(name, command):
            def action():
                fixture.run(name,command);checks[name]='pass'
            steps.run(name,action)
        unit('rust-unit',['cargo','test','--locked','--manifest-path',str(fixture.addon/'rust/Cargo.toml'),'--lib'])
        unit('instrumentation',['cargo','test','--offline','--manifest-path',str(fixture.addon/'rust/rust_script_debug/Cargo.toml')])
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
            def regression(name=name,script=script,key=key):
                env={**fixture.env,'CARGO_NET_OFFLINE':'true'}
                if key:env[key]=str(root/('regression-'+name))
                execute(name,script,env=env)
                checks[name]='pass'
                if key:retire_native_copies(root/('regression-'+name))
            steps.run(name,regression,script=script)
        if steps.diagnostic:
            summary=steps.summary()
            write_json(root/'diagnostic.json',summary)
            # A diagnostic run is never evidence: no qualification, platform result or proof book.
            write_json(root/'qualification.json',{'status':'blocked','mode':'diagnostic','failures':summary['failures'],'completed_reports':list(reports),'archives':audits})
            print(json.dumps(summary,indent=2),flush=True)
            raise SystemExit(1 if summary['failures'] else 0)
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
