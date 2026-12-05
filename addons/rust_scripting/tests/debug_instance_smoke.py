#!/usr/bin/env python3
"""Native debugger owner pointer, real TCP consumption and stale-origin rejection."""
from pathlib import Path
import argparse, json, os, re, subprocess, sys, time
from qualification_common import Fixture, write_json
import remote_debug_probe as remote
from debugger_contract_sources import CHILD

SOURCE=r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
use std::cell::RefCell;
thread_local! {static SAVED:RefCell<Option<crate::debug::Origin>>=const {RefCell::new(None)};}
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script {
    fn methods(&self)->Vec<ScriptMethod> {
        ["capture","current","stale"].into_iter().map(|name|ScriptMethod{name,arguments:&[]}).collect()
    }
    fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{
        let _scope=crate::rust_debug_scope!("instance lifetime");
        Some(match name {
            "capture"=>{
                assert!(!crate::debug::instance(0).ptr().is_null());
                assert!(crate::debug::instance(-1).ptr().is_null());
                assert!(crate::debug::instance(i32::MAX).ptr().is_null());
                // Origin is plain owned data, not an Rc, Gd, pointer, or frame guard.
                fn send_sync<T:Send+Sync>(){} send_sync::<crate::debug::Origin>();
                let origin=crate::debug::Origin::capture().unwrap();
                let worker_origin=origin.clone();
                assert!(std::thread::spawn(move || {
                    let _guard=worker_origin.enter("worker query");
                    crate::debug::instance(0).ptr().is_null() && crate::debug::frame(0).is_none()
                }).join().unwrap());
                assert!(!crate::debug::instance(0).ptr().is_null());
                SAVED.with(|saved|*saved.borrow_mut()=Some(origin));true.to_variant()
            },
            "current"=>{
                let origin=SAVED.with(|saved|saved.borrow().clone()).unwrap();
                let _frame=origin.enter("live owner");
                (!crate::debug::instance(0).ptr().is_null()).to_variant()
            },
            "stale"=>{
                let origin=SAVED.with(|saved|saved.borrow().clone()).unwrap();
                let _frame=origin.enter("stale owner");
                crate::debug::instance(0).ptr().is_null().to_variant()
            },
            _=>return None,
        })
    }
}
'''
PROBE=r'''extends SceneTree
func check(value:bool,message:String):
    if not value:push_error(message);quit(1)
    return value
func actor():
    var node=Node.new();node.set_script(load("res://instance.rs"));return node
func _initialize():call_deferred("run")
func run():
    var verifier=actor()
    var node=actor()
    if not check(node.call("capture") and verifier.call("current"),"Live owner pointer missing"):return
    node.set_script(null)
    if not check(verifier.call("stale"),"Detached instance exposed"):return
    node.set_script(load("res://instance.rs"))
    if not check(verifier.call("stale"),"New script on old object matched stale identity"):return
    if not check(node.call("capture") and verifier.call("current"),"Reattached owner missing"):return
    var script=node.get_script();script.source_code+="\n// revision\n"
    node.call("current") # Refresh the behavior generation through the regular call path.
    if not check(verifier.call("stale"),"Old behavior generation exposed after refresh"):return
    if not check(node.call("capture") and verifier.call("current"),"Refreshed owner missing"):return
    node.free()
    if not check(verifier.call("stale"),"Freed instance exposed"):return
    var queued=actor();root.add_child(queued);queued.set_process(false)
    if not check(queued.call("capture"),"Queued fixture capture failed"):return
    queued.queue_free()
    if not check(verifier.call("stale"),"Queued-for-deletion instance exposed"):return
    await process_frame
    if not check(verifier.call("stale"),"Deleted instance exposed"):return
    verifier.free()
    var checker=Resource.new();checker.set_script(load("res://resource-instance.rs"))
    var resource=Resource.new();resource.set_script(load("res://resource-instance.rs"))
    if not check(resource.call("capture") and checker.call("current"),"RefCounted owner missing"):return
    resource.set_script(null)
    if not check(checker.call("stale"),"Detached RefCounted instance exposed"):return
    resource.set_script(load("res://resource-instance.rs"))
    if not check(checker.call("stale"),"Replacement RefCounted matched old identity"):return
    if not check(resource.call("capture"),"RefCounted recapture failed"):return
    var weak=weakref(resource);resource=null
    if not check(weak.get_ref()==null and checker.call("stale"),"Freed Resource retained or exposed"):return
    checker=null
    print("DEBUG_INSTANCE_LIFETIME_PASS");quit(0)
