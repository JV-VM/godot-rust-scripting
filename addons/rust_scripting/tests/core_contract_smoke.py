#!/usr/bin/env python3
"""Observe the pinned ScriptInstance ABI in a disposable SDK, then check engine results.

Instrumentation logs entry only. It neither calls the ABI nor changes its results.
The installed/packaged SDK and the registry cache are never modified.
"""
from __future__ import annotations

import argparse
from collections import Counter
import difflib
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile

from qualification_common import Fixture, write_json
import lifetime_contract_sources as lifetime
import inspector_contract_sources as inspector


SOURCE = r'''// godot-rust-script
// godot-rust-base: Node
// godot-rust-class: RustCoreProbe
use godot::prelude::*;
use godot::classes::Object;
#[derive(Default,crate::RustScriptProperties)]
pub struct Script { #[export] value:i64, #[export] initialized:i64,
 #[export] entered:i64, #[export] exited:i64, #[export] ready_count:i64,
 #[export] notified:i64, #[export] reversed:bool }
impl Drop for Script {fn drop(&mut self){eprintln!("CORE_BEHAVIOR_DROP {}",self.initialized);}}
#[crate::rust_script(fields)]
impl Script {
 #[constructor] fn initialize(&mut self,#[default(7)] value:i64){self.value=value;self.initialized+=1;}
 #[func] fn add(&mut self,amount:i64)->i64 {self.value+=amount;self.value}
 #[func] fn identity(&self,#[owner] owner:&mut Gd<Object>)->i64 {owner.instance_id().to_i64()}
 #[func] fn fire(&mut self,#[owner] owner:&mut Gd<Object>,value:i64){owner.emit_signal("changed",&[value.to_variant()]);}
 #[signal] fn changed(value:i64){}
 #[callback] fn enter_tree(&mut self,_owner:&mut Gd<Object>){self.entered+=1;}
 #[callback] fn ready(&mut self,_owner:&mut Gd<Object>){self.ready_count+=1;}
 #[callback] fn exit_tree(&mut self,_owner:&mut Gd<Object>){self.exited+=1;}
 #[callback] fn notification(&mut self,_owner:&mut Gd<Object>,what:i32,reversed:bool){if what==8123 {self.notified+=1;self.reversed=reversed;}}
}
'''

