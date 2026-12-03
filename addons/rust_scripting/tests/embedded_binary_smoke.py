#!/usr/bin/env python3
"""Fresh binary-only author discovery and build without prior generated source."""
from pathlib import Path
import argparse, hashlib, shutil, sys
from qualification_common import Fixture, write_json

SOURCE='''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
#[derive(Default)]pub struct Script;
#[crate::rust_script]
impl Script {
    #[func] fn value(&mut self)->i64 {79}
    #[callback] fn ready(&mut self,owner:&mut Gd<Object>) {owner.set_meta("binary_ready",&79_i64.to_variant());}
}
'''
SAVE='''extends SceneTree
func _initialize():
    var scene=load("res://seed.tscn")
    var seed=scene.instantiate();var script=seed.get_script();seed.free()
    for compressed in [false,true]:
        var suffix="compressed" if compressed else "plain"
        var flags=ResourceSaver.FLAG_COMPRESS if compressed else 0
        if ResourceSaver.save(scene,"res://inline-"+suffix+".scn",flags)!=OK:quit(1);return
        if ResourceSaver.save(script,"res://script-"+suffix+".res",flags)!=OK:quit(1);return
    print("BINARY_SEEDS_PASS");quit(0)
'''
RUN='''extends SceneTree
func _initialize():call_deferred("run")
func run():
    for suffix in ["plain","compressed"]:
        var scene=load("res://inline-"+suffix+".scn").instantiate();root.add_child(scene)
        if scene.value()!=79 or scene.get_meta("binary_ready",0)!=79:quit(1);return
        scene.free()
        var script=load("res://script-"+suffix+".res")
        var node=script.instantiate([])
        if node.value()!=79:quit(1);return
        node.free()
    print("BINARY_ONLY_BUILD_PASS");quit(0)
'''

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    f=Fixture(a.output)
    import json
    f.write('seed.tscn','[gd_scene load_steps=2 format=3]\n[sub_resource type="RustScript" id="RustScript_seed"]\nrust_source_code = '+json.dumps(SOURCE)+'\n[node name="BinarySeed" type="Node"]\nscript = SubResource("RustScript_seed")\n')
    f.write('save.gd',SAVE);f.write('probe.gd',RUN);f.build()
    text=f.run('save',[f.godot,'--headless','--path',str(f.project),'--script','res://save.gd'])
    if 'BINARY_SEEDS_PASS' not in text or 'SCRIPT ERROR' in text:raise RuntimeError(text)
    (f.project/'seed.tscn').unlink()
    # A fresh installation has no generated bridge, staging, project index or
    # compiled source mapping left over from the seed generation process.
    before={path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in f.project.glob('*.scn')}
    before.update({path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in f.project.glob('*.res')})
    shutil.rmtree(f.addon);shutil.rmtree(f.project/'.godot')
    import zipfile
    with zipfile.ZipFile(f.archive) as package:package.extractall(f.project)
    shutil.copyfile(f.addon/'ci/validation.Cargo.lock',f.addon/'rust/Cargo.lock')
    f.build()
    text=f.run('binary-only',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'])
    if 'BINARY_ONLY_BUILD_PASS' not in text or 'SCRIPT ERROR' in text or '\nERROR:' in text:raise RuntimeError(text)
    mapping=json.loads((f.addon/'rust/script_map.json').read_text(encoding='utf-8'))
    if len(mapping)!=4 or any(not ('.scn::' in path or path.endswith('.res')) for path in mapping):raise RuntimeError('Binary-only source mapping is incomplete: '+str(mapping))
    frozen=(f.addon/'rust/src/bridge/generated.rs').read_bytes()
    index=f.project/'.godot/rust_scripting/script-inputs.json';index_stat=index.stat().st_mtime_ns
    text=f.run('no-change',[sys.executable,str(f.addon/'rust/build_editor.py'),'--activate'])
    if 'Compiling godot_rust_scripting' in text or index.stat().st_mtime_ns!=index_stat:raise RuntimeError('Unchanged binary author sources recompiled')
    if any(hashlib.sha256((f.project/name).read_bytes()).hexdigest()!=digest for name,digest in before.items()):raise RuntimeError('Binary discovery modified authored files')
    # Corrupt resources fail before Cargo and retain the last complete generated
    # factory and active library, instead of silently dropping embedded scripts.
    active=f.addon/'rust/staged';digest={str(path.relative_to(active)):hashlib.sha256(path.read_bytes()).hexdigest() for path in active.rglob('*') if path.is_file()}
    if not digest:raise RuntimeError('No working native library captured for preservation check')
    (f.project/'broken.res').write_bytes(b'RSRC\0')
    import subprocess
    result=subprocess.run([sys.executable,str(f.addon/'rust/build_editor.py'),'--activate'],env=f.env,capture_output=True,text=True,timeout=30)
    (f.root/'invalid-input.log').write_text(result.stdout+result.stderr, encoding='utf-8')
    if result.returncode==0 or (f.addon/'rust/src/bridge/generated.rs').read_bytes()!=frozen:raise RuntimeError('Corrupt binary input was accepted or changed generated factory')
    if any(not (active/name).is_file() or hashlib.sha256((active/name).read_bytes()).hexdigest()!=value for name,value in digest.items()):raise RuntimeError('Corrupt source discovery replaced working native code')
    write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':['binary-only-first-build','binary-scene-callback','binary-root-resource','compressed-binary-discovery','uncompressed-binary-discovery','author-files-unchanged','no-change-build','corrupt-input-preserves-native'],'source_mapping':mapping,'contract_assertions':[{'id':'feature.embedded-rust-scripts','status':'pass','delivery':'workflow','checks':['binary-only-first-build','binary-scene-callback','binary-root-resource','compressed-binary-discovery','uncompressed-binary-discovery','author-files-unchanged','no-change-build','corrupt-input-preserves-native']}]})
    print('Fresh binary-only discovery, compressed/plain resources, callbacks and recovery: PASS')
if __name__=='__main__':main()
