#!/usr/bin/env python3
"""Native physics query ptrcalls with typed outputs, bounded buffers and lifecycle."""
import argparse
import json
import re
from pathlib import Path
from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
// godot-rust-base: RustPhysicsSpace2D
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod};
use crate::native_spaces::*;
use std::sync::{Arc,Mutex,atomic::{AtomicI64,AtomicBool,Ordering}};
struct Backend {mode:AtomicI64,calls:AtomicI64,active:AtomicBool,excluded:Mutex<Rid>,collider:AtomicI64,proxy:AtomicI64}
impl Default for Backend {fn default()->Self{Self{mode:AtomicI64::new(0),calls:AtomicI64::new(0),active:AtomicBool::new(false),excluded:Mutex::new(Rid::Invalid),collider:AtomicI64::new(0),proxy:AtomicI64::new(0)}}}
impl Drop for Backend {fn drop(&mut self){if self.active.load(Ordering::Relaxed){eprintln!("SPACE_ENDPOINT_DROP");if self.mode.load(Ordering::Relaxed)==5{if let Some(id)=InstanceId::try_from_i64(self.collider.load(Ordering::Relaxed)){if let Ok(collider)=Gd::<godot::classes::CollisionObject2D>::try_from_instance_id(id){collider.free();}}}}}}
impl Backend {
 fn touch(&self){self.active.store(true,Ordering::Relaxed);self.calls.fetch_add(1,Ordering::Relaxed);if self.mode.load(Ordering::Relaxed)==3{panic!("expected native query panic");}}
 fn hit(&self)->ShapeHit2D{let collider=InstanceId::try_from_i64(self.collider.load(Ordering::Relaxed)).and_then(|id|Gd::<godot::classes::CollisionObject2D>::try_from_instance_id(id).ok());let rid=collider.as_ref().map_or(Rid::Invalid,|owner|owner.get_rid());let hit=ShapeHit2D{rid,collider,shape:2};if self.mode.load(Ordering::Relaxed)==5{let id=InstanceId::try_from_i64(self.proxy.load(Ordering::Relaxed)).unwrap();let mut proxy=Gd::<Object>::from_instance_id(id);proxy.call("set_script",&[Variant::nil()]);}hit}
}
impl Space2D for Backend {
 fn intersect_ray(&self,q:RayQuery2D)->Option<RayHit2D>{self.touch();assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));assert_eq!(q.from,Vector2::new(1.0,2.0));assert_eq!(q.filter.collision_mask,37);if self.mode.load(Ordering::Relaxed)==1{return None;}Some(RayHit2D{position:Vector2::new(3.0,4.0),normal:Vector2::UP,hit:self.hit()})}
 fn intersect_point(&self,q:PointQuery2D,cap:usize)->Vec<ShapeHit2D>{assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));self.touch();assert_eq!(q.position,Vector2::new(5.0,6.0));assert_eq!(q.filter.collision_mask,37);if self.mode.load(Ordering::Relaxed)==1{return vec![];}(0..cap+3).map(|_|self.hit()).collect()}
 fn intersect_shape(&self,q:ShapeQuery2D,cap:usize)->Vec<ShapeHit2D>{assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));self.touch();assert_eq!(q.motion,Vector2::new(7.0,8.0));assert_eq!(q.filter.collision_mask,37);if self.mode.load(Ordering::Relaxed)==1{return vec![];}(0..cap+3).map(|_|self.hit()).collect()}
 fn cast_motion(&self,q:ShapeQuery2D)->Option<MotionFractions>{assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));self.touch();assert_eq!(q.margin,0.25);let mode=self.mode.load(Ordering::Relaxed);if mode==1{return None;}Some(MotionFractions{safe:if mode==4{-1.0}else{0.25},unsafe_fraction:0.75})}
 fn collide_shape(&self,q:ShapeQuery2D,cap:usize)->Vec<[Vector2;2]>{assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));self.touch();if self.mode.load(Ordering::Relaxed)==1{return vec![];}vec![[Vector2::new(9.0,10.0),Vector2::new(11.0,12.0)];cap+3]}
 fn rest_info(&self,q:ShapeQuery2D)->Option<RestHit2D>{assert!(q.context.is_body_excluded(*self.excluded.lock().unwrap()));self.touch();if self.mode.load(Ordering::Relaxed)==1{return None;}Some(RestHit2D{point:Vector2::new(13.0,14.0),normal:Vector2::UP,rid:Rid::Invalid,collider_id:0,shape:3,linear_velocity:Vector2::new(15.0,16.0)})}
}
#[derive(Default)]pub struct Script {backend:Arc<Backend>}
impl RustObjectScript for Script {
 fn native_space_2d(&self)->Option<Arc<dyn Space2D>>{eprintln!("SPACE_ENDPOINT_INSTALL");Some(self.backend.clone())}
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"ping",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{(name=="ping").then(||Variant::nil())}
 fn exported_properties(&self)->Vec<crate::bridge::ExportedProperty>{vec![crate::bridge::ExportedProperty{name:"mode",default:0_i64.to_variant()}]}
 fn get_property(&self,name:&str)->Option<Variant>{match name{"mode"=>Some(self.backend.mode.load(Ordering::Relaxed).to_variant()),"calls"=>Some(self.backend.calls.load(Ordering::Relaxed).to_variant()),_=>None}}
 fn set_property(&mut self,name:&str,value:&Variant)->bool{if name=="proxy"{self.backend.proxy.store(value.to::<i64>(),Ordering::Relaxed);return true;}if name=="collider"{let Ok(value)=value.try_to::<Gd<godot::classes::CollisionObject2D>>()else{return false;};self.backend.collider.store(value.instance_id().to_i64(),Ordering::Relaxed);return true;}if name=="excluded"{let Ok(value)=value.try_to::<Rid>()else{return false;};*self.backend.excluded.lock().unwrap()=value;return true;}if name!="mode"{return false;}let Ok(value)=value.try_to::<i64>()else{return false;};self.backend.mode.store(value,Ordering::Relaxed);true}
}
'''

PROBE = r'''extends SceneTree
var failed=false
var checks:Array[String]=[]
var excluded:RID
func check(value:bool,name:String):
 if value:checks.append(name)
 else:failed=true;push_error(name)