PROBE = r'''extends SceneTree
var failed:=false
var checks:Array[String]=[]
var signals_seen:Array[int]=[]
func check(ok:bool,label:String):
 if ok:checks.append(label)
 else:failed=true;push_error("CORE: "+label)
func _initialize():run.call_deferred()
func run():
 var script=load("res://core.rs")
 var node=Node.new();node.set_script(script)
 print("BEGIN_REFLECTION get_instance_base_type")
 check(script.get_instance_base_type()==&"Node" and load("res://reference.rs").get_instance_base_type()==&"RefCounted","reflected-native-base")
 print("END_REFLECTION get_instance_base_type")
 print("BEGIN_REFLECTION get_base_script")
 check(script.get_base_script()==null,"no-script-parent")
 print("END_REFLECTION get_base_script")
 print("BEGIN_REFLECTION get_source_code")
 check(script.source_code==FileAccess.get_file_as_string("res://core.rs"),"loaded-source-bytes")
 print("END_REFLECTION get_source_code")
 print("BEGIN_REFLECTION get_global_name")
 check(script.get_global_name()==&"RustCoreProbe","named-script-class")
 print("END_REFLECTION get_global_name")
 print("BEGIN_REFLECTION is_tool")
 check(not script.is_tool(),"runtime-script-tool-flag")
 print("END_REFLECTION is_tool")
 print("BEGIN_REFLECTION can_instantiate")
 check(script.can_instantiate(),"instantiable-compiled-script")
 print("END_REFLECTION can_instantiate")
 print("BEGIN_REFLECTION get_script_method_list")
 check(script.get_script_method_list().any(func(m):return m.name==&"add" and m.args.size()==1 and m.args[0].type==TYPE_INT and m.return.type==TYPE_INT),"reflected-typed-method")
 print("END_REFLECTION get_script_method_list")
 print("BEGIN_REFLECTION get_script_property_list")
 check(script.get_script_property_list().any(func(p):return p.name==&"value" and p.type==TYPE_INT),"reflected-script-property")
 print("END_REFLECTION get_script_property_list")
 var editable=RustScript.new()
 var valid_source=FileAccess.get_file_as_string("res://core.rs")
 print("BEGIN_REFLECTION set_source_code")
 editable.source_code=valid_source
 check(editable.source_code==valid_source,"editable-source-roundtrip")
 print("END_REFLECTION set_source_code")
 print("BEGIN_REFLECTION has_source_code")
 check(editable.has_source_code(),"native-has-source")
 print("END_REFLECTION has_source_code")
 print("BEGIN_REFLECTION reload")
 check(editable.reload()==OK,"native-valid-reload")
 editable.source_code="// godot-rust-script\npub fn {"
 check(editable.reload()==ERR_PARSE_ERROR,"native-invalid-reload")
 print("END_REFLECTION reload")
 print("BEGIN_REFLECTION has_method")
 check(script.has_script_method("add") and not script.has_script_method("missing"),"script-method-presence")
 print("END_REFLECTION has_method")
 print("BEGIN_REFLECTION has_property_default_value")
 check(script.get_property_default_value("value")==0 and script.get_property_default_value("missing")==null,"script-default-query")
 print("END_REFLECTION has_property_default_value")
 print("BEGIN_REFLECTION get_property_default_value")
 check(script.get_property_default_value("value")==0,"script-default-value")
 print("END_REFLECTION get_property_default_value")
 check(node.get_script()==script and node.get("value")==7 and node.get("initialized")==1,"default-attachment-once")
 check(node.call("identity")==node.get_instance_id(),"owner-identity")
 root.add_child(node)
 check(node.get("entered")==1 and node.get("ready_count")==1,"enter-ready-order")
 node.notification(8123);node.notification(8123,true)
 check(node.get("notified")==2 and node.get("reversed"),"notification-reversed")
 check(node.call("add",5)==12 and typeof(node.call("add",0))==TYPE_INT,"typed-call-result")
 for expression in ["add()","add(1,2)","add('wrong')","missing()"]:
  var e:=Expression.new();check(e.parse(expression)==OK,"negative-expression-parse")
  e.execute([],node,false);check(e.has_execute_failed(),"call-error-"+expression)
 check(node.get("value")==12,"invalid-call-preserves-state")
 node.set("value",29)
 check(node.get("value")==29,"property-roundtrip")
 # Expression captures the engine's assignment failure without a GDScript runtime abort.
 var bad:=Expression.new();check(bad.parse("set('value', 'wrong')")==OK,"bad-property-expression")
 bad.execute([],node,false)
 check(node.get("value")==29,"invalid-property-preserves-state")
 var props=node.get_property_list().filter(func(p):return p.name=="value")
 check(props.size()==1 and props[0].type==TYPE_INT,"property-list-types")
 check(node.get_property_list().any(func(p):return p.name=="RustCoreProbe" and p.usage & PROPERTY_USAGE_CATEGORY),"owned-class-category")
 check(node.get("missing")==null,"missing-property-fallback")
 check(node.property_can_revert("value") and node.property_get_revert("value")==0,"revert-value")
 check(not node.property_can_revert("missing"),"revert-missing")
 var methods=node.get_method_list().filter(func(m):return m.name=="add")
 check(methods.size()==1 and methods[0].args.size()==1 and methods[0].args[0].type==TYPE_INT and methods[0].return.type==TYPE_INT,"method-list-types")
 check(node.has_method("add") and not node.has_method("missing"),"method-presence")
 check(node.get_method_argument_count("add")==1,"method-argument-count")
 check(str(node)=="RustScriptInstance","instance-string")
 check(node.has_signal("changed") and node.get_signal_list().any(func(s):return s.name=="changed" and s.args[0].type==TYPE_INT),"signal-reflection")
 node.connect("changed",func(value:int):signals_seen.append(value))
 node.call("fire",41)
 check(signals_seen==[41],"signal-engine-delivery")
 var packed:=PackedScene.new()
 check(packed.pack(node)==OK,"scene-pack")
 var restored=packed.instantiate()
 check(restored.get_script()==script and restored.get("value")==29,"scene-property-roundtrip")
 restored.free()
 var inherited=load("res://inherited.tscn").instantiate()
 check(inherited.get_script()==script and inherited.get("value")==43 and inherited.get("initialized")==1,"inherited-scene-state-preserved")
 inherited.free()
 var dynamic=Node.new();dynamic.set_script(load("res://metadata.rs"))
 check(dynamic.get_property_list().any(func(p):return p.name=="process_priority" and p.usage & PROPERTY_USAGE_READ_ONLY),"native-property-validation")
 dynamic.free()
 root.remove_child(node)
 check(node.get("exited")==1,"exit-delivery")
 root.add_child(node)
 check(node.get("entered")==2 and node.get("ready_count")==1,"reenter-no-second-ready")
 node.set_script(null)
 check(node.get_script()==null and not node.has_method("add"),"detach-removes-behavior")
 node.set_script(script)
 check(node.get("initialized")==1 and node.get("value")==7,"replacement-fresh-state")
 var weak=weakref(node);node.queue_free();await process_frame
 check(weak.get_ref()==null,"queued-owner-released")
 var explicit=script.instantiate([19])
 check(explicit is Node and explicit.get("value")==19 and explicit.get("initialized")==1,"explicit-constructor-once")
 var id=explicit.get_instance_id();explicit.free()
 check(not is_instance_id_valid(id),"immediate-owner-released")
 var reference=RefCounted.new();reference.set_script(load("res://reference.rs"))
 check(reference.get("value")==7 and reference.call("identity")==reference.get_instance_id(),"refcounted-attachment")
 var retained=reference;var reference_weak=weakref(reference);reference=null
 check(reference_weak.get_ref()==retained and retained.call("add",2)==9,"refcounted-copy-alive")
 retained=null
 check(reference_weak.get_ref()==null,"refcounted-zero-release")
 print("CORE_CHECKS "+JSON.stringify(checks))
 if not failed:print("CORE_CONTRACT_PASS")
 quit(1 if failed else 0)
'''

