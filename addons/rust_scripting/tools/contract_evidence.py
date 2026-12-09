#!/usr/bin/env python3
"""Build and verify per-contract proof files without inventing missing coverage."""
from __future__ import annotations
import argparse, hashlib, json, re
from pathlib import Path

from engine_profiles import project_matrix,godot_version,engine_spec,check_engine_report,check_build_record,mandatory_contracts

ADDON=Path(__file__).resolve().parents[1]

def encoded(value):return (json.dumps(value,indent=2,sort_keys=True)+'\n').encode()
def sha(data):return hashlib.sha256(data).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8'))

def safe_file(root,relative):
    path=Path(relative)
    if path.is_absolute() or any(part in ['.','..'] for part in path.parts):raise ValueError('Unsafe proof path')
    full=root/path
    if full.is_symlink() or not full.resolve().is_relative_to(root.resolve()) or not full.is_file():raise ValueError('Missing/unsafe proof file: '+relative)
    return full

def build(root,source,archive,profile,reports,matrix,probes,policy,*,schema=2):
    root=Path(root).resolve()
    if not re.fullmatch('[a-f0-9]{40}',source) or not re.fullmatch('[a-f0-9]{64}',archive):raise ValueError('Immutable source and archive hashes required')
    spec=policy['profiles'][profile]
    matrix=project_matrix(matrix,policy,profile)
    required=mandatory_contracts(matrix,profile)
    rows={row['id']:row for row in matrix['rows']}
    claims={};inputs={};errors=[]
    for name,relative in sorted(reports.items()):
        path=safe_file(root,relative);report=read(path);provenance=report.get('provenance',{})
        inputs[name]={'path':relative,'sha256':sha(path.read_bytes())}
        host={'darwin':'macos','win32':'windows'}.get(provenance.get('host_os'),provenance.get('host_os'))
        arch={'aarch64':'arm64','AMD64':'x86_64'}.get(provenance.get('host_arch'),provenance.get('host_arch'))
        if report.get('status')!='pass' or provenance.get('source_sha')!=source or provenance.get('archive_sha256')!=archive or provenance.get('godot')!=godot_version(policy,profile) or not provenance.get('rust','').startswith(policy['rust_prefix']) or host!=spec['os'] or arch!=spec['arch']:
            errors.append(name+': failed, stale, foreign or unpinned report');continue
        engine_errors=check_engine_report(policy,profile,report)
        optional=engine_spec(policy,profile)
        if optional:
            evidence=report.get('engine_evidence',{})
            try:
                record_path=Path(relative).parent / evidence['file']
                record_file=safe_file(root,record_path.as_posix())
                if sha(record_file.read_bytes())!=evidence['sha256'] or not check_build_record(optional,provenance,read(record_file)):
                    engine_errors.append('optional engine build record mismatch')
            except (ValueError,KeyError,OSError):engine_errors.append('missing/unsafe optional engine build record')
        if engine_errors:
            errors.append(name+': '+', '.join(engine_errors));continue
        checks=report.get('checks',[])
        observed={key for key,value in checks.items() if value is True} if isinstance(checks,dict) else set(checks)
        for assertion in report.get('contract_assertions',[]):
            identity=assertion.get('id');rule=probes['contracts'].get(identity)
            if identity not in rows or not rule or name not in rule.get('probes',{}).get(profile,[]):
                errors.append(name+': undeclared/unreviewed contract assertion '+str(identity));continue
            # A profile may review a narrower supported scope than another profile.
            declared=set(rule.get('profile_checks',{}).get(profile,rule['checks']))
            scoped=rule.get('probe_checks')
            expected_probes=rule['probes'][profile]
            if scoped is not None and (not isinstance(scoped,dict) or not set(expected_probes).issubset(scoped) or set().union(*(set(scoped[probe]) for probe in expected_probes))!=declared):
                errors.append(name+': invalid/incomplete per-probe check policy '+identity);continue
            necessary=set(scoped[name]) if scoped is not None else declared
            if not necessary.issubset(declared):
                errors.append(name+': unreviewed per-probe checks '+identity);continue
            necessary |= set(rule.get('additional_profile_checks', {}).get(profile, []))
            if rule.get('native_observation') and (type(assertion.get('observed_calls')) is not int or assertion['observed_calls']<=0):
                errors.append(name+': positive native observation required '+identity);continue
            if assertion.get('status')!='pass' or assertion.get('delivery')!=rule['delivery'] or not necessary.issubset(set(assertion.get('checks',[]))) or not necessary.issubset(observed):
                errors.append(name+': incomplete/incorrect contract assertion '+identity);continue
            if 'observed_calls' in assertion and (type(assertion['observed_calls']) is not int or assertion['observed_calls']<=0):
                errors.append(name+': native entry was not observed '+identity);continue
            claims.setdefault(identity,{})[name]={'report':relative,'sha256':inputs[name]['sha256'],'delivery':rule['delivery'],'checks':sorted(necessary)}
    validated=[];partial=[];files={}
    for identity,observations in sorted(claims.items()):
        expected=set(probes['contracts'][identity]['probes'][profile])
        if not expected.issubset(observations):continue
        proof={'schema':1,'id':identity,'source_sha':source,'archive_sha256':archive,'profile':profile,'observations':{name:observations[name] for name in sorted(expected)}}
        content=encoded(proof);path='contracts/'+sha(identity.encode())[:24]+'.json';files[path]=content
        row={'id':identity,'status':'pass','source_sha':source,'archive_sha256':archive,'evidence_sha256':sha(content),'evidence_file':path}
        if rows[identity]['status'] in ['implemented','validated']:validated.append(row)
        else:partial.append({**row,'status':'partial','implementation_status':rows[identity]['status']})
    proven={row['id'] for row in validated}
    missing=sorted(required-proven)
    coverage={
        'mandatory_total':len(required), 'individually_validated':len(required & proven),
        'implemented_without_proof':sum(rows[key]['status'] in ['implemented','validated'] for key in missing),
        'blocked':sum(rows[key]['status']=='blocked' for key in missing),
        'partial':sum(rows[key]['status']=='partial' for key in missing),
        'not_implemented':sum(rows[key]['status']=='not_implemented' for key in missing),
    }
    book={'schema':schema,'status':'blocked' if errors else ('partial' if missing else 'complete'),'source_sha':source,'archive_sha256':archive,'profile':profile,
          'matrix_sha256':sha(encoded(matrix)),'probe_policy_sha256':sha(encoded(probes)),'reports':inputs,'validated_contracts':validated,'partial_contracts':partial,'missing_contracts':missing,'errors':errors}
    if schema>=2:book['coverage']=coverage
    return book,files

