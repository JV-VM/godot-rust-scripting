#!/usr/bin/env python3
"""Real editor actions, guarded multi-file edits and UI heartbeat under LSP faults."""
import argparse
import sys
import json
from pathlib import Path
from qualification_common import ADDON,Fixture,write_json, display_args, driver_args, DISPLAY_NAME

ADAPTER='''// godot-rust-script
use godot::prelude::*;use godot::classes::Object;use crate::bridge::RustNodeScript;
#[derive(Default)]pub struct Script{events:i64}
impl RustNodeScript for Script{
 crate::rust_script_properties!(events:i64);
 crate::rust_script_declarations!{methods{"on_ready_signal"=>[]}signals{}}
 fn is_editor_tool(&self)->bool{true}
 fn ready(&mut self,_owner:&mut Gd<Object>) {}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{
  if name=="on_ready_signal"{self.events+=1;Some(Variant::nil())}else{None}
 }

}
/// Adapter author documentation.
fn adapter_value()->i64{42}
fn adapter_use()->i64{let _emoji="🚀";adapter_value()}
'''
CORE='''pub mod helper;
pub mod consumer;
#[cfg(feature="demo")]
pub fn featured()->u32{7}
/// Documentation from the real Rust analyzer.
pub fn contract_target()->i64{42}
pub fn use_it()->i64{let _emoji="🚀";contract_target()}
#[cfg(target_os="HOST_OS")]
pub fn platform_marker()->u32{9}
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--gui',action='store_true')
    args=parser.parse_args();fixture=Fixture(args.output)
    fixture.env['RUST_QUALIFICATION_PYTHON']=sys.executable  # used to suspend the analyzer on Windows
    try:
        fixture.write('adapter.rs',ADAPTER)
        fixture.write('rust_domain/Cargo.toml','[workspace]\nmembers=["core","utility"]\nresolver="3"\n[workspace.package]\nedition="2024"\n')
        fixture.write('rust_domain/core/Cargo.toml','[package]\nname="pure_core"\nversion="0.1.0"\nedition.workspace=true\n[features]\ndefault=["demo"]\ndemo=[]\n[dependencies]\nutility={path="../utility"}\n')
        # The host-target cfg must resolve on whichever OS runs the probe.
        host_os={'win32':'windows','darwin':'macos'}.get(sys.platform,'linux')
        fixture.write('rust_domain/core/src/lib.rs',CORE.replace('HOST_OS',host_os))
        fixture.write('rust_domain/core/src/helper.rs','pub fn use_target()->i64{super::contract_target()}\n')
        fixture.write('rust_domain/core/src/consumer.rs','pub fn consume()->i64{super::contract_target()}\r\n')
        fixture.write('rust_domain/utility/Cargo.toml','[package]\nname="utility"\nversion="0.1.0"\nedition.workspace=true\n')
        fixture.write('rust_domain/utility/src/lib.rs','pub fn independent()->usize{17}\n')
        fixture.write('second_core/Cargo.toml','[package]\nname="second_core"\nversion="0.1.0"\nedition="2021"\n')
        fixture.write('second_core/src/lib.rs','pub fn second()->usize{19}\n')
        fixture.write('000_notes.txt','ordinary text must not become Rust source\n')
        fixture.write('scratch.rs','pub fn scratch()->usize{0}\n')
        fixture.write('icon_scene.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://adapter.rs" id="1"]\n[node name="IconNode3D" type="Node3D"]\nscript=ExtResource("1")\n[connection signal="ready" from="." to="." method="on_ready_signal"]\n')
        fixture.build();fixture.editor_probe((ADDON/'tests/editor_actions_probe.gd').read_text(encoding='utf-8'))
        prefix=[*display_args(), '--rendering-method','gl_compatibility',*driver_args(), '--audio-driver','Dummy'] if args.gui else ['--headless']
        output=fixture.run('editor',[fixture.godot,*prefix,'--editor','--path',str(fixture.project)],timeout=600)
        lines=[s.split(':',1)[1] for s in output.splitlines() if s.startswith('EDITOR_ACTIONS_JSON:')]
        errors=[]
        loglines=output.splitlines()
        for index,line in enumerate(loglines):
            if 'SCRIPT ERROR:' in line or 'ERROR:' in line:
                errors.extend(loglines[index:index+4])
        if len(lines)!=1 or errors:
            tail='\n'.join(line for line in loglines[-15:] if not line.startswith('EDITOR_ACTIONS_JSON:'))
            raise RuntimeError('Editor errors (none are ignored):\n'+'\n'.join(errors[:40])+'\n'+tail)
        metrics=json.loads(lines[0])
        workflows = {
            'feature.async-editor-actions': [
                'live hover/reference/definition + unicode', 'live assist preview/apply/undo',
                'delayed reply + caret/source/deleted-file cancellation + heartbeat',
                'nonblocking restart of suspended analyzer',
            ],
            'feature.safe-workspace-edits': [
                'stale unsaved preview rejected without partial writes',
                'multi-file preview/apply + EditorUndoRedoManager + closed-file buffers',
                'CRLF + UTF-16 + overlap/path/marker guards',
            ],
        }
        policy = json.loads((fixture.addon/'ci/linux-release-policy.json').read_text(encoding='utf-8'))
        latency_limits = {
            'call_p99_ms':'max_editor_action_call_p99_ms',
            'heartbeat_p99_ms':'max_editor_heartbeat_p99_ms',
            'restart_call_ms':'max_analyzer_restart_call_ms',
        }
        if any(not isinstance(metrics.get(key), (int, float)) or not 0 <= metrics[key] <= policy[limit]
               for key, limit in latency_limits.items()):
            raise RuntimeError('Editor action latency exceeds the pinned qualification policy')
        latency = 'bounded-editor-request-and-restart-latency'
        workflows['feature.async-editor-actions'].append(latency)
        scenarios = [*metrics.get('scenarios', []), latency]
        for identity, expected in workflows.items():
            if not set(expected).issubset(scenarios):
                raise RuntimeError(f'Missing measured editor scenarios for {identity}')
        write_json(fixture.root/'result.json', {
            'status':'pass','display':DISPLAY_NAME if args.gui else 'headless',
            'provenance':fixture.provenance,'metrics':metrics,'checks':scenarios,
            'contract_assertions':[{'id':identity,'status':'pass','delivery':'workflow','checks':expected}
                                   for identity, expected in workflows.items()],
        })
        print(json.dumps({k:v for k,v in metrics.items() if k not in ["calls_ms","heartbeat_ms"]},indent=2))
    except Exception as error:
        write_json(fixture.root/'result.json',{'status':'fail','error':str(error)});raise

if __name__=='__main__':main()
