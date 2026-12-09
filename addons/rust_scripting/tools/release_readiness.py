#!/usr/bin/env python3
"""Cross-platform and stable-release gate. Missing/partial evidence never passes."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile
from release_evidence import audit_archive
from engine_profiles import engine_spec, godot_version, project_matrix, check_engine_report, check_build_record, mandatory_contracts

ADDON=Path(__file__).resolve().parents[1]


def evaluate(policy, source_sha, archive_sha, reports, matrix, acceptances, profiles, stable=False):
    failures=[]
    require_profiles=bool(profiles) and len(profiles)==len(set(profiles))
    if not require_profiles:failures.append('profiles: at least one unique qualification profile is required')
    def require(value,message):
        if not value:failures.append(message)
    require(bool(re.fullmatch('[a-f0-9]{40}',source_sha)),'source: expected immutable full commit SHA')
    require(bool(re.fullmatch('[a-f0-9]{64}',archive_sha)),'archive: expected SHA-256')
    limits=[row for row in matrix.get('rows',[]) if row.get('requirement')=='declared_limit']
    for row in limits:
        limit=row.get('limit') or {}
        require(bool(limit.get('reason')) and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(limit.get('decided',''))))
                and bool(limit.get('decided_by')) and limit.get('scope') in ('all-profiles','stock-engine'),'contracts: declared limit without an explicit decision record: '+str(row.get('id')))
    for profile in profiles:
        spec=policy['profiles'].get(profile)
        if spec is None:
            failures.append(profile+': no supported qualification policy');continue
        report=reports.get(profile,{})
        require(report.get('status')=='pass',profile+': missing or incomplete qualification')
        require(report.get('source_sha')==source_sha,profile+': stale/foreign source')
        require(report.get('archive_sha256')==archive_sha,profile+': foreign archive')
        require(report.get('godot')==godot_version(policy,profile),profile+': unpinned Godot')
        for error in check_engine_report(policy,profile,report):require(False,profile+': '+error)
        if engine_spec(policy,profile):
            require(report.get('engine_evidence_verified') is True,profile+': optional engine build evidence must be verified from its file')
        require(str(report.get('rust','')).startswith(policy['rust_prefix']),profile+': unpinned Rust')
        actual=report.get('target',{})
        require(actual.get('os')==spec['os'] and actual.get('arch')==spec['arch'],profile+': wrong target/ABI')
        execution=report.get('execution',{})
        require(execution.get('native') is True,profile+': build/cross-compilation/emulation alone is not native target execution')
        require(execution.get('os')==spec['os'] and execution.get('arch')==spec['arch'],profile+': host/target execution mismatch')
        if spec.get('physical_device'):
            require(execution.get('physical') is True and bool(execution.get('model')) and bool(execution.get('os_version')),profile+': real device/model/OS evidence required')
        checks=report.get('checks',{})
        for check in spec['required']:require(checks.get(check) is True,profile+': missing '+check)
        artifacts=report.get('artifacts',[])
        require(bool(artifacts) and all(re.fullmatch('[a-f0-9]{64}',str(a.get('sha256',''))) and a.get('bytes',0)>0 for a in artifacts),profile+': missing artifact digests')
    blockers=[]
    if stable:
        for profile in profiles:
            if profile not in policy['profiles']:continue
            projected = project_matrix(matrix,policy,profile)
            required_ids = mandatory_contracts(projected, profile)
            for row in projected.get('rows', []):
                if row['id'] in required_ids and row.get('status') not in ['implemented','validated']:
                    blockers.append({'profile':profile,'id':row['id'],'status':row.get('status'),'reason':row.get('note','')})
        require(bool(matrix.get('rows')),'contracts: missing inventory')
        require(not blockers,'contracts: mandatory gaps remain; intentional differences cannot silently waive requirements')
        # Implementation inventory is not proof. Every declared profile must
        # bind successful mandatory-contract executions to this source/archive.
        for profile in profiles:
            required_ids = mandatory_contracts(project_matrix(matrix,policy,profile), profile)
            require(reports.get(profile,{}).get('contract_evidence_verified') is True,
                    profile+': contract evidence must be verified from its proof files')
            evidence=reports.get(profile,{}).get('validated_contracts',[])
            proven={row.get('id') for row in evidence if row.get('status')=='pass'
                    and row.get('source_sha')==source_sha and row.get('archive_sha256')==archive_sha
                    and re.fullmatch('[a-f0-9]{64}',str(row.get('evidence_sha256','')))}
            missing=sorted(required_ids-proven)
            require(not missing,profile+': missing source-bound mandatory contract evidence: '+', '.join(missing))
        reviewed=[]
        for acceptance in acceptances:
            if acceptance.get('source_sha')!=source_sha or acceptance.get('archive_sha256')!=archive_sha:continue
            if acceptance.get('operator_kind')!='human' or not acceptance.get('reviewer') or acceptance.get('independent_project') is not True:continue
            if not acceptance.get('project_fingerprint') or not acceptance.get('explicit_reviewed') is True:continue
            required=['install','pure-rust','godot-rust','cargo-library','scene-resource','debug','export','upgrade','rollback']
            if not all(acceptance.get('checks',{}).get(k) is True for k in required):continue
            if not acceptance.get('evidence_sha256') or not re.fullmatch('[a-f0-9]{64}',acceptance['evidence_sha256']):continue
            reviewed.append(acceptance['reviewer'])
        require(len(set(reviewed))>=policy['stable_requires']['independent_human_acceptances'],'acceptance: independent human/project review missing; automated fixtures are not acceptance by a user')
    return {'status':'blocked' if failures else 'ready','stage':'stable' if stable else 'candidate','source_sha':source_sha,'archive_sha256':archive_sha,'profiles':profiles,'failures':failures,'mandatory_blockers':blockers,
            'declared_limits':[{'id':row.get('id'),'decided':(row.get('limit') or {}).get('decided'),'reason':(row.get('limit') or {}).get('reason')} for row in limits]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-sha',required=True);p.add_argument('--archive',type=Path,required=True)
    p.add_argument('--report',action='append',default=[],help='profile=report.json')
    p.add_argument('--profile',action='append',required=True);p.add_argument('--acceptance',action='append',type=Path,default=[])
    p.add_argument('--contract-evidence',action='append',default=[],help='profile=contract-evidence.json; all report/proof hashes are verified')
    p.add_argument('--stable',action='store_true');p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    try:
        audit=audit_archive(a.archive)
        reports={key:json.loads(Path(path).read_text(encoding='utf-8')) for key,path in (v.split('=',1) for v in a.report)}
        acceptances=[json.loads(path.read_text(encoding='utf-8')) for path in a.acceptance]
        # The tested archive owns its policy. A newer local checkout cannot weaken
        # the requirements of a previously frozen candidate.
        with zipfile.ZipFile(a.archive) as package:
            policy=json.loads(package.read('addons/rust_scripting/ci/release-policy.json'))
            matrix=json.loads(package.read('addons/rust_scripting/ci/script-contract-matrix.json'))
            probes=json.loads(package.read('addons/rust_scripting/ci/contract-probes.json')) if 'addons/rust_scripting/ci/contract-probes.json' in package.namelist() else None
    except (OSError,ValueError,KeyError,zipfile.BadZipFile) as error:
        result={'status':'blocked','stage':'stable' if a.stable else 'candidate','source_sha':a.source_sha,'profiles':a.profile,
                'failures':['Cannot validate frozen release inputs: '+str(error)],'mandatory_blockers':[]}
        a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2)+'\n', encoding='utf-8')
        print(json.dumps(result,indent=2));return 1
    for report in reports.values():
        report.pop('validated_contracts',None);report.pop('contract_evidence_verified',None);report.pop('engine_evidence_verified',None)
    proof_errors=[]
    from contract_evidence import verify, safe_file
    for item in a.report:
        try:
            profile,report_path=item.split('=',1)
            optional=engine_spec(policy,profile)
            if not optional:continue
            report=reports[profile];reference=report.get('engine_evidence',{})
            record=safe_file(Path(report_path).resolve().parent,reference['file'])
            if hashlib.sha256(record.read_bytes()).hexdigest()!=reference['sha256'] or not check_build_record(optional,report.get('provenance',{}),json.loads(record.read_text(encoding='utf-8'))):
                raise ValueError('Optional engine build record mismatch')
            reports[profile]['engine_evidence_verified']=True
        except (ValueError,KeyError,OSError) as error:proof_errors.append('engine evidence: '+str(error))
    for item in a.contract_evidence:
        try:
            profile,path=item.split('=',1)
            if profile not in reports or probes is None:raise ValueError('Profile report or frozen contract proof policy missing')
            reports[profile]['validated_contracts']=verify(Path(path),a.source_sha,audit['sha256'],profile,matrix,probes,policy)
            reports[profile]['contract_evidence_verified']=True
        except (ValueError,KeyError,OSError) as error:proof_errors.append('contract evidence: '+str(error))
    result=evaluate(policy,a.source_sha,audit['sha256'],reports,matrix,acceptances,a.profile,a.stable)
    if audit['status']!='pass':result['status']='blocked';result['failures']+=audit['errors']
    if proof_errors:result['status']='blocked';result['failures']+=proof_errors
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2)+'\n', encoding='utf-8')
    print(json.dumps(result,indent=2));return 0 if result['status']=='ready' else 1

if __name__=='__main__':sys.exit(main())
