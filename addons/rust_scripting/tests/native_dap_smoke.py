#!/usr/bin/env python3
"""Real Rust adapter + pure crate breakpoints, safe reads, worker threads and owned LLDB shutdown."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from qualification_common import Fixture,write_json
from iteration_sources import CORE,ADAPTER,SCENE
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_debugger import create_session
from lldb_session import symbol_search_paths

def exercise(f):
 session=None;events=[];trace=[];checks=[];outputs=[]
 def emit(row):
  events.append(row)
  if row.get('event')=='output':outputs.append(str(row.get('text','')))
 try:
  session=create_session(f.project,f.godot,emit=emit,backend='lldb')
  session.start();backend=session.backend_version
  def request(op,**kwargs):return session.request({'op':op,'epoch':session.epoch,**kwargs})
  def stopped():
   deadline=time.monotonic()+60
   while time.monotonic()<deadline:
    session.pump()
    for event in events:
     if event.get('event')=='stopped':
      trace.extend(events);events.clear()
      if 'thread-id' not in event:raise RuntimeError('Native game exited before expected source breakpoint: '+str(event)+'; output: '+''.join(outputs)[-5000:])
      return event
     if event.get('event')=='backend-exit':raise RuntimeError('Debugger adapter exited before expected breakpoint')
    time.sleep(.01)
   raise RuntimeError('Native breakpoint timeout')
  adapter_line=next(i for i,line in enumerate(ADAPTER.splitlines(),1) if 'BREAK_ADAPTER' in line)
  core_line=next(i for i,line in enumerate(CORE.splitlines(),1) if 'BREAK_CORE' in line)
  session.breakpoint('res://adapter.rs',adapter_line);session.breakpoint('res://core/src/lib.rs',core_line)
  request('launch');hit=stopped();stack=request('stack',thread=int(hit['thread-id']))
  if stack['stack'][0]['frame']['original']!='res://adapter.rs':raise RuntimeError('Adapter authored-source breakpoint failed: '+str(stack))
  checks.append('adapter-breakpoint');trace.append(stack)
  request('step');hit=stopped();stack=request('stack',thread=int(hit['thread-id']))
  if stack['stack'][0]['frame']['original']!='res://core/src/lib.rs':
   request('continue');hit=stopped();stack=request('stack',thread=int(hit['thread-id']))
  if stack['stack'][0]['frame']['original']!='res://core/src/lib.rs':raise RuntimeError('Pure crate breakpoint failed')
  # stepInto may stop before actor initialization. Continue to BREAK_CORE.
  if int(stack['stack'][0]['frame']['line'])<core_line:
   request('continue');hit=stopped();stack=request('stack',thread=int(hit['thread-id']))
  main_thread=int(hit['thread-id']);checks+=['pure-crate-breakpoint','stepping']
  locals_=request('locals',thread=main_thread);value=request('watch',expression='actor.health',thread=main_thread)
  if value['value']!='41':raise RuntimeError('Read-only struct field expected 41: '+str(value))
  actor=request('watch',expression='actor',thread=main_thread);children=request('children',name=actor['name'])
  modules=request('modules');threads=request('threads')
  if not locals_.get('variables') or not modules.get('shared-libraries') or not threads.get('threads'):raise RuntimeError('Missing native locals/modules/threads')
  trace.append({'locals':locals_,'actor':children,'modules':modules,'threads':threads});checks+=['locals','struct-field','stack','modules']
  try:request('watch',expression='panic_probe()');raise AssertionError('Call evaluation accepted')
  except ValueError:pass
  old_epoch=session.epoch;old_handle=actor['name']
  request('continue');worker=stopped();worker_thread=int(worker['thread-id'])
  if worker_thread==main_thread:raise RuntimeError('Expected distinct Rust worker thread')
  if request('watch',expression='actor.health',thread=worker_thread)['value']!='42':raise RuntimeError('Worker frame selection read wrong thread')
  checks.append('thread-selection')
  deadline=time.monotonic()+2
  while 'Content-Length: 999999999' not in ''.join(outputs) and time.monotonic()<deadline:session.pump();time.sleep(.01)
  if 'Content-Length: 999999999' not in ''.join(outputs):raise RuntimeError('Debuggee output isolation was not exercised')
  checks.append('protocol-output-isolation')
  try:session.request({'op':'locals','epoch':old_epoch});raise AssertionError('Stale stop accepted')
  except ValueError:pass
  try:request('children',name=old_handle);raise AssertionError('Stale variable handle accepted')
  except ValueError:pass
  checks+=['read-only','stale-handles']
  session.close();session=None;checks.append('owned-shutdown')
  # A fresh launch must hit the same source and never reuse old variables.
  events.clear();session=create_session(f.project,f.godot,emit=emit,backend='lldb');session.start();session.breakpoint('res://adapter.rs',adapter_line);request('launch');stopped();session.close();session=None;checks.append('new-process')
  return {'status':'pass','provenance':f.provenance,'backend':backend,'checks':checks,'trace':trace}
 except Exception:
  write_json(f.root/'dap-failure.json',{'checks':checks,'trace':trace,'events':events,'outputs':outputs})
  raise
 finally:
  if session:session.close()

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  f.write('core/Cargo.toml','[package]\nname="debug_core"\nversion="0.1.0"\nedition="2024"\n');f.write('core/src/lib.rs',CORE);f.write('adapter.rs',ADAPTER.replace('godot_print!("NATIVE_CORE_VALUE:{}", value);','godot_print!("Content-Length: 999999999");godot_print!("NATIVE_CORE_VALUE:{}", value);'));f.write('main.tscn',SCENE);f.write('exit.gd','extends Node\nfunc _ready():get_tree().create_timer(20.0).timeout.connect(get_tree().quit)\n')
  f.config+='run/main_scene="res://main.tscn"\n';f.write('project.godot',f.config)
  f.run('sync',[sys.executable,str(f.addon/'rust/sync_libraries.py'),'--project',str(f.project)])
  f.build()
  if os.name=='nt' and not symbol_search_paths(f.project):raise RuntimeError('MSVC PDB was not retained alongside the native generation')
  result=exercise(f)
  f.editor_probe((Path(__file__).parent/'native_debugger_probe.gd').read_text(encoding='utf-8'))
  display=['--rendering-method','gl_compatibility','--audio-driver','Dummy'] if a.gui else ['--headless']
  dock=f.run('native-dock',[f.godot,*display,'--editor','--path',str(f.project)],env={**f.env,'RUST_SCRIPTING_DEBUGGER_BACKEND':'lldb'},timeout=240)
  if 'NATIVE_DOCK_JSON:' not in dock or 'SCRIPT ERROR:' in dock or '\nERROR:' in dock:raise RuntimeError('Native LLDB dock failed: '+dock[-5000:])
  result['checks'].append('native-dock')
  # The LLDB/DAP backend proves native debug locals on platforms without GDB.
  result['contract_assertions']=[{'id':'feature.native-debug-locals','status':'pass','delivery':'workflow','checks':list(result['checks'])}]
  write_json(f.root/'result.json',result);print('NATIVE_DAP_PASS',result['backend'],result['checks'],flush=True)
 except Exception as error:write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(error)});raise
if __name__=='__main__':main()