func ray():
 var q=PhysicsRayQueryParameters2D.create(Vector2(1,2),Vector2(20,30),37)
 q.exclude=[excluded]
 return q
func point():
 var q=PhysicsPointQueryParameters2D.new();q.position=Vector2(5,6);q.collision_mask=37;q.exclude=[excluded];return q
func shape():
 var q=PhysicsShapeQueryParameters2D.new();q.shape=CircleShape2D.new();q.motion=Vector2(7,8);q.margin=0.25;q.collision_mask=37;q.exclude=[excluded];return q
func _initialize():run.call_deferred()
func run():
 var script=load("res://space.rs")
 var space=script.instantiate([])
 var excluded_body=Area2D.new();excluded=excluded_body.get_rid();space.set("excluded",excluded)
 check(space is PhysicsDirectSpaceState2D,"native-base")
 var before=space.get("calls")
 var invalid=Expression.new();check(invalid.parse("intersect_ray('bad')")==OK,"2d-invalid-query-expression")
 invalid.execute([],space,false)
 check(invalid.has_execute_failed() and space.get("calls")==before,"2d-query-type-rejected")
 var hit=space.intersect_ray(ray())
 check(hit.position==Vector2(3,4) and hit.normal==Vector2.UP and hit.shape==2 and hit.collider==null,"2d-ray-native-output")
 for cap in [1,2,7]:
  var points=space.intersect_point(point(),cap)
  check(points.size()==cap and points.all(func(h):return h.shape==2),"2d-point-bounded-"+str(cap))
  var shapes=space.intersect_shape(shape(),cap)
  check(shapes.size()==cap and shapes.all(func(h):return h.shape==2),"2d-shape-bounded-"+str(cap))
  var contacts=space.collide_shape(shape(),cap)
  check(contacts.size()==cap*2 and contacts[0]==Vector2(9,10) and contacts[1]==Vector2(11,12),"2d-contact-pairs-bounded-"+str(cap))
 var fractions=space.cast_motion(shape())
 check(fractions.size()==2 and is_equal_approx(fractions[0],0.25) and is_equal_approx(fractions[1],0.75),"2d-motion-real-width")
 var rest=space.get_rest_info(shape())
 check(rest.point==Vector2(13,14) and rest.linear_velocity==Vector2(15,16) and rest.shape==3,"2d-rest-native-output")
 var collider=Area2D.new();space.set("collider",collider)
 var owned_hit=space.intersect_ray(ray())
 check(owned_hit.collider==collider and owned_hit.collider_id==collider.get_instance_id() and owned_hit.rid==collider.get_rid(),"2d-checked-collider-identity")
 check(space.intersect_point(point(),1)[0].collider==collider,"2d-shape-collider-identity")
 var weak=weakref(collider);collider.free()
 check(weak.get_ref()==null and space.intersect_ray(ray()).collider==null,"2d-freed-collider-not-retained")
 space.set("mode",1)
 check(space.intersect_ray(ray()).is_empty() and space.intersect_point(point(),2).is_empty() and space.intersect_shape(shape(),2).is_empty() and space.collide_shape(shape(),2).is_empty() and space.get_rest_info(shape()).is_empty(),"2d-native-misses")
 space.set("mode",4)
 check(space.cast_motion(shape()).is_empty(),"2d-invalid-fractions-rejected")
 space.set("mode",3)
 check(space.intersect_ray(ray()).is_empty() and space.intersect_point(point(),2).is_empty() and space.intersect_shape(shape(),2).is_empty() and space.cast_motion(shape()).is_empty() and space.collide_shape(shape(),2).is_empty() and space.get_rest_info(shape()).is_empty(),"2d-native-panic-containment")
 space.set("mode",0)
 check(space.intersect_ray(ray()).shape==2,"2d-native-panic-recovery")
 script.source_code+="\n// endpoint revision\n";space.call("ping")
 space.set("excluded",excluded)
 check(space.get("calls")==0 and space.intersect_ray(ray()).shape==2,"2d-endpoint-revision")
 space.set_script(null)
 check(space.intersect_ray(ray()).is_empty(),"2d-detach-clears-endpoint")
 space.set_script(script)
 space.set("excluded",excluded)
 check(space.intersect_ray(ray()).shape==2,"2d-replacement-fresh-endpoint")
 space.free()
 var dropping=script.instantiate([]);var doomed=Area2D.new();var doomed_weak=weakref(doomed)
 dropping.set("excluded",excluded);dropping.set("collider",doomed);dropping.set("proxy",dropping.get_instance_id());dropping.set("mode",5)
 check(dropping.intersect_ray(ray()).is_empty() and doomed_weak.get_ref()==null,"2d-detach-drop-before-collider-validation")
 dropping.free()
 excluded_body.free()
 print("SPACE_CHECKS "+JSON.stringify(checks))
 if not failed:print("NATIVE_SPACE_PASS")
 quit(1 if failed else 0)
