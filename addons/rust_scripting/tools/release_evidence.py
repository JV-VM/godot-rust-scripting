"""Fail-closed Linux qualification policy and source-package audit."""
from __future__ import annotations
import hashlib
import posixpath
import re
import stat
import tomllib
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

PREFIX='addons/rust_scripting/'


def audit_archive(path: Path) -> dict:
    errors=[]
    with ZipFile(path) as archive:
        names=archive.namelist();members=set(names)
        if len(names)!=len(members):errors.append('duplicate ZIP entries')
        if archive.testzip() is not None:errors.append('ZIP integrity check failed')
        for item in archive.infolist():
            parts=PurePosixPath(item.filename).parts
            if not parts or item.filename.startswith('/') or '..' in parts or '\\' in item.filename:
                errors.append('unsafe path '+item.filename);continue
            if stat.S_IFMT(item.external_attr>>16)==stat.S_IFLNK:errors.append('symlink '+item.filename)
            if item.filename!='install_rust_scripting.py' and not item.filename.startswith(PREFIX):errors.append('unexpected asset root '+item.filename)
            if set(parts)&{'target','staged','export','__pycache__','.godot','.git','.codex'}:errors.append('build/agent artifact '+item.filename)
            if item.filename.endswith(('.so','.dll','.dylib','.a','.pyc','.pdb','.gdextension')) or parts[-1] in {'generated.rs','script_map.json','Cargo.lock','.install-generation'}:errors.append('generated/native artifact '+item.filename)
            if item.filename.endswith('.md'):
                text=archive.read(item.filename).decode('utf-8')
                for target in re.findall(r'\[[^\]]*\]\(([^)]+)\)',text):
                    target=target.strip().split('#',1)[0]
                    if not target or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',target):continue
                    target=target.removeprefix('<').removesuffix('>')
                    resolved=posixpath.normpath(posixpath.join(posixpath.dirname(item.filename),target))
                    if resolved not in members and not any(n.startswith(resolved.rstrip('/')+'/') for n in members):errors.append('broken link '+item.filename+' -> '+target)
            if parts[-1]=='Cargo.toml':
                def inspect(value):
                    if isinstance(value,dict):
                        if 'path' in value:
                            target=str(value['path']);resolved=posixpath.normpath(posixpath.join(posixpath.dirname(item.filename),target,'Cargo.toml'))
                            if target.startswith('/') or not resolved.startswith(PREFIX) or resolved not in members:errors.append('external Cargo path '+item.filename+' -> '+target)
                        for child in value.values():inspect(child)
                    elif isinstance(value,list):
                        for child in value:inspect(child)
                inspect(tomllib.loads(archive.read(item.filename).decode()))
        for required in ['plugin.cfg','docs/ROADMAP.md','docs/RELIABILITY_PLAN.md','ci/validation.Cargo.lock']:
            if PREFIX+required not in members:errors.append('missing '+required)
    return {'status':'fail' if errors else 'pass','archive':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'errors':errors,'entries':len(names)}