# Every row names a distinct semantic check, not a family-wide pass marker.
# Unobserved hooks (e.g. get_owner/get_language on some engine paths) stay missing.
ABI_CHECKS = {
    'set_func': ['property-roundtrip', 'invalid-property-preserves-state'],
    'get_func': ['property-roundtrip', 'replacement-fresh-state'],
    'get_property_list_func': ['property-list-types'],
    'free_property_list_func': ['property-list-types'],
    'property_can_revert_func': ['revert-value', 'revert-missing'],
    'property_get_revert_func': ['revert-value'],
    'get_method_list_func': ['method-list-types'],
    'free_method_list_func': ['method-list-types'],
    'has_method_func': ['method-presence', 'detach-removes-behavior'],
    'call_func': ['typed-call-result', 'invalid-call-preserves-state'],
    'notification_func': ['notification-reversed', 'exit-delivery'],
    'to_string_func': ['instance-string'],
    'refcount_incremented_func': ['refcounted-copy-alive'],
    'refcount_decremented_func': ['refcounted-zero-release'],
    'get_script_func': ['default-attachment-once', 'detach-removes-behavior'],
    'free_func': ['queued-owner-released', 'immediate-owner-released', 'refcounted-zero-release', 'initialized-behavior-free-balance'],
    'get_method_argument_count_func': ['method-argument-count'],
    'get_class_category_func': ['owned-class-category'],
    'get_property_state_func': ['inherited-scene-state-preserved'],
    'get_fallback_func': ['missing-property-fallback'],
    'set_fallback_func': ['invalid-property-preserves-state'],
    'validate_property_func': ['native-property-validation'],
}
FUNCTIONS = {'set_property_func': 'set_func', 'get_property_func': 'get_func'}
REFLECTION_CHECKS = {
    'ScriptExtension._set_source_code': ['editable-source-roundtrip'],
    'ScriptExtension._has_source_code': ['native-has-source'],
    'ScriptExtension._reload': ['native-valid-reload', 'native-invalid-reload'],
    'ScriptExtension._has_method': ['script-method-presence'],
    'ScriptExtension._has_property_default_value': ['script-default-query'],
    'ScriptExtension._get_property_default_value': ['script-default-value'],
    'ScriptExtension._get_instance_base_type': ['reflected-native-base'],
    'ScriptExtension._get_base_script': ['no-script-parent'],
    'ScriptExtension._get_source_code': ['loaded-source-bytes'],
    'ScriptExtension._get_global_name': ['named-script-class'],
    'ScriptExtension._is_tool': ['runtime-script-tool-flag'],
    'ScriptExtension._can_instantiate': ['instantiable-compiled-script'],
    'ScriptExtension._get_script_method_list': ['reflected-typed-method'],
    'ScriptExtension._get_script_property_list': ['reflected-script-property'],
}
PROTOCOL_CHECKS = {
    **REFLECTION_CHECKS,
    'ScriptExtension._instance_create': ['default-attachment-once', 'explicit-constructor-once', 'refcounted-attachment'],
    'ScriptExtension._has_script_signal': ['signal-reflection', 'signal-engine-delivery'],
    'ScriptExtension._get_script_signal_list': ['signal-reflection'],
}


