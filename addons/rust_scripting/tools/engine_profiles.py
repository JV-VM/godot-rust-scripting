"""Separate engine-specific implementations and evidence; never waive contracts."""
from __future__ import annotations
import copy,re

def engine_spec(policy,profile):
    target=policy['profiles'][profile]
    key=target.get('engine_profile')
    if not key:return None
    spec=policy.get('engine_profiles',{}).get(key)
    if not spec or spec.get('id')!=key:raise ValueError('Unknown optional engine profile')
    return spec

def godot_version(policy,profile):
    spec=engine_spec(policy,profile)
    return spec['godot'] if spec else policy['godot']

def project_matrix(matrix,policy,profile):
    spec=engine_spec(policy,profile)
    if not spec:return matrix
    result=copy.deepcopy(matrix);by_id={row['id']:row for row in result['rows']}
    for identity,change in spec.get('contract_implementations',{}).items():
        if identity not in by_id or change.get('status')!='implemented' or set(change)-{'status','source','tests','note'}:
            raise ValueError('Engine profile cannot waive requirements, remove IDs or self-validate contracts')
        if not change.get('source') or not change.get('tests'):raise ValueError('Engine adaptation needs implementation and probes')
        by_id[identity].update(change)
        limit=by_id[identity].get('limit') or {}
        if by_id[identity].get('requirement')=='declared_limit' and limit.get('scope')=='stock-engine':
            # The limit describes official Godot only; this engine implements the contract.
            by_id[identity]['requirement']=limit['requirement']
    result['engine_profile']=spec['id']
    return result

def mandatory_contracts(matrix, profile):
    return {
        row['id'] for row in matrix.get('rows', [])
        if row.get('requirement', '').startswith('mandatory')
        and ('required_profiles' not in row or profile in row['required_profiles'])
    }


def check_engine_report(policy,profile,report):
    spec=engine_spec(policy,profile)
    if not spec:return []
    p=report.get('provenance',{});errors=[]
    for field,expected in [('engine_profile',spec['id']),('engine_source_commit',spec['source_commit']),('engine_patch_sha256',spec['patch_sha256'])]:
        if p.get(field)!=expected:errors.append('missing/foreign '+field)
    if not re.fullmatch('[a-f0-9]{64}',str(p.get('engine_sha256',''))):errors.append('missing optional engine binary digest')
    return errors

def check_build_record(spec,provenance,record):
    return (record.get('status')=='built-not-qualified' and record.get('profile')==spec['id']
            and record.get('source_commit')==spec['source_commit'] and record.get('source_sha256')==spec['source_sha256']
            and record.get('patch_sha256')==spec['patch_sha256'] and record.get('binary_sha256')==provenance.get('engine_sha256')
            and record.get('version')==spec['godot'])
