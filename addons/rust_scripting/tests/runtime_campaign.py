#!/usr/bin/env python3
"""Repeat runtime lifetime/worker scenarios in individual and opt-in batch modes."""
from pathlib import Path
import argparse
import json
import re
import sys
from qualification_common import Fixture, write_json
from runtime_campaign_sources import ACTOR, RESOURCE, PROBE
from worker_contract_sources import SOURCE as WORKER
from lifetime_contract_sources import SOURCES as LIFETIME


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--iterations',type=int,default=128)
    parser.add_argument('--repetitions',type=int,default=3)
    parser.add_argument('--seed',type=int,default=6060801)
    args=parser.parse_args()
    if args.iterations<1 or args.repetitions<1:parser.error('counts must be positive')
    fixture=Fixture(args.output)
    records=[]
    try:
        for name,source in {'actor.rs':ACTOR,'resource.rs':RESOURCE,'worker.rs':WORKER,'setter.rs':LIFETIME['setter.rs'],'probe.gd':PROBE,
                            'replacement.tscn':'[gd_scene format=3]\n[node name="Replacement" type="Node"]\n'}.items():fixture.write(name,source)
        fixture.build()
        prefixes=[('debug',[fixture.godot,'--headless','--path',str(fixture.project),'--script','res://probe.gd'])]
        if fixture.env.get('GODOT_EXPORT_RELEASE_TEMPLATE'):
            runner=PROBE.replace('extends SceneTree','extends Node').replace('func _initialize():','func _ready():').replace('root.','get_tree().root.').replace('await process_frame','await get_tree().process_frame')
            for method in ['quit','change_scene_to_file']:
                runner=re.sub(r'(?<![.\w])'+method+r'\(', 'get_tree().'+method+'(', runner)
            runner=re.sub(r'(?<![.\w])current_scene','get_tree().current_scene',runner)
            binary=fixture.export(runner)
            prefixes.append(('release',[str(binary),'--headless']))
        for profile,prefix in prefixes:
            for batch in ['individual','batch']:
                for repeat in range(args.repetitions):
                    name=f'{profile}-{batch}-{repeat}'
                    shutdown=fixture.root/(name+'.shutdown')
                    output=fixture.run(name,[*prefix,'--',str(args.iterations),batch,str(shutdown),str(args.seed+repeat)],timeout=120)
                    rows=[json.loads(line.split(':',1)[1]) for line in output.splitlines() if line.startswith('RUNTIME_CAMPAIGN_JSON:')]
                    errors=[line for line in output.splitlines() if line.startswith(('ERROR:', 'SCRIPT ERROR:'))]
                    faults=(args.iterations+7)//8
                    allowed=lambda line: 'expected setter panic' in line or 'expected worker panic' in line or line.startswith('ERROR: [panic ')
                    if any(not allowed(line) for line in errors):
                        raise RuntimeError(name+': unexpected Godot error: '+str(errors[-5:]))
                    if sum(line.startswith('ERROR: Rust setter counter panicked:') for line in errors)!=faults or sum(line.startswith('ERROR: Rust worker panicked') for line in errors)!=faults or sum(line.startswith('ERROR: [panic ') for line in errors)!=2*faults:
                        raise RuntimeError(name+': panic diagnostics did not match injected failures')
                    if len(rows)!=1 or rows[0]['iterations']!=args.iterations or not rows[0]['pool_drained'] or rows[0].get('seed')!=args.seed+repeat or len(rows[0].get('trace',[]))!=args.iterations:
                        raise RuntimeError(name+': missing campaign evidence')
                    if not shutdown.exists() or shutdown.read_text(encoding='utf-8')!='joined-cancelled':raise RuntimeError(name+': shutdown did not cancel/join worker')
                    records.append({'profile':profile,'mode':batch,'repeat':repeat,**rows[0],'shutdown_joined':True})
                    print(name,'PASS',flush=True)
        write_json(fixture.root/'result.json',{'status':'pass','provenance':fixture.provenance,'iterations':args.iterations,'repetitions':args.repetitions,'records':records})
    except Exception as error:
        write_json(fixture.root/'result.json',{'status':'fail','error':str(error),'records':records})
        raise

if __name__=='__main__':main()