def instrument_sdk(f: Fixture, sdk: Path, *, observe_language_return=False) -> dict:
    """Copy one exact SDK crate; trace only foreign ABI entries, never trait calls."""
    # Parse normalized Cargo metadata without adding a third-party dependency.
    import tomllib
    metadata = tomllib.loads((sdk / 'Cargo.toml').read_text(encoding='utf-8'))
    if metadata['package']['name'] != 'godot-core' or metadata['package']['version'] != '0.5.5':
        raise ValueError('Expected the pinned godot-core 0.5.5 source')
    lock = tomllib.loads((f.addon / 'ci/validation.Cargo.lock').read_text(encoding='utf-8'))
    pinned = next(p for p in lock['package'] if p['name'] == 'godot-core' and p['version'] == '0.5.5')
    archive = sdk.parents[2] / 'cache' / sdk.parent.name / 'godot-core-0.5.5.crate'
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    if checksum != pinned['checksum']:
        raise ValueError('SDK crate checksum does not match validation.Cargo.lock')
    with tarfile.open(archive) as package:
        for member in package.getmembers():
            if member.isfile():
                relative = Path(member.name).relative_to('godot-core-0.5.5')
                if (sdk / relative).read_bytes() != package.extractfile(member).read():
                    raise ValueError('Modified registry SDK input: ' + str(relative))
    target = f.root / 'instrumented-sdk' / 'godot-core'
    shutil.copytree(sdk, target)
    path = target / 'src/obj/script.rs'
    original = path.read_text(encoding='utf-8')
    pattern = r'(pub\(super\) unsafe extern "C" fn (\w+)(?:<T: ScriptInstance>)?\([\s\S]*?\n    (?:\) [^{\n]*\{|\) \{))'
    functions = []
    def trace(match):
        name = match[2]
        functions.append(name)
        identity = FUNCTIONS.get(name, name)
        return match[1] + '\n        eprintln!("CORE_ABI ' + identity + '");'
    patched, count = re.subn(pattern, trace, original)
    if count != 28 or not set(ABI_CHECKS).issubset({FUNCTIONS.get(n,n) for n in functions}):
        raise RuntimeError(f'Pinned SDK ABI instrumentation drift: {count} functions, {functions}')
    if observe_language_return:
        needle='if let Ok(language) = language {\n            language.obj_sys().cast()'
        if patched.count(needle)!=1:raise RuntimeError('Pinned language return instrumentation drift')
        patched=patched.replace(needle,'if let Ok(language) = language {\n            eprintln!("CORE_LANGUAGE {}", language.get_class());\n            language.obj_sys().cast()')
    path.write_text(patched, encoding='utf-8')
    diff = ''.join(difflib.unified_diff(original.splitlines(True), patched.splitlines(True),
                                       fromfile='godot-core-0.5.5/src/obj/script.rs', tofile='instrumented/src/obj/script.rs'))
    (f.root / 'sdk-entry-trace.patch').write_text(diff, encoding='utf-8')
    manifest = f.addon / 'rust/Cargo.toml'
    with manifest.open('a', encoding='utf-8') as output:
        output.write('\n[patch.crates-io]\ngodot-core = { path = ' + json.dumps(str(target)) + ' }\n')
    result = {'sdk': 'godot-core 0.5.5', 'crate_checksum': checksum,
              'original_sha256': hashlib.sha256(original.encode()).hexdigest(),
              'instrumented_sha256': hashlib.sha256(patched.encode()).hexdigest(),
              'patch_sha256': hashlib.sha256(diff.encode()).hexdigest(), 'entry_functions': functions,
              'policy': 'Disposable ABI observation; no altered dispatch or result; not a shipping binary.',
              'observe_language_return': observe_language_return}
    write_json(f.root / 'instrumentation.json', result)
    return result


