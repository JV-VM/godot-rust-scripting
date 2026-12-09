#!/usr/bin/env python3
"""Native virtuals, real GUI/picking delivery, and freed-signal-provider recovery."""
import argparse,json
from pathlib import Path
from qualification_common import Fixture,write_json, display_args, driver_args, DISPLAY_NAME

def script(base,fields,body):
 return '// godot-rust-script\n// godot-rust-base: '+base+'\nuse godot::prelude::*;\n#[derive(Default,crate::RustScriptProperties)]pub struct Script{'+fields+'}\n#[crate::rust_script(fields)]impl Script{'+body+'}\n'
SOURCES={
 'control.rs':script('Control','#[export] hits:i64,#[export] gui:i64,#[export] tips:i64,', '''
 #[virtual_method]fn _get_tooltip(&mut self,_point:Vector2)->GString{self.tips+=1;"Rust native tooltip".into()}
 #[virtual_method]fn _has_point(&mut self,point:Vector2)->bool{self.hits+=1;point.x>=0.0&&point.x<60.0}
 #[virtual_method]fn _gui_input(&mut self,_event:Gd<godot::classes::InputEvent>){self.gui+=1;}
 '''.replace('#[virtual_method]fn _gui_input','#[callback]fn gui_input').replace('fn gui_input(&mut self,_event','fn gui_input(&mut self,_owner:&mut Gd<godot::classes::Object>,_event')),
 'node.rs':script('Node','#[export] shortcuts:i64,','#[virtual_method]fn _shortcut_input(&mut self,_event:Gd<godot::classes::InputEvent>){self.shortcuts+=1;}'),
 'resource.rs':script('Resource','#[export] resets:i64,','#[virtual_method]fn _reset_state(&mut self){self.resets+=1;}'),
 'pick2.rs':script('Area2D','#[export] picks:i64,','#[virtual_method]fn _input_event(&mut self,_viewport:Gd<godot::classes::Viewport>,_event:Gd<godot::classes::InputEvent>,_shape:i64){self.picks+=1;}'),
 'pick3.rs':script('Area3D','#[export] picks:i64,','#[virtual_method]fn _input_event(&mut self,_camera:Gd<godot::classes::Camera3D>,_event:Gd<godot::classes::InputEvent>,_position:Vector3,_normal:Vector3,_shape:i64){self.picks+=1;}'),
 'animation.rs':script('AnimationRootNode','#[export] ticks:i64,','#[virtual_method]fn _process(&mut self,_time:f64,_seek:bool,_external:bool,_test_only:bool)->f64{self.ticks+=1;0.5}'),
 'invalid.rs':script('Resource','','#[virtual_method]fn _get_tooltip(&self,_position:Vector2)->GString{"bad base".into()}'),
 'invalid_type.rs':script('Control','','#[virtual_method]fn _get_tooltip(&self,_position:Vector3)->i64{0}'),
 'signals.rs':'''// godot-rust-script
use godot::prelude::*;use std::{rc::Rc,cell::Cell};
#[derive(Default,crate::RustScriptProperties)]pub struct Script{scope:crate::async_scope::AsyncScope,status:Rc<Cell<i64>>}
#[crate::rust_script(fields)]impl Script{
 #[func]fn watch(&mut self,provider:Gd<godot::classes::Object>){
  let signal=godot::builtin::Signal::from_object_signal(&provider,"ping");
  let wait=crate::async_scope::wait_signal(signal).unwrap();let status=self.status.clone();
  self.scope.spawn(async move{status.set(match wait.await{Ok(_)=>1,Err(crate::async_scope::SignalWaitError::ProviderFreed)=>2,Err(_)=>3});}).unwrap();
 }
 #[func]fn status(&self)->i64{self.status.get()}
 #[func]fn cancel(&mut self){self.scope.cancel_all();}
 #[func]fn pending(&mut self)->i64{self.scope.reap() as i64}
}
''',
}
PROBE='''extends SceneTree
var failed:=false
func check(ok:bool,message:String)->void:
 if not ok:failed=true;push_error(message)
func frames(count:int)->void:
 for i in range(count):await process_frame
func mouse(point:Vector2)->void:
 if DisplayServer.get_name()!="headless":root.warp_mouse(point)
 var motion:=InputEventMouseMotion.new();motion.position=point;motion.global_position=point;root.push_input(motion,true)
 for pressed in [true,false]:
  var event:=InputEventMouseButton.new();event.position=point;event.global_position=point;event.button_index=MOUSE_BUTTON_LEFT;event.pressed=pressed
  root.push_input(event,true)
  for i in range(4):await physics_frame
func _initialize()->void:run.call_deferred()
func run()->void:
 root.size=Vector2i(640,480);root.physics_object_picking=true
 var control:=Control.new();control.set_script(load("res://control.rs"));control.position=Vector2(420,20);control.size=Vector2(150,80);root.add_child(control)
 check(control.get_tooltip(Vector2(1,1))=="Rust native tooltip" and control.get("tips")>0,"native tooltip query delivery")
 await mouse(Vector2(440,40))
 check(control.get("gui")>0 and control.get("hits")>0,"native GUI hit test and input delivery")
 var accepted:int=control.get("gui")
 await mouse(Vector2(530,40))
 check(control.get("gui")==accepted,"native hit-test rejection")
 var shortcut:=Node.new();shortcut.set_script(load("res://node.rs"));root.add_child(shortcut)
 check(shortcut.is_processing_shortcut_input(),"native automatic shortcut scheduling")
 var key:=InputEventKey.new();key.keycode=KEY_F8;key.pressed=true;root.push_input(key,true);await frames(3)
 check(shortcut.get("shortcuts")>0,"native shortcut callback delivery")
 var resource:=Resource.new();resource.set_script(load("res://resource.rs"));resource.reset_state()
 check(resource.get("resets")==1,"native Resource.reset_state delivery")
 check(not load("res://invalid.rs").can_instantiate(),"wrong-base virtual rejected")
 check(not load("res://invalid_type.rs").can_instantiate(),"wrong-signature virtual rejected")
 check(not load("res://invalid.rs").native_contract_errors().is_empty(),"contract failure diagnostics")
 var player:=AnimationPlayer.new();player.name="Player";root.add_child(player)
 var library:=AnimationLibrary.new();var animation:=Animation.new();animation.length=1.0;library.add_animation("idle",animation);player.add_animation_library("",library)
 var animation_root=load("res://animation.rs").instantiate([])
 check(animation_root!=null,"native AnimationRootNode construction")
 var tree:=AnimationTree.new();tree.name="AnimationTree";root.add_child(tree);tree.anim_player=NodePath("../Player");tree.tree_root=animation_root;tree.active=true
 var area2:=Area2D.new();area2.position=Vector2(320,240);area2.set_script(load("res://pick2.rs"));var shape2:=CollisionShape2D.new();var rectangle:=RectangleShape2D.new();rectangle.size=Vector2(48,48);shape2.shape=rectangle;area2.add_child(shape2);root.add_child(area2)
 var camera:=Camera3D.new();camera.position=Vector3(0,0,8);root.add_child(camera);camera.make_current()
 var area3:=Area3D.new();area3.set_script(load("res://pick3.rs"));var shape3:=CollisionShape3D.new();shape3.shape=BoxShape3D.new();area3.add_child(shape3);root.add_child(area3)
 for i in range(8):await physics_frame
 await mouse(Vector2(320,240))
 check(area2.get("picks")>0,"native physics picking 2D delivery")
 check(area3.get("picks")>0,"native physics picking 3D delivery")
 check(animation_root.get("ticks")>0,"AnimationNode native process must not use Node frame callback ABI")
 var actor:=Node.new();actor.set_script(load("res://signals.rs"));root.add_child(actor)
 var provider:=Node.new();provider.add_user_signal("ping");root.add_child(provider)
 actor.call("watch",provider);await frames(3);provider.emit_signal("ping");await frames(4)
 check(actor.call("status")==1 and actor.call("pending")==0,"signal wait emission and cleanup")
 actor.call("watch",provider);await frames(3);provider.free();await frames(6)
 check(actor.call("status")==2 and actor.call("pending")==0,"freed provider terminates signal wait")
 var reference:=RefCounted.new();reference.add_user_signal("ping")
 actor.call("watch",reference);await frames(3)
 var weak=weakref(reference);reference=null;await frames(6)
 check(weak.get_ref()==null and actor.call("status")==2,"signal future never retains RefCounted provider")
 var threaded:=RefCounted.new();threaded.add_user_signal("ping")
 actor.call("watch",threaded);await frames(3)
 var worker:=Thread.new();check(worker.start(func():threaded.emit_signal("ping"))==OK,"native signal worker starts");worker.wait_to_finish();await frames(6)
 check(actor.call("status")==1 and threaded.get_signal_connection_list("ping").is_empty(),"worker signal emission completes safely on main")
 var live:=Node.new();live.add_user_signal("ping");root.add_child(live);actor.call("watch",live);await frames(3);actor.call("cancel");await frames(4)
 check(live.get_signal_connection_list("ping").is_empty(),"scope cancellation disconnects signal wait")
 actor.call("watch",live);await frames(3);actor.queue_free();await frames(4);live.emit_signal("ping");await frames(3)
 check(live.get_signal_connection_list("ping").is_empty(),"owner destruction detaches pending signal wait")
 if not failed:print("NATIVE_RUNTIME_PASS")
 quit(1 if failed else 0)
'''

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--gui',action='store_true');a=p.parse_args();f=Fixture(a.output)
 try:
  for name,source in SOURCES.items():f.write(name,source)
  f.build();f.write('probe.gd',PROBE)
  prefix=[*display_args(), '--rendering-method','gl_compatibility',*driver_args(), '--audio-driver','Dummy'] if a.gui else ['--headless']
  output=f.run('runtime',[f.godot,*prefix,'--path',str(f.project),'--script','res://probe.gd'],timeout=120)
  if 'NATIVE_RUNTIME_PASS' not in output or 'ERROR:' in output:raise RuntimeError(output[-7000:])
  write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'display':DISPLAY_NAME if a.gui else 'headless','checks':['animation-process','native-tooltip','gui-hit-test','shortcut-input','resource-reset','2d-picking','3d-picking','signature-rejection','signal-emission','worker-signal','refcounted-provider-freed','provider-freed','scope-cancel','owner-freed'],
      'contract_assertions': [{'id': 'feature.signal-futures',
        'status': 'pass',
        'delivery': 'workflow',
        'checks': ['signal-emission',
                   'worker-signal',
                   'refcounted-provider-freed',
                   'provider-freed',
                   'scope-cancel',
                   'owner-freed']}]})
  print('Native virtual/input/signal lifecycle PASS')
 except Exception as error:write_json(f.root/'result.json',{'status':'fail','error':str(error)});raise
if __name__=='__main__':main()
