#!/usr/bin/env python3
"""Separate compute, API, signals, resources, allocations, conversion and dispatch."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import re
from qualification_common import Fixture,write_json
from workload_sources import CORE,ADAPTER,GD,PROBE

NAMES=['calculation','ai-hfsm','node-api','signals','resources','allocations','variant','dispatch']


def stats(samples):
    values=sorted(samples)
    if len(values)<100:raise RuntimeError('Insufficient frame samples')
    return {'mean_us':statistics.mean(values),'median_us':statistics.median(values),
            'p95_us':values[int((len(values)-1)*.95)],'p99_us':values[int((len(values)-1)*.99)],'samples':len(values)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--repetitions',type=int,default=3)
    args=parser.parse_args()
    if args.repetitions<1:parser.error('repetitions must be positive')
    f=Fixture(args.output);records=[];checks=[];workers=[]
    try:
        f.write('core/Cargo.toml','[package]\nname="workload_core"\nversion="0.1.0"\nedition="2024"\n')
        f.write('core/src/lib.rs',CORE);f.write('workload.rs',ADAPTER);f.write('workload.gd',GD);f.write('probe.gd',PROBE)
        f.run('sync',[sys.executable,str(f.addon/'rust/sync_libraries.py'),'--project',str(f.project)])
        f.run('pure-core-tests',['cargo','test','--offline','--manifest-path',str(f.project/'core/Cargo.toml')],timeout=120)
        f.build()
        profiles=[('debug',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])]
        if f.env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            runner=PROBE.replace('extends SceneTree','extends Node',1).replace('func _initialize():','func _ready():').replace('root.','get_tree().root.').replace('await process_frame','await get_tree().process_frame').replace('quit(', 'get_tree().quit(')
            binary=f.export(runner);profiles.append(('release',[str(binary),'--headless']))
        for profile,prefix in profiles:
            for repeat in range(args.repetitions):
                for mode in (['individual','batch'] if repeat%2==0 else ['batch','individual']):
                    text=f.run(f'{profile}-{mode}-{repeat}',prefix,env={**f.env,'WORKLOAD_MODE':mode,'WORKLOAD_START_PHASE':'frame' if repeat%2 else 'deferred'},timeout=180)
                    errors=[line for line in text.splitlines() if line.startswith(('ERROR:','SCRIPT ERROR:'))]
                    if errors:raise RuntimeError(str(errors[:4]))
                    rows=[json.loads(line.split(':',1)[1]) for line in text.splitlines() if line.startswith('WORKLOAD_JSON:')]
                    if len(rows)!=1 or len(rows[0]['records'])!=32:raise RuntimeError('Missing workload output')
                    for worker in rows[0].get('workers',[]):
                        workers.append({**worker,'profile':profile,'mode':mode,'repeat':repeat})
                    for row in rows[0]['records']:
                        values=row.pop('samples_us')
                        if row.get('completed_frames')!=144 or len(values)!=128:raise RuntimeError('Workload did not finish exactly 144 callbacks / 128 measured samples')
                        summary=stats(values)
                        # A catastrophic CPU regression blocks qualification; relative wins remain hardware-specific.
                        if summary['p99_us']>100000:raise RuntimeError('Frame CPU p99 exceeds 100ms fixture budget')
                        records.append({**row,'profile':profile,'mode':mode,'repeat':repeat,'name':NAMES[row['workload']],**summary})
        # All variants must compute the same results for the same deterministic frame count.
        for kind in range(8):
            for count in [32,256]:
                group=[r for r in records if r['workload']==kind and r['nodes']==count]
                expected={(r['checksum'],r['positions'],r['signals']) for r in group}
                if len(expected)!=1:raise RuntimeError(f'Behavior mismatch {NAMES[kind]}/{count}: {expected}')
        if len(workers)!=len(profiles)*args.repetitions*2*6:raise RuntimeError('Missing worker measurements')
        for count in [1,8,64]:
            if len({r['checksum'] for r in workers if r['jobs']==count})!=1:raise RuntimeError('Worker checksum mismatch')
        checks+=['completed-frame-count']
        if args.repetitions>=2:checks.append('early-late-entry')
        checks+=['worker-equivalence','equivalent-gdscript','individual-batch-equivalence','frame-budgets']
        cpu=platform.processor()
        if Path('/proc/cpuinfo').is_file():cpu=next((line.split(':',1)[1].strip() for line in Path('/proc/cpuinfo').read_text(encoding='utf-8').splitlines() if line.startswith('model name')),cpu)
        comparisons=[]
        for profile,_ in profiles:
            for name in NAMES:
                for count in [32,256]:
                    medians={}
                    for language,mode in [('rust','individual'),('rust','batch'),('gdscript','individual')]:
                        medians[language+'-'+mode]=statistics.median(r['median_us'] for r in records if r['profile']==profile and r['name']==name and r['nodes']==count and r['language']==language and r['mode']==mode)
                    comparisons.append({'profile':profile,'name':name,'nodes':count,'median_us':medians})
        worker_summaries=[]
        for profile,_ in profiles:
            for mode in ['individual','batch']:
                for language in ['rust','gdscript']:
                    for jobs in [1,8,64]:
                        samples=[v for row in workers if row['profile']==profile and row['mode']==mode and row['language']==language and row['jobs']==jobs for v in row['samples_us']]
                        # Qualification uses 3 repetitions/120 worker latency samples. Pilots retain raw measurements.
                        if len(samples)>=100:worker_summaries.append({'profile':profile,'mode':mode,'language':language,'jobs':jobs,**stats(samples)})
        result={'status':'pass','provenance':f.provenance,'checks':checks,'hardware':{'cpu':cpu,'logical_cpus':os.cpu_count(),'platform':platform.platform()},'profiles':[p for p,_ in profiles],'repetitions':args.repetitions,'records':records,'workers':workers,'worker_summaries':worker_summaries,'comparisons':comparisons,'batch_status':'experimental; measurements do not prove universal tree-order equivalence','measurement':'CPU time between first/last process markers; excludes VSync/rendering, not whole-game FPS'}
        write_json(f.root/'result.json',result)
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'checks':checks,'error':str(error),'records':records});raise

if __name__=='__main__':main()
