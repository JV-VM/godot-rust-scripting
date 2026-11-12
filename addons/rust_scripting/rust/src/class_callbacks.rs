//! Cold-path callbacks specific to native Godot classes. Physics state never enters a deferred queue.
use crate::{bridge::RustObjectScript, editor::CallbackMethods};
use godot::{
    classes::{ClassDb, Object},
    prelude::*,
    register::info::{MethodInfo, PropertyInfo},
};
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Kind {
    Draw,
    MinimumSize,
    HasPoint,
    Forces2D,
    Forces3D,
    Warnings,
    LocalScene,
    Pick2D,
    Pick3D,
}
const ALL: &[Kind] = &[
    Kind::Draw,
    Kind::MinimumSize,
    Kind::HasPoint,
    Kind::Forces2D,
    Kind::Forces3D,
    Kind::Warnings,
    Kind::LocalScene,
    Kind::Pick2D,
    Kind::Pick3D,
];
pub(crate) fn active(caps: &CallbackMethods, base: &StringName) -> Vec<Kind> {
    ALL.iter()
        .copied()
        .filter(|kind| {
            kind.enabled(caps) && ClassDb::singleton().is_parent_class(base, kind.base())
        })
        .collect()
}
pub(crate) fn errors(caps: &CallbackMethods, base: &StringName) -> Vec<String> {
    let mut errors:Vec<_>=ALL.iter()
        .filter(|kind| {
            kind.enabled(caps) && !ClassDb::singleton().is_parent_class(base, kind.base())
        })
        .map(|kind| {
            format!(
                "Rust callback {} requires a {}-derived base",
                kind.rust_name(),
                kind.base()
            )
        })
        .collect();
    if caps.gui_input && !ClassDb::singleton().is_parent_class(base,"Control") {errors.push("Rust gui_input callback requires a Control-derived base".into());}
    errors
}
impl Kind {
    pub(crate) fn name(self) -> &'static str {
        match self {
            Self::Draw => "_draw",
            Self::MinimumSize => "_get_minimum_size",
            Self::HasPoint => "_has_point",
            Self::Forces2D => "_integrate_forces",
            Self::Forces3D => "_integrate_forces",
            Self::Warnings => "_get_configuration_warnings",
            Self::LocalScene => "_setup_local_to_scene",
            Self::Pick2D => "_input_event",
            Self::Pick3D => "_input_event",
        }
    }
    pub(crate) fn rust_name(self) -> &'static str {
        match self {
            Self::Draw => "draw",
            Self::MinimumSize => "get_minimum_size",
            Self::HasPoint => "has_point",
            Self::Forces2D => "integrate_forces_2d",
            Self::Forces3D => "integrate_forces_3d",
            Self::Warnings => "get_configuration_warnings",
            Self::LocalScene => "setup_local_to_scene",
            Self::Pick2D => "input_event_2d",
            Self::Pick3D => "input_event_3d",
        }
    }
    pub(crate) fn base(self) -> &'static str {
        match self {
            Self::Draw => "CanvasItem",
            Self::MinimumSize => "Control",
            Self::HasPoint => "Control",
            Self::Forces2D => "RigidBody2D",
            Self::Forces3D => "RigidBody3D",
            Self::Warnings => "Node",
            Self::LocalScene => "Resource",
            Self::Pick2D => "CollisionObject2D",
            Self::Pick3D => "CollisionObject3D",
        }
    }
    fn enabled(self, caps: &CallbackMethods) -> bool {
        match self {
            Self::Draw => caps.draw,
            Self::MinimumSize => caps.get_minimum_size,
            Self::HasPoint => caps.has_point,
            Self::Forces2D => caps.integrate_forces_2d,
            Self::Forces3D => caps.integrate_forces_3d,
            Self::Warnings => caps.get_configuration_warnings,
            Self::LocalScene => caps.setup_local_to_scene,
            Self::Pick2D => caps.input_event_2d,
            Self::Pick3D => caps.input_event_3d,
        }
    }
    pub(crate) fn info(self) -> MethodInfo {
        let arguments = match self {
            Self::Draw => vec![],
            Self::MinimumSize => vec![],
            Self::HasPoint => vec![PropertyInfo::new_var::<Vector2>("point")],
            Self::Forces2D => vec![PropertyInfo::new_var::<
                Gd<godot::classes::PhysicsDirectBodyState2D>,
            >("state")],
            Self::Forces3D => vec![PropertyInfo::new_var::<
                Gd<godot::classes::PhysicsDirectBodyState3D>,
            >("state")],
            Self::Warnings => vec![],
            Self::LocalScene => vec![],
            Self::Pick2D => vec![
                PropertyInfo::new_var::<Gd<godot::classes::Viewport>>("viewport"),
                PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>("event"),
                PropertyInfo::new_var::<i32>("shape"),
            ],
            Self::Pick3D => vec![
                PropertyInfo::new_var::<Gd<godot::classes::Camera3D>>("camera"),
                PropertyInfo::new_var::<Gd<godot::classes::InputEvent>>("event"),
                PropertyInfo::new_var::<Vector3>("position"),
                PropertyInfo::new_var::<Vector3>("normal"),
                PropertyInfo::new_var::<i32>("shape"),
            ],
        };
        let mut info = crate::script::method_info(self.name(), 0, arguments);
        match self {
            Self::MinimumSize => info.return_type = PropertyInfo::new_var::<Vector2>(""),
            Self::HasPoint => info.return_type = PropertyInfo::new_var::<bool>(""),
            Self::Warnings => info.return_type = PropertyInfo::new_var::<PackedStringArray>(""),
            _ => {}
        };
        info
    }
    pub(crate) fn arity(self) -> usize {
        match self {
            Self::HasPoint | Self::Forces2D | Self::Forces3D => 1,
            Self::Pick2D => 3,
            Self::Pick3D => 5,
            _ => 0,
        }
    }
    pub(crate) fn invoke(
        self,
        behavior: &mut dyn RustObjectScript,
        owner: &mut Gd<Object>,
        args: &[&Variant],
    ) -> Result<Variant, &'static str> {
        if args.len() != self.arity() {
            return Err("wrong argument count");
        }
        match self {
            Self::Draw => {
                behavior.draw(owner);
                Ok(Variant::nil())
            }
            Self::MinimumSize => Ok(behavior.get_minimum_size(owner).to_variant()),
            Self::HasPoint => {
                let point = args[0]
                    .try_to::<Vector2>()
                    .map_err(|_| "invalid argument type")?;
                Ok(behavior.has_point(owner, point).to_variant())
            }
            Self::Forces2D => {
                let mut state = args[0]
                    .try_to::<Gd<godot::classes::PhysicsDirectBodyState2D>>()
                    .map_err(|_| "invalid argument type")?;
                behavior.integrate_forces_2d(owner, &mut state);
                Ok(Variant::nil())
            }
            Self::Forces3D => {
                let mut state = args[0]
                    .try_to::<Gd<godot::classes::PhysicsDirectBodyState3D>>()
                    .map_err(|_| "invalid argument type")?;
                behavior.integrate_forces_3d(owner, &mut state);
                Ok(Variant::nil())
            }
            Self::Warnings => Ok(behavior.get_configuration_warnings(owner).to_variant()),
            Self::LocalScene => {
                behavior.setup_local_to_scene(owner);
                Ok(Variant::nil())
            }
            Self::Pick2D => {
                let viewport = args[0]
                    .try_to::<Gd<godot::classes::Viewport>>()
                    .map_err(|_| "invalid argument type")?;
                let event = args[1]
                    .try_to::<Gd<godot::classes::InputEvent>>()
                    .map_err(|_| "invalid argument type")?;
                let shape = args[2]
                    .try_to::<i32>()
                    .map_err(|_| "invalid argument type")?;
                behavior.input_event_2d(owner, viewport, event, shape);
                Ok(Variant::nil())
            }
            Self::Pick3D => {
                let camera = args[0]
                    .try_to::<Gd<godot::classes::Camera3D>>()
                    .map_err(|_| "invalid argument type")?;
                let event = args[1]
                    .try_to::<Gd<godot::classes::InputEvent>>()
                    .map_err(|_| "invalid argument type")?;
                let position = args[2]
                    .try_to::<Vector3>()
                    .map_err(|_| "invalid argument type")?;
                let normal = args[3]
                    .try_to::<Vector3>()
                    .map_err(|_| "invalid argument type")?;
                let shape = args[4]
                    .try_to::<i32>()
                    .map_err(|_| "invalid argument type")?;
                behavior.input_event_3d(owner, camera, event, position, normal, shape);
                Ok(Variant::nil())
            }
        }
    }
}
