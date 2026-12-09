#!/usr/bin/env python3
"""Actual native defaults/static syntax, qualified independently per engine."""
import argparse,json,hashlib,shutil,sys
from pathlib import Path
from qualification_common import Fixture,write_json
SOURCE='''// godot-rust-script
// godot-rust-class: RustProfileMath
use godot::prelude::*;
#[derive(Default)]pub struct Script { seed:i64 }
#[crate::rust_script]
impl Script {
 #[constructor] fn initialize(&mut self,#[default(11)] seed:i64) {self.seed=seed;}
 #[func] fn get_seed(&self)->i64{self.seed}
 #[func] fn sum(left:i64,#[default(2)] middle:i64,#[default(4)] right:i64)->i64{left+middle+right}
 #[func] fn nothing()->Variant {Variant::nil()}
 #[func] fn add(&mut self,left:i64,#[default(7)] right:i64)->i64{left+right}
 #[func] fn multiply(left:i64,#[default(3)] right:i64)->i64{left*right}
}
'''
PROBE='''extends SceneTree
const Math=preload("res://math.rs")
const Other=preload("res://other.rs")
func fail(message):push_error(message);quit(1)
func _initialize():
 var language
 for i in range(Engine.get_script_language_count()):
  var candidate=Engine.get_script_language(i)
  if candidate.has_method("native_profile"):language=candidate
 if language==null:fail("Missing Rust profile service");return
 var profile=language.native_profile()
 if profile.native_defaults!=EXPECTED or profile.static_calls!=EXPECTED:fail("Wrong negotiated profile: "+str(profile));return
 if profile.get("resource_operations",false)!=RESOURCE_OPERATIONS:fail("Wrong native file-operation capability");return
 var script=load("res://math.rs")
 var node=script.instantiate([])
 if node==null or node.add(5)!=12:fail("Instance default dispatch failed");return
 var info={}
 for method in node.get_method_list():
  if method.name=="add":info=method
 if info.is_empty() or info.default_args!=([7] if EXPECTED else []):fail("Native default metadata mismatch: "+str(info));return
 if script.invoke_static("multiply",[5])!=15:fail("Explicit static API regressed");return
 STATIC_CHECKS
 node.free();print("NATIVE_PROFILE_PASS:",JSON.stringify(profile));quit(0)
'''
STATIC_CHECKS='''var fresh=Math.new()
 if fresh==null or fresh.add(1)!=8 or fresh.get_seed()!=11:fail("Native script constructor failed");return
 fresh.free()
 var seeded=Math.new(19)
 if seeded==null or seeded.get_seed()!=19:fail("Native constructor arguments failed");return
 seeded.free()
 if Math.sum(1)!=7 or Math.sum(1,3)!=8 or Math.sum(1,3,5)!=9:fail("Multiple native defaults failed");return
 if Math.nothing()!=null:fail("Legitimate nil static return failed");return
 if Math.multiply(5)!=15 or Math.multiply(5,4)!=20:fail("Native static syntax failed");return
 if Other.multiply(5)!=115:fail("Static dispatch lost script identity");return
 if RustProfileMath.multiply(6)!=18:fail("Global named class static syntax failed");return
 var reflected=false
 for method in script.get_script_method_list():
  if method.name=="multiply" and int(method.flags)&METHOD_FLAG_STATIC:reflected=true
 if not reflected:fail("Static method reflection mismatch");return'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--engine-record',type=Path);p.add_argument('--export',action='store_true');p.add_argument('--profile',choices=['official','contracts-v1','contracts-v2'],required=True);a=p.parse_args();f=Fixture(a.output)
 if a.export and a.profile!='contracts-v2':p.error('--export requires contracts-v2')
 record=None
 if a.profile!='official':
  if not a.engine_record:p.error('--engine-record is required for the optional engine')
  record=json.loads(a.engine_record.read_text(encoding='utf-8'))
  digest=hashlib.sha256(Path(f.godot).read_bytes()).hexdigest()
  manifest=json.loads((f.addon/('engine/4.7.2-'+a.profile+'/manifest.json')).read_text(encoding='utf-8'))
  if record.get('binary_sha256')!=digest or record.get('patch_sha256')!=manifest['patch_sha256'] or record.get('source_commit')!=manifest['upstream_commit']:raise RuntimeError('Optional engine record/source/binary mismatch')
  shutil.copy2(a.engine_record,f.root/'engine-build.json')
  f.provenance.update(engine_profile=manifest['profile'],engine_source_commit=manifest['upstream_commit'],engine_patch_sha256=manifest['patch_sha256'],engine_sha256=digest)
 f.write('math.rs',SOURCE);f.write('other.rs',SOURCE.replace('RustProfileMath','RustProfileOther').replace('left*right','100+left*right'))
 source=PROBE.replace('RESOURCE_OPERATIONS','true' if a.profile=='contracts-v2' else 'false').replace('EXPECTED','true' if a.profile!='official' else 'false').replace('STATIC_CHECKS',STATIC_CHECKS if a.profile!='official' else '')
 f.build();f.write('probe.gd',source)
 text=f.run('runtime',[f.godot,'--headless','--path',str(f.project),'--script','res://probe.gd'],timeout=30)
 if 'NATIVE_PROFILE_PASS:' not in text or '\nERROR:' in text or 'SCRIPT ERROR:' in text:raise RuntimeError(text[-8000:])
 checks=['profile-capabilities','native-method-metadata','instance-default-dispatch','explicit-static-dispatch']
 assertions=[]
 if a.profile!='official':
  checks+=['native-default-metadata','native-static-preload','native-static-global-class','static-script-identity','native-script-constructor','static-reflection','multiple-native-defaults','native-constructor-arguments','native-static-nil-result']
  if a.profile=='contracts-v1' or a.export:
   assertions=[{'id':identity,'status':'pass','delivery':'workflow','checks':checks} for identity in ['feature.native-default-arguments','feature.automatic-static-syntax']]
 export_artifacts={}
 if a.export:
  f.env['RUST_CONTRACTS_ENGINE_RECORD']=str(a.engine_record.resolve())
  runner=source.replace('extends SceneTree','extends Node',1).replace('func _initialize():','func _ready():',1).replace('quit(', 'get_tree().quit(')
  f.write('probe.gd','extends SceneTree\n')
  for mode in ('debug','release'):
   template=record['templates'][mode]
   f.env['GODOT_EXPORT_'+mode.upper()+'_TEMPLATE']=template['binary']
   binary=f.export(runner,debug=mode=='debug')
   version=f.run(mode+'-version',[str(binary),'--version']).strip()
   if version!=record['version']:raise RuntimeError(mode+' export used a different engine: '+version)
   runtime=f.run(mode+'-runtime',[str(binary),'--headless'],timeout=60)
   if 'NATIVE_PROFILE_PASS:' not in runtime or 'ERROR:' in runtime:
    raise RuntimeError(runtime[-8000:])
   receipt=binary.with_name(binary.name+'.rust-export.json')
   shutil.copy2(receipt,f.root/(mode+'-export-receipt.json'))
   (f.root/'export.log').rename(f.root/(mode+'-export.log'))
   export_artifacts[mode]={'template_sha256':template['sha256'],
    'sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
    'receipt_sha256':hashlib.sha256(receipt.read_bytes()).hexdigest()}
   preset=f.project/'export_presets.cfg'
   original=preset.read_text(encoding='utf-8')
   alternate=record['templates']['release' if mode=='debug' else 'debug']['binary']
   preset.write_text(original.replace(json.dumps(template['binary']),json.dumps(alternate),1), encoding='utf-8')
   try:
    f.run(mode+'-wrong-template',[sys.executable,str(f.addon/'tools/export_game.py'),
             '--godot',f.godot,'--project',str(f.project),'--os','linux','--arch','x86_64',
             '--preset','Linux','--output',str(binary),*(['--debug'] if mode=='debug' else [])])
   except RuntimeError as error:
    if 'Could not verify matching export templates' not in str(error):raise
   else:
    raise RuntimeError(mode+' unexpectedly accepted the wrong template')
   finally:
    preset.write_text(original, encoding='utf-8')
   if hashlib.sha256(binary.read_bytes()).hexdigest()!=export_artifacts[mode]['sha256']:
    raise RuntimeError(mode+' rejected export modified an existing binary')
   checks.append('wrong-template-preserves-existing-'+mode)
   checks.append('native-defaults-and-statics-export-'+mode)
 result={'status':'pass','provenance':f.provenance,'engine_profile':a.profile,'checks':checks,'contract_assertions':assertions}
 if export_artifacts:result['export_artifacts']=export_artifacts
 if record is not None:result['engine_evidence']={'file':'engine-build.json','sha256':hashlib.sha256((f.root/'engine-build.json').read_bytes()).hexdigest()}
 write_json(f.root/'result.json',result)
 print('Engine-specific default/static contracts: PASS ('+a.profile+')')
if __name__=='__main__':main()