def instrument_protocol(f: Fixture) -> dict:
    """Trace extension virtuals in the disposable copy.

    Godot's set_script/has_signal/get_signal_list paths are the callers exercised
    by the probe; trace only their entry in the disposable authored source copy.
    """
    path = f.addon / 'rust/src/script.rs'
    original = path.read_text(encoding='utf-8')
    start = original.index('impl IScriptExtension for RustScript {')
    end = original.index('\nstruct MetadataNotification', start)
    patched = original[start:end]
    functions = {'instance_create_rawptr': 'ScriptExtension._instance_create',
                 'has_script_signal': 'ScriptExtension._has_script_signal',
                 'get_script_signal_list': 'ScriptExtension._get_script_signal_list'}
    functions.update({key.split('._')[1]: key for key in REFLECTION_CHECKS})
    for name, identity in functions.items():
        pattern = r'(    (?:unsafe )?fn ' + name + r'\([^\n]+\{)'
        patched, count = re.subn(pattern, lambda m: m[1] + '\n        eprintln!("CORE_PROTOCOL ' + identity + '");', patched)
        if count != 1:
            raise RuntimeError('Pinned extension virtual instrumentation drift: ' + name)
    patched = original[:start] + patched + original[end:]
    path.write_text(patched, encoding='utf-8')
    diff = ''.join(difflib.unified_diff(original.splitlines(True), patched.splitlines(True),
                                       fromfile='archive/rust/src/script.rs', tofile='fixture/rust/src/script.rs'))
    (f.root / 'protocol-entry-trace.patch').write_text(diff, encoding='utf-8')
    result = {'original_sha256': hashlib.sha256(original.encode()).hexdigest(),
              'instrumented_sha256': hashlib.sha256(patched.encode()).hexdigest(),
              'patch_sha256': hashlib.sha256(diff.encode()).hexdigest()}
    write_json(f.root / 'protocol-instrumentation.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True, help='Registry godot-core 0.5.5 source to COPY')
    args = parser.parse_args()
    f = Fixture(args.output)
    try:
        instrumentation = instrument_sdk(f, args.sdk)
        protocol_instrumentation = instrument_protocol(f)
        f.write('core.rs', SOURCE)
        f.write('base.tscn', '[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://core.rs" id="1"]\n[node name="Base" type="Node"]\nscript=ExtResource("1")\nvalue=33\n')
        f.write('inherited.tscn', '[gd_scene load_steps=3 format=3]\n[ext_resource type="PackedScene" path="res://base.tscn" id="1"]\n[ext_resource type="Script" path="res://core.rs" id="2"]\n[node name="Inherited" instance=ExtResource("1")]\nscript=ExtResource("2")\nvalue=43\n')
        # RefCounted has no Node callbacks; its fixture shares only typed methods/fields.
        reference = SOURCE[:SOURCE.index(' #[callback]')] + '}\n'
        f.write('reference.rs', reference.replace('godot-rust-base: Node', 'godot-rust-base: RefCounted').replace('RustCoreProbe','RustRefProbe'))
        f.write('metadata.rs', inspector.SOURCES['dynamic_node.rs'])
        for name, source in lifetime.SOURCES.items():
            f.write(name, source)
        f.write('core.gd', PROBE)
        f.write('lifetime.gd', lifetime.PROBE)
        f.build()
        output = f.run('core', [f.godot, '--headless', '--path', str(f.project), '--script', 'res://core.gd'])
        if 'CORE_CONTRACT_PASS' not in output or 'SCRIPT ERROR:' in output or '\nERROR:' in output:
            raise RuntimeError(output[-7000:])
        checks = json.loads(next(line.removeprefix('CORE_CHECKS ') for line in output.splitlines() if line.startswith('CORE_CHECKS ')))
        observed = Counter(re.findall(r'^CORE_ABI (\w+)$', output, re.M))
        released = len(re.findall(r'^CORE_BEHAVIOR_DROP 1$', output, re.M))
        # The metadata-only fixture has its own behavior type and destructor.
        if released != observed['free_func'] - 1 or released < 5:
            raise RuntimeError(f'Initialized core behaviors/native frees differ: {released}/{observed["free_func"]}')
        checks.append('initialized-behavior-free-balance')
        lifetime_output = f.run('lifetime', [f.godot, '--headless', '--path', str(f.project), '--script', 'res://lifetime.gd'])
        if 'LIFETIME_CONTRACT_PASS' not in lifetime_output or 'SCRIPT ERROR:' in lifetime_output:
            raise RuntimeError(lifetime_output[-7000:])
        # These negative paths intentionally report a contained panic and rejected write.
        for expected in ['incompatible type', 'expected setter panic']:
            if expected not in lifetime_output:
                raise RuntimeError('Lifetime negative path not observed: ' + expected)
        checks += ['bounded-reentrant-snapshot-order', 'setter-panic-recovery']
        assertions = []
        for name, necessary in ABI_CHECKS.items():
            if observed[name] and set(necessary).issubset(checks):
                assertions.append({'id': 'ScriptInstanceInfo3.' + name, 'status': 'pass', 'delivery': 'engine',
                                   'checks': necessary, 'observed_calls': observed[name]})
        protocol_observed = Counter(re.findall(r'^CORE_PROTOCOL (\S+)$', output, re.M))
        for identity, necessary in PROTOCOL_CHECKS.items():
            method = identity.split('._')[1]
            if identity in REFLECTION_CHECKS:
                section = output.split(f'BEGIN_REFLECTION {method}\n', 1)[1].split(f'END_REFLECTION {method}\n', 1)[0]
                protocol_observed[identity] = section.splitlines().count('CORE_PROTOCOL ' + identity)
            if not protocol_observed[identity] or not set(necessary).issubset(checks):
                raise RuntimeError('Missing native protocol observation: ' + identity)
            assertions.append({'id': identity, 'status': 'pass', 'delivery': 'engine',
                               'checks': necessary, 'observed_calls': protocol_observed[identity]})
        write_json(f.root / 'result.json', {'status': 'pass', 'provenance': f.provenance, 'checks': checks,
                   'contract_assertions': assertions, 'abi_observations': dict(observed),
                   'unobserved_abi': sorted(set(ABI_CHECKS) - observed.keys()),
                   'released_initialized_behaviors': released, 'instrumentation': instrumentation,
                   'protocol_observations': dict(protocol_observed), 'protocol_instrumentation': protocol_instrumentation})
        print(f'Core native ABI PASS: {len(assertions)} individually observed contracts')
    except Exception as error:
        write_json(f.root / 'result.json', {'status': 'fail', 'provenance': f.provenance, 'error': str(error)})
        raise


if __name__ == '__main__':
    main()
