#!/usr/bin/env python3
"""Observe owner/type/language ABI queries through real debugger/GDScript consumers."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from qualification_common import Fixture, write_json
from core_contract_smoke import instrument_sdk
import remote_debug_probe as remote
from debugger_contract_sources import CHILD

LANGUAGE_PROBE=r'''extends SceneTree
var actor
var returned=false
func reject_foreign_language():
 inst_to_dict(actor)
 returned=true
func _initialize():run.call_deferred()
func run():
 actor=Node.new();actor.set_script(load("res://remote_child.rs"))
 reject_foreign_language.call_deferred()
 await process_frame
 if returned:push_error("GDScript utility accepted a foreign script instance");quit(1);return
 actor.free();print("NATIVE_LANGUAGE_DISCRIMINATION_PASS");quit(0)
'''

CHECKS={
 'get_owner_func':['debugger-native-self-identity'],
 'get_property_type_func':['debugger-property-type-dispatch','debugger-queued-string-write'],
 'get_language_func':['native-language-discrimination','native-rust-language-class'],
}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--sdk',type=Path,required=True)
    args=parser.parse_args();f=Fixture(args.output)
    try:
        instrumentation=instrument_sdk(f,args.sdk,observe_language_return=True)
        remote.write_sources(f.project,CHILD)
        source=remote.SOURCE.replace('pub struct Script {hits:i64}','pub struct Script {hits:i64,label:GString}')
        source=source.replace('!(hits:i64);','!(hits:i64,label:GString);')
        f.write('remote_base.rs',source)
        remote.PROBE=remote.PROBE.replace('if node.get("hits")!=9 or', 'if node.get("label")!="from debugger" or node.get("hits")!=9 or')
        f.write('remote.gd',remote.PROBE)
        remote.SERVER=remote.SERVER.replace('next_sent=true;send_command("next")','next_sent=true;send_command("scene:set_object_property",[expected_owner,"label","from debugger"]);send_command("next")')
        f.write('language.gd',LANGUAGE_PROBE)
        f.build()
        remote.validate(f.root,f.project,f.env)
        output=(f.root/'remote-client.log').read_text(encoding='utf-8')
        if 'REMOTE_CLIENT_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-6000:])
        language=f.run('language',[f.godot,'--headless','--path',str(f.project),'--script','res://language.gd'],timeout=20)
        if 'NATIVE_LANGUAGE_DISCRIMINATION_PASS' not in language or 'Not a script with an instance.' not in language or 'CORE_LANGUAGE RustScriptLanguage' not in language:
            raise RuntimeError(language[-6000:])
        observed=Counter(re.findall(r'^CORE_ABI (\w+)$',output+'\n'+language,re.M))
        transcript=json.loads((f.root/'remote-transcript.json').read_text(encoding='utf-8'))
        if not any(packet[0]=='stack_frame_var' and packet[2][0]=='self' for packet in transcript):
            raise RuntimeError('Debugger did not consume owner identity')
        assertions=[]
        for name,checks in CHECKS.items():
            if observed[name]<=0:raise RuntimeError('Missing ABI observation: '+name)
            assertions.append({'id':'ScriptInstanceInfo3.'+name,'status':'pass','delivery':'engine','checks':checks,'observed_calls':observed[name]})
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,
            'checks':sum(CHECKS.values(),[]),'contract_assertions':assertions,
            'abi_observations':dict(observed),'instrumentation':instrumentation})
        print('Native owner/property-type/language ABI consumers PASS')
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(error)});raise

if __name__=='__main__':main()
