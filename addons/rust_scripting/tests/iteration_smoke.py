#!/usr/bin/env python3
"""F06 real Cargo freshness and F07 real owned Rust/Godot native debugging."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import time
from qualification_common import Fixture, write_json
from iteration_sources import CORE, ADAPTER, SCENE
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_debugger import Session


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();f=Fixture(args.output);trace=[];checks=[]
    session=None
    try:
        f.write('core/Cargo.toml','[package]\nname="debug_core"\nversion="0.1.0"\nedition="2024"\n')
        f.write('core/src/lib.rs',CORE);f.write('adapter.rs',ADAPTER);f.write('main.tscn',SCENE)
        f.write('exit.gd','extends Node\nfunc _ready():get_tree().create_timer(2.0).timeout.connect(get_tree().quit)\n')
        f.config += 'run/main_scene="res://main.tscn"\n'
        f.write('project.godot',f.config)
        f.run('sync',[sys.executable,str(f.addon/'rust/sync_libraries.py'),'--project',str(f.project)])
        for name in ['cold','no-change','incremental','after-change','staging-only']:
            if name=='incremental':f.write('adapter.rs',ADAPTER+'\n// changed\n')
            if name=='staging-only':f.write('addons/rust_scripting/rust/staged/debug/unrelated.txt','not a compiler input')
            out=f.run(name,[sys.executable,str(f.addon/'rust/build_editor.py'),'--json'],timeout=600)
            rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
            artifacts=[row for row in rows if row.get('reason')=='compiler-artifact' and row.get('target',{}).get('name')=='godot_rust_scripting' and 'cdylib' in row['target']['kind']]
            if len(artifacts)!=1:raise RuntimeError(name+': missing Cargo artifact')
            expected=name in ['no-change','after-change','staging-only']
            if artifacts[0]['fresh']!=expected:raise RuntimeError(name+': unexpected Cargo freshness')
            trace.append({'build':name,'fresh':expected,'seconds':f.commands[-1]['seconds']})
        checks.append('cargo-freshness')
        import shutil
        shutil.copy2(f.addon/'rust_scripting.gdextension.template',f.addon/'rust_scripting.gdextension')
        f.run('import',[f.godot,'--headless','--editor','--path',str(f.project),'--import'])
        events=[]
        def emit(event):
            events.append(event);trace.append(event)
        session=Session(f.project,f.godot,os.environ.get('RUST_SCRIPTING_GDB','gdb'),emit);session.start()
        line=CORE.splitlines().index(next(l for l in CORE.splitlines() if 'BREAK_CORE' in l))+1
        adapter_line=ADAPTER.splitlines().index(next(l for l in ADAPTER.splitlines() if 'BREAK_ADAPTER' in l))+1
        session.request({'op':'panic-breakpoint'})
        session.breakpoint('res://adapter.rs',adapter_line);session.breakpoint('res://core/src/lib.rs',line)
        def stop():
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                session.pump()
                hits=[event for event in events if event.get('event')=='stopped']
                if hits:
                    hit=hits[-1];events.clear();return hit
                time.sleep(.01)
            raise RuntimeError('Native breakpoint did not stop')
        def request(op,**kwargs):return session.request({'op':op,'epoch':session.epoch,**kwargs})
        request('launch');hit=stop()
        if hit.get('frame',{}).get('original')!='res://adapter.rs':raise RuntimeError('Original/mirror mapping failed: '+str(hit))
        checks.append('adapter-breakpoint')
        request('next');hit=stop()
        if hit.get('frame',{}).get('original')!='res://core/src/lib.rs':
            request('continue');hit=stop()
        if hit['frame']['original']!='res://core/src/lib.rs':raise RuntimeError('Pure crate breakpoint failed')
        actor=request('watch',expression='actor');children=request('children',name=actor['name'])
        values=request('watch',expression='values')
        locals_=request('locals');stack=request('stack',thread=int(hit['thread-id']));modules=request('modules')
        if 'health' not in json.dumps(children) or '41' not in json.dumps(children):raise RuntimeError('Struct inspection failed: '+str(children))
        mode=request('watch',expression='actor.mode');mode_children=request('children',name=mode['name'])
        if 'Moving' not in json.dumps(mode_children):raise RuntimeError('Enum inspection failed: '+str(mode_children))
        values_children=request('children',name=values['name'])
        trace.append({'mode':mode_children,'container':values_children})
        if not locals_.get('variables') or not stack.get('stack') or not modules.get('shared-libraries'):raise RuntimeError('Missing native scopes/modules/stack')
        trace.append({'actor':actor,'children':children,'values':values,'locals':locals_,'stack':stack,'modules':modules})
        checks+=['pure-crate-breakpoint','struct-enum-container','stack-locals-modules']
        try:request('watch',expression='panic_probe()');raise AssertionError('Code-executing evaluation accepted')
        except ValueError:pass
        old_epoch=session.epoch
        request('continue');worker=stop()
        if worker['thread-id']==hit['thread-id']:raise RuntimeError('Worker breakpoint used main thread')
        threads=request('threads');trace.append(threads);checks.append('worker-thread')
        try:session.request({'op':'locals','epoch':old_epoch});raise AssertionError('Stale frame accepted')
        except ValueError:pass
        panic_line=CORE.splitlines().index(next(l for l in CORE.splitlines() if 'pub fn panic_probe' in l))+1
        session.breakpoint('res://core/src/lib.rs',panic_line)
        request('continue');panic=stop()
        if 'panic_probe' not in str(panic):raise RuntimeError('Panic breakpoint missing')
        checks.append('panic-source')
        request('continue');panic=stop()
        if 'rust_panic' not in str(panic):raise RuntimeError('Rust unwind breakpoint not reached')
        panic_stack=request('stack',thread=int(panic['thread-id']))
        if 'panic_probe' not in str(panic_stack):raise RuntimeError('Panic stack lost original pure crate caller')
        trace.append({'panic_stack':panic_stack});checks.append('panic-backend')
        request('continue');request('pause');paused=stop()
        if paused.get('reason')!='signal-received':raise RuntimeError('Native pause did not interrupt the running game')
        checks.append('pause-continue')
        request('continue');exited=stop()
        if not exited.get('reason','').startswith('exited'):raise RuntimeError('Owned game did not exit')
        session.close();checks+=['stale-handles-rejected','owned-shutdown']
        # A new debugger owns a fresh process; no stale variable handles survive.
        events.clear();session=Session(f.project,f.godot,os.environ.get('RUST_SCRIPTING_GDB','gdb'),emit);session.start()
        session.breakpoint('res://core/src/lib.rs',line);request('launch');stop();session.close();checks.append('new-process-session')
        f.editor_probe((Path(__file__).parent/'native_debugger_probe.gd').read_text(encoding='utf-8'))
        dock=f.run('native-dock',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=120)
        errors=[line for line in dock.splitlines() if line.startswith(('ERROR:','SCRIPT ERROR:'))]
        if errors or 'NATIVE_DOCK_JSON:' not in dock:raise RuntimeError('Native dock failed: '+str(errors))
        checks.append('native-dock')
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'trace':trace,'debugger':session.backend_version,
            'contract_assertions': [{'id': 'feature.native-debug-locals',
              'status': 'pass',
              'delivery': 'workflow',
              'checks': ['adapter-breakpoint',
                         'pure-crate-breakpoint',
                         'struct-enum-container',
                         'stack-locals-modules',
                         'worker-thread',
                         'panic-source',
                         'owned-shutdown',
                         'native-dock']}]})
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'checks':checks,'error':str(error),'trace':trace});raise
    finally:
        if session:session.close()

if __name__=='__main__':main()
