"""Typed callbacks with native-event and direct-invocation evidence kept distinct."""
COMMON='''use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script{calls:i64}
impl RustObjectScript for Script{
 crate::rust_script_properties!(calls:i64);
 BODY
}
'''
def script(base,body):return '// godot-rust-script\n// godot-rust-base: '+base+'\n'+COMMON.replace('BODY',body)
SOURCES={
 'draw.rs':script('Node2D','''fn draw(&mut self,owner:&mut Gd<Object>){self.calls+=1;owner.clone().cast::<godot::classes::CanvasItem>().draw_line(Vector2::ZERO,Vector2::new(20.0,20.0),Color::RED);}'''),
 'control.rs':script('Control','''fn get_minimum_size(&mut self,_owner:&mut Gd<Object>)->Vector2{self.calls+=1;Vector2::new(80.0,32.0)}
 fn has_point(&mut self,_owner:&mut Gd<Object>,point:Vector2)->bool{point.x>=0.0}'''),
 'forces2.rs':script('RigidBody2D','''fn integrate_forces_2d(&mut self,_owner:&mut Gd<Object>,state:&mut Gd<godot::classes::PhysicsDirectBodyState2D>){self.calls+=1;state.set_linear_velocity(Vector2::new(3.0,0.0));}'''),
 'forces3.rs':script('RigidBody3D','''fn integrate_forces_3d(&mut self,_owner:&mut Gd<Object>,state:&mut Gd<godot::classes::PhysicsDirectBodyState3D>){self.calls+=1;state.set_linear_velocity(Vector3::new(3.0,0.0,0.0));}'''),
 'resource.rs':script('Resource','''fn setup_local_to_scene(&mut self,_owner:&mut Gd<Object>){self.calls+=1;}'''),
 'warnings.rs':script('Node','''fn is_editor_tool(&self)->bool{true}
 fn get_configuration_warnings(&mut self,_owner:&mut Gd<Object>)->PackedStringArray{let mut values=PackedStringArray::new();values.push("Rust configuration warning");values}'''),
 'pick2.rs':script('Area2D','''fn input_event_2d(&mut self,_owner:&mut Gd<Object>,_viewport:Gd<godot::classes::Viewport>,_event:Gd<godot::classes::InputEvent>,shape:i32){self.calls=shape as i64;}'''),
 'pick3.rs':script('Area3D','''fn input_event_3d(&mut self,_owner:&mut Gd<Object>,_camera:Gd<godot::classes::Camera3D>,_event:Gd<godot::classes::InputEvent>,_position:Vector3,_normal:Vector3,shape:i32){self.calls=shape as i64;}'''),
 'invalid_base.rs':script('Resource','''fn draw(&mut self,_owner:&mut Gd<Object>){}'''),
 'control_child.rs':'''// godot-rust-script
// godot-rust-extends: res://control.rs
use godot::prelude::*;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script{}
'''
}
PROBE='''extends SceneTree
func check(value:bool,message:String)->bool:
    if value:return true
    push_error(message);quit(1);return false
func _initialize():call_deferred("run")
func run():
    var draw=Node2D.new();draw.set_script(load("res://draw.rs"));root.add_child(draw);draw.queue_redraw()
    var control=Control.new();control.set_script(load("res://control.rs"));root.add_child(control)
    if not check(control.get_minimum_size()==Vector2(80,32) and control.get("calls")>0,"Native minimum-size callback failed"):return
    if not check(control.call("_has_point",Vector2(1,1)) and not control.call("_has_point",Vector2(-1,1)),"Typed point callback failed"):return
    var child=Control.new();child.set_script(load("res://control_child.rs"));root.add_child(child)
    if not check(child.get_minimum_size()==Vector2(80,32),"Inherited query lost the parent implementation"):return
    var body2=RigidBody2D.new();var shape2=CollisionShape2D.new();shape2.shape=RectangleShape2D.new();body2.add_child(shape2)
    body2.gravity_scale=0;body2.can_sleep=false;body2.set_script(load("res://forces2.rs"));root.add_child(body2)
    var body3=RigidBody3D.new();var shape3=CollisionShape3D.new();shape3.shape=BoxShape3D.new();body3.add_child(shape3)
    body3.gravity_scale=0;body3.can_sleep=false;body3.set_script(load("res://forces3.rs"));root.add_child(body3)
    var resource=Resource.new();resource.set_script(load("res://resource.rs"));resource.setup_local_to_scene()
    if not check(resource.get("calls")==1,"Native Resource.setup_local_to_scene callback failed"):return
    var warning=Node.new();warning.set_script(load("res://warnings.rs"));root.add_child(warning)
    if not check(warning.call("_get_configuration_warnings")==PackedStringArray(["Rust configuration warning"]),"Typed configuration warning callback failed"):return
    var input2=Area2D.new();input2.set_script(load("res://pick2.rs"));root.add_child(input2)
    var event=InputEventMouseButton.new();input2.call("_input_event",root,event,7)
    if not check(input2.get("calls")==7,"Typed 2D picking callback failed"):return
    var input3=Area3D.new();input3.set_script(load("res://pick3.rs"));root.add_child(input3)
    var camera=Camera3D.new();input3.call("_input_event",camera,event,Vector3.ZERO,Vector3.UP,9)
    if not check(input3.get("calls")==9,"Typed 3D picking callback failed"):return
    camera.free()
    var info={}
    for method in load("res://control.rs").get_script_method_list():
        if method.name=="_get_minimum_size":info=method
    if not check(info["return"].type==TYPE_VECTOR2,"Class-specific return metadata missing"):return
    if not check(not load("res://invalid_base.rs").can_instantiate(),"Incompatible native callback/base accepted"):return
    for i in range(20):await physics_frame
    await process_frame;await process_frame
    if not check(draw.get("calls")>0,"CanvasItem redraw did not invoke Rust draw"):return
    if not check(body2.get("calls")>0 and body3.get("calls")>0,"Physics stepping did not invoke both typed state callbacks"):return
    if not check(is_equal_approx(body2.linear_velocity.x,3) and is_equal_approx(body3.linear_velocity.x,3),"Rust callback did not apply native physics state"):return
    print("CLASS_CALLBACK_CONTRACT_PASS");quit(0)
'''