def collect(output,source,archive,profile,reports,matrix,probes,policy):
    output=Path(output);root=output.parent.resolve();root.mkdir(parents=True,exist_ok=True)
    relative={name:str(Path(path).resolve().relative_to(root).as_posix()) for name,path in reports.items()}
    book,files=build(root,source,archive,profile,relative,matrix,probes,policy)
    for name,content in files.items():
        path=root/name;path.parent.mkdir(exist_ok=True)
        if path.is_symlink() or path.parent.is_symlink() or not path.resolve().is_relative_to(root):raise ValueError('Unsafe contract proof destination')
        path.write_bytes(content)
    output.write_bytes(encoded(book))
    return book

def verify(path,source,archive,profile,matrix,probes,policy):
    path=Path(path).resolve();book=read(path)
    if book.get('schema') not in (1,2) or book.get('source_sha')!=source or book.get('archive_sha256')!=archive or book.get('profile')!=profile:raise ValueError('Foreign/stale contract evidence book')
    reports={name:row['path'] for name,row in book['reports'].items()}
    expected,files=build(path.parent,source,archive,profile,reports,matrix,probes,policy,schema=book['schema'])
    if book!=expected or book['errors']:raise ValueError('Contract evidence book was changed or contains invalid proofs')
    for name,content in files.items():
        if safe_file(path.parent,name).read_bytes()!=content:raise ValueError('Contract proof content/hash mismatch: '+name)
    return book['validated_contracts']

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source-sha',required=True);p.add_argument('--archive-sha256',required=True);p.add_argument('--profile',required=True)
    p.add_argument('--report',action='append',default=[],help='reviewed-probe-name=result.json');p.add_argument('--output',type=Path,required=True);p.add_argument('--require-complete',action='store_true');a=p.parse_args()
    book=collect(a.output,a.source_sha,a.archive_sha256,a.profile,dict(v.split('=',1) for v in a.report),read(ADDON/'ci/script-contract-matrix.json'),read(ADDON/'ci/contract-probes.json'),read(ADDON/'ci/release-policy.json'))
    print(json.dumps({'status':book['status'],'validated':len(book['validated_contracts']),'partial':len(book['partial_contracts']),'missing':len(book['missing_contracts']),'errors':book['errors']},indent=2))
    return int(bool(book['errors']) or (a.require_complete and book['status']!='complete'))
if __name__=='__main__':raise SystemExit(main())