'''

ERROR_REASON = 'Rust contract debugger reason'
STORAGE = r"""
    fn exported_properties(&self) -> Vec<crate::bridge::ExportedProperty> {
        vec![
            crate::bridge::ExportedProperty { name: "hits", default: self.hits.to_variant() },
            crate::bridge::ExportedProperty { name: "native_member", default: 47_i64.to_variant() },
        ]
    }

    fn get_property(&self, name: &str) -> Option<Variant> {
        match name {
            "hits" => Some(self.hits.to_variant()),
            "native_member" => Some(47_i64.to_variant()),
            _ => None,
        }
    }

    fn property_info(&self, name: &str) -> Option<godot::register::info::PropertyInfo> {
        if name != "native_member" { return None; }
        let mut info = godot::register::info::PropertyInfo::new_var::<i64>(name);
        info.usage = godot::register::info::PropertyUsageFlags::STORAGE;
        Some(info)
    }
"""

def local_debugger(command, commands, log, env, timeout=30):
    """Drive Godot's CLI debugger one command per prompt.

    On Windows Godot reads stdin with a single ReadFile, so commands written
    together arrive as one line; each command is sent after its prompt. Output
    goes to a file, never an unread pipe.
    """
    deadline = time.monotonic() + timeout
    with log.open('w', encoding='utf-8', errors='replace') as stream:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
                                   text=True, env=env)
        try:
            for index, line in enumerate(commands):
                while log.read_text(encoding='utf-8', errors='replace').count('debug> ') <= index:
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError('Local debugger prompt missing: ' + log.read_text(encoding='utf-8', errors='replace')[-4000:])
                    time.sleep(0.05)
                process.stdin.write(line + '\n')
                process.stdin.flush()
            process.stdin.close()
            process.wait(timeout=max(1, deadline - time.monotonic()))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    return subprocess.CompletedProcess(command, process.returncode, log.read_text(encoding='utf-8', errors='replace'))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);args=parser.parse_args()
    f=Fixture(args.output or Path(os.environ['RUST_DEBUG_INSTANCE_DIR']))
    f.write('instance.rs',SOURCE);f.write('resource-instance.rs',SOURCE.replace('godot-rust-base: Node','godot-rust-base: Resource'));f.write('instance.gd',PROBE)
    remote.SOURCE=remote.SOURCE.replace('    crate::rust_script_properties!(hits:i64);',STORAGE).replace(
        '        let captured=7_i64;',f'        let captured=7_i64;crate::debug::record_error("{ERROR_REASON}");')
    remote.PROBE=remote.PROBE.replace('    node.call("_process",0.25)',
        '    print("REMOTE_OWNER " + str(node.get_instance_id()))\n    await create_timer(0.35).timeout\n    node.call("_process",0.25)')
    remote.SERVER=remote.SERVER.replace('            "output":\n',
        '            "output":\n                for entry in data[0]:\n'
        '                    if str(entry).begins_with("REMOTE_OWNER "):\n'
        '                        send_command("scene:inspect_objects", [[int(str(entry).strip_edges().get_slice(" ", 1))], false])\n')
    remote.write_sources(f.project,CHILD)
    f.write('debug_globals.tscn','[gd_scene format=3]\n[node name="DebugCatalog" type="Node"]\n')
    f.config += '[autoload]\nRustDebugCatalog="*res://debug_globals.tscn"\n'
    f.write('project.godot',f.config)
    f.build()
    output=f.run('lifetime',[f.godot,'--headless','--debug','--path',str(f.project),'--script','res://instance.gd'],timeout=30)
    if 'DEBUG_INSTANCE_LIFETIME_PASS' not in output or 'SCRIPT ERROR' in output or '\nERROR:' in output:raise RuntimeError(output)
    remote.validate(f.root,f.project,f.env)
    packets=json.loads((f.root/'remote-transcript.json').read_text(encoding='utf-8'))
    variables=[packet[2] for packet in packets if packet[0]=='stack_frame_var']
    dumps=[packet[2] for packet in packets if packet[0]=='stack_dump']
    calls=sum(data[0]=='self' for data in variables)
    if calls<1:raise RuntimeError('No native debugger owner query observed')
    breaks=[i+1 for i,line in enumerate(remote.SOURCE.splitlines()) if 'REMOTE_BREAK' in line or 'REMOTE_HELPER' in line]
    local_command = [f.godot, '--headless', '--debug', '--path', str(f.project),
                     '--breakpoints', f'res://remote_base.rs:{breaks[0]}',
                     '--script', 'res://remote.gd']
    local = local_debugger(local_command, ['print captured', 'continue'], f.root/'local-debugger.log', f.env)
    if (local.returncode != 0 or 'REMOTE_CLIENT_PASS' not in local.stdout
            or not re.search(r'^debug> 7$', local.stdout, re.MULTILINE)):
        raise RuntimeError(f'Native local debugger did not evaluate scoped Rust data: {local.stdout}')
    transport_checks={
        '_debug_get_stack_level_count': bool(dumps) and all(data[0]==len(data)-1 and data[0]%3==0 for data in dumps) and any(data[0]==6 for data in dumps),
        '_debug_get_stack_level_line': len(dumps)>=2 and set(breaks) <= {data[2] for data in dumps},
        '_debug_get_stack_level_function': {'helper','process'} <= {data[3] for data in dumps},
        '_debug_get_stack_level_source': all(file=='res://remote_base.rs' for data in dumps for file in data[1::3]),
        '_debug_get_stack_level_locals': any(data[:4]==['captured',0,2,7] for data in variables),
        '_debug_get_stack_level_members': any(data[:4]==['hits',1,2,0] for data in variables),
        '_debug_get_error': any(packet[0]=='debug_enter' and packet[2][1]==ERROR_REASON
                                for packet in packets) and ERROR_REASON in local.stdout,
        '_debug_get_globals': any(data[0]=='RustDebugCatalog' and data[1]==2 and data[2]==24 for data in variables),
    }
    if not all(transport_checks.values()):
        raise RuntimeError(f'Native debugger transcript does not establish every hook: {transport_checks}')
    checks=['native-self-through-tcp','live-instance','invalid-stack-level','detached-instance','replacement-instance','revision-generation','freed-owner','queued-owner','send-sync-origin','worker-query-rejected','refcounted-owner']
    assertions=[
        {'id':'ScriptLanguageExtension._debug_get_stack_level_instance','status':'pass',
         'delivery':'engine','checks':checks[:],'observed_calls':calls}]
    checks.append('local-debugger-evaluated-typed-expression')
    assertions.append({'id': 'ScriptLanguageExtension._debug_parse_stack_level_expression',
                       'status': 'pass', 'delivery': 'engine',
                       'checks': ['local-debugger-evaluated-typed-expression']})
    for hook in transport_checks:
        check='remote-debugger:'+hook
        checks.append(check)
        assertions.append({'id':'ScriptLanguageExtension.'+hook,'status':'pass','delivery':'engine','checks':[check]})
    inspections=[obj for packet in packets if packet[0]=='scene:inspect_objects' for obj in packet[2]]
    if not any(isinstance(obj,list) and len(obj)==3 and isinstance(obj[2],list)
               and any(prop[0].startswith('Members/') and prop[0].endswith('/native_member')
                       and prop[5]==47 for prop in obj[2])
               for obj in inspections):
        raise RuntimeError('Native Remote Inspector did not report the storage-only Rust member')
    checks.append('remote-inspector-reads-storage-member')
    assertions.append({'id':'ScriptExtension._get_members','status':'pass','delivery':'engine',
                       'checks':['remote-inspector-reads-storage-member']})
    write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,
                                   'contract_assertions':assertions})
    print('Native script instance identity, lifetime and real debugger consumption: PASS',flush=True)
if __name__=='__main__':main()