def evaluate(policy: dict, archive_sha: str, reports: dict) -> dict:
    failures=[]
    def require(condition, message):
        if not condition:failures.append(message)
    for name,report in reports.items():
        require(report.get('status')=='pass',name+': report did not pass')
        provenance=report.get('provenance',{})
        require(provenance.get('archive_sha256')==archive_sha,name+': evidence belongs to a different source archive')
        require(provenance.get('godot')==policy['godot'],name+': wrong Godot version')
        require(str(provenance.get('rust','')).startswith(policy['rust_prefix']),name+': wrong Rust version')
    runtime=reports.get('runtime',{})
    require(runtime.get('iterations',0)>=policy['runtime_iterations'],'runtime: too few iterations')
    require(runtime.get('repetitions',0)>=policy['runtime_repetitions'],'runtime: too few process repetitions')
    rows=runtime.get('records',[])
    for profile in policy['runtime_profiles']:
        for mode in policy['runtime_modes']:
            cases=[r for r in rows if r.get('profile')==profile and r.get('mode')==mode]
            require(len({r.get('repeat') for r in cases})>=policy['runtime_repetitions'],f'runtime: missing repetitions {profile}/{mode}')
            require(all(r.get('iterations',0)>=policy['runtime_iterations'] and r.get('shutdown_joined') and r.get('pool_drained') and r.get('futures_drained') and r.get('live_baseline')==1 for r in cases),f'runtime: lifetime/shutdown failure {profile}/{mode}')
    for display in policy['editor_displays']:
        report=reports.get('editor-'+display,{})
        m=report.get('metrics',{});config=m.get('config',{})
        require(report.get('display')==display,'editor: missing '+display+' execution')
        for field,minimum in [('files',policy['editor_files']),('samples',policy['editor_samples_per_kind']),('burst',policy['editor_burst']),('recoveries',policy['editor_recoveries'])]:
            require(config.get(field,0)>=minimum,f'editor-{display}: insufficient {field}')
        for field,limit in [('periodic_scan_ms',policy['max_periodic_scan_p99_ms']),('completion_call_ms',policy['max_completion_call_p99_ms']),('completion_ms',policy['max_warm_completion_p99_ms']),('diagnostic_ms',policy['max_diagnostic_p99_ms'])]:
            values=m.get(field,{})
            minimum=policy['editor_samples_per_kind']*(1 if field=='periodic_scan_ms' else 2)
            require(values.get('samples',0)>=minimum,f'editor-{display}: insufficient samples {field}')
            require(isinstance(values.get('p99'),(int,float)) and 0<=values.get('p99',-1)<=limit,f'editor-{display}: {field} p99 exceeds {limit}ms')
        before=m.get('rss_before_burst_kib',-1);after=m.get('rss_after_burst_kib',-1)
        require(before>0 and after>0 and after-before<=policy['max_rss_growth_kib'],f'editor-{display}: missing RSS evidence or growth exceeds limit')
        snapshot=m.get('after_burst',{});requests=snapshot.get('requests',{})
        require(requests.get('pending')==0 and requests.get('peak_pending',65)<=64 and snapshot.get('completion_contexts',33)<=32,f'editor-{display}: unbounded/outstanding requests')
        require(m.get('duplicate_requests',5)<=4 and m.get('incremental_detection') and m.get('recoveries',0)>=policy['editor_recoveries'],f'editor-{display}: coalescing/scanning/recovery failed')
    for display in policy.get('editor_action_displays',[]):
        report=reports.get('editor-actions-'+display,{})
        metrics=report.get('metrics',{})
        require(report.get('display')==display,'editor-actions: missing '+display)
        for key,limit in [('call_p99_ms',policy['max_editor_action_call_p99_ms']),('heartbeat_p99_ms',policy['max_editor_heartbeat_p99_ms']),('restart_call_ms',policy['max_analyzer_restart_call_ms'])]:
            value=metrics.get(key)
            require(isinstance(value,(int,float)) and 0<=value<=limit,f'editor-actions-{display}: missing/exceeded {key}')
        for check in policy['editor_action_checks']:
            require(metrics.get(check) is True,f'editor-actions-{display}: missing {check}')
        require(len(metrics.get('scenarios',[]))>=11,f'editor-actions-{display}: incomplete UI/fault scenarios')
    for name,contract in policy.get('integration_contracts',{}).items():
        report=reports.get(name,{})
        require(report.get('status')=='pass',name+': missing integration contract evidence')
        for key,value in contract.items():
            if key=='checks':
                for check in value:require(check in report.get('checks',[]),name+': missing '+check)
            else:require(report.get(key)==value,name+': missing '+key+' evidence')
    if 'debugger_versions' in policy:
        require(reports.get('iteration',{}).get('debugger') in policy['debugger_versions'],'iteration: unpinned native debugger backend')
    if 'workload_repetitions' in policy:
        workloads=reports.get('workloads',{})
        require(workloads.get('repetitions',0)>=policy['workload_repetitions'],'workloads: insufficient repetitions')
        require(bool(workloads.get('hardware',{}).get('cpu')),'workloads: missing CPU provenance')
        rows=workloads.get('records',[])
        for profile in policy['workload_profiles']:
            for language in ['rust','gdscript']:
                for mode in ['individual','batch']:
                    cases=[r for r in rows if r.get('profile')==profile and r.get('language')==language and r.get('mode')==mode]
                    require(len(cases)>=16*policy['workload_repetitions'],f'workloads: incomplete {profile}/{language}/{mode}')
                    require(all(r.get('samples',0)==128 and r.get('completed_frames')==144 and 0<=r.get('p99_us',-1)<=policy['workload_cpu_p99_limit_us'] for r in cases),'workloads: sample/budget regression')
        worker_rows=workloads.get('worker_summaries',[])
        require(len(worker_rows)>=24 and all(r.get('samples',0)>=100 and 0<=r.get('p99_us',-1)<=500000 for r in worker_rows),'workloads: worker latency/sample regression')
        runtime_rows=reports.get('runtime',{}).get('records',[])
        require(bool(runtime_rows) and all(isinstance(r.get('seed'),int) and len(r.get('trace',[]))>=policy['runtime_iterations'] for r in runtime_rows),'runtime: missing replay seed/trace')
    packages=reports.get('packages',{})
    for kind in ['install','godot']:
        rows=[r for r in packages.get('records',[]) if r.get('zip')==kind and r.get('source_only') and r.get('editor_ready')]
        require(len({r.get('repeat') for r in rows})>=policy['install_repetitions_per_zip'],'packages: missing '+kind+' repetitions')
    if policy['require_previous_release_upgrade']:
        require(packages.get('previous_version')==policy['previous_version'],'packages: missing expected previous-release baseline')
        require(packages.get('previous_version')!=packages.get('candidate_version'),'packages: upgrade must cross versions')
        require(all(packages.get(field) for field in ['upgrade_preserved_user_data','failed_upgrade_preserved_binary','interrupted_build_recovered']),'packages: upgrade/recovery conditions incomplete')
    if policy['require_full_regression']:
        checks=reports.get('regression',{}).get('checks',{})
        for name in policy['regression_checks']:require(checks.get(name)=='pass','regression: missing '+name)
    return {'status':'blocked' if failures else 'qualified','profile':policy['profile'],'failures':failures,
            'archive_sha256':archive_sha,'policy':policy,'scope':'Linux x86_64, Godot 4.7.2; experimental features remain opt-in/unqualified'}