'''

EDITOR_PROBE=r'''@tool
extends EditorPlugin
func _enter_tree():run.call_deferred()
func run():
 for i in range(8):await get_tree().process_frame
 while EditorInterface.get_resource_filesystem().is_scanning():await get_tree().process_frame
 if not Engine.is_editor_hint():push_error("Expected editor context");get_tree().quit(1);return
 var script=load("res://space.rs")
 var proxy=RustPhysicsSpace2D.new();proxy.set_script(script)
 var query=PhysicsRayQueryParameters2D.create(Vector2(1,2),Vector2(3,4))
 if not proxy.intersect_ray(query).is_empty():push_error("Non-tool native endpoint executed in editor");get_tree().quit(1);return
 script.source_code+="\n// inert source refresh\n";proxy.call("ping")
 if not proxy.intersect_ray(query).is_empty():push_error("Non-tool native endpoint activated during refresh");get_tree().quit(1);return
 proxy.free();print("NATIVE_EDITOR_INERT_PASS");get_tree().quit(0)
'''


def three_dimensional(source):
    source=source.replace('2D','3D').replace('2d-','3d-').replace('_2d','_3d').replace('Vector2','Vector3')
    source=source.replace('CircleShape3D','SphereShape3D')
    source=source.replace('use crate::native_spaces::*;', 'use crate::native_spaces::MotionFractions;use crate::native_spaces_3d::*;')
    source=re.sub(r'Vector3::new\(([^,()]+),([^,()]+)\)', r'Vector3::new(\1,\2,0.0)', source)
    source=re.sub(r'Vector3\(([^,()]+),([^,()]+)\)', r'Vector3(\1,\2,0)', source)
    source=source.replace('normal:Vector3::UP,hit:self.hit()', 'normal:Vector3::UP,hit:self.hit(),face_index:4')
    source=source.replace('->Option<MotionFractions>', '->Option<(MotionFractions,Option<RestHit3D>)>')
    source=source.replace('Some(MotionFractions{safe:', 'Some((MotionFractions{safe:').replace('unsafe_fraction:0.75})','unsafe_fraction:0.75},None))')
    source=source.replace(' fn rest_info(', ' fn closest_point_to_object_volume(&self,_object:Rid,point:Vector3)->Vector3{point}\n fn rest_info(')
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();f=Fixture(args.output)
    try:
        f.write('space.rs',SOURCE);f.write('space3.rs',three_dimensional(SOURCE))
        f.write('probe.gd',PROBE);f.write('probe3.gd',three_dimensional(PROBE).replace('res://space.rs','res://space3.rs'))
        f.build()
        checks=[]
        for dimension,probe in [(2,'probe.gd'),(3,'probe3.gd')]:
            output=f.run(f'runtime-{dimension}d',[f.godot,'--headless','--path',str(f.project),'--script','res://'+probe])
            errors=[line for line in output.splitlines() if line.startswith(('ERROR:','SCRIPT ERROR:'))]
            allowed=lambda line:line=='ERROR: Required object "rp_ray_query" is null.' or line.startswith('ERROR: [panic ') or (line.startswith('ERROR: Rust native query ') and line.endswith('panicked: expected native query panic'))
            if 'NATIVE_SPACE_PASS' not in output or any(not allowed(line) for line in errors):raise RuntimeError(output[-9000:])
            if sum(line.startswith('ERROR: Rust native query ') for line in errors)!=6:raise RuntimeError('Missing individual callback panic containment')
            if errors.count('ERROR: Required object "rp_ray_query" is null.')!=1:raise RuntimeError('Missing native wrong-type rejection')
            checks+=json.loads(next(line.removeprefix('SPACE_CHECKS ') for line in output.splitlines() if line.startswith('SPACE_CHECKS ')))
            if output.count('SPACE_ENDPOINT_DROP')!=4 or output.count('SPACE_ENDPOINT_INSTALL')!=4:raise RuntimeError('Native endpoints survived revision/detach/free')
            checks.append(f'{dimension}d-endpoint-drop-balance')
        f.editor_probe(EDITOR_PROBE)
        inert=f.run('inert-editor',[f.godot,'--headless','--editor','--path',str(f.project)],timeout=60)
        if 'NATIVE_EDITOR_INERT_PASS' not in inert or 'ERROR:' in inert or 'SPACE_ENDPOINT_INSTALL' in inert:raise RuntimeError(inert[-6000:])
        checks.append('native-non-tool-editor-inert')
        assertions=[]
        for dimension in [2,3]:
            prefix=f'{dimension}d-'
            for method,individual in {
                'intersect_ray':['ray-native-output','checked-collider-identity','freed-collider-not-retained','detach-drop-before-collider-validation'],
                'intersect_point':['point-bounded-1','point-bounded-2','point-bounded-7','shape-collider-identity'],
                'intersect_shape':['shape-bounded-1','shape-bounded-2','shape-bounded-7'],
                'cast_motion':['motion-real-width','invalid-fractions-rejected'],
                'collide_shape':['contact-pairs-bounded-1','contact-pairs-bounded-2','contact-pairs-bounded-7'],
                'rest_info':['rest-native-output'],
            }.items():
                names=[prefix+name for name in individual+['native-panic-containment','native-panic-recovery','endpoint-revision','detach-clears-endpoint','replacement-fresh-endpoint','endpoint-drop-balance']]+['native-non-tool-editor-inert']
                assertions.append({'id':f'PhysicsDirectSpaceState{dimension}DExtension._{method}','status':'pass','delivery':'engine','checks':names})
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'contract_assertions':assertions})
        print('Twelve native 2D/3D query interfaces PASS')
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(error)});raise

if __name__=='__main__':main()
