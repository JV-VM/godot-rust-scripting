//! Typed native endpoints for the PhysicsServer2D/3D extension callbacks that
//! exchange engine-owned buffers. Every other server virtual keeps using the
//! attached script; Godot only reaches these native implementations when the
//! script does not declare the method, which generic dispatch refuses to do for
//! pointer signatures.
use std::ffi::c_void;
use std::sync::{Arc, Mutex};

use godot::builtin::real;
use godot::classes::native::{
    ObjectId, PhysicsServer2DExtensionMotionResult, PhysicsServer3DExtensionMotionCollision,
    PhysicsServer3DExtensionMotionResult,
};
use godot::classes::{PhysicsServer2DExtension, PhysicsServer3DExtension};
use godot::meta::conv::RawPtr;
use godot::prelude::*;

use crate::native_spaces::guarded;

/// Callback-scoped access to the motion test's exclusion lists. Godot keeps
/// them in thread-local storage only for the duration of the call, so the
/// context cannot escape the callback.
pub struct MotionContext2D<'a> {
    base: Gd<PhysicsServer2DExtension>,
    lifetime: std::marker::PhantomData<&'a ()>,
    local: std::marker::PhantomData<*const ()>,
}

impl MotionContext2D<'_> {
    pub fn is_body_excluded(&self, body: Rid) -> bool {
        self.base.body_test_motion_is_excluding_body(body)
    }
    pub fn is_object_excluded(&self, object: u64) -> bool {
        self.base.body_test_motion_is_excluding_object(object)
    }
}

pub struct MotionContext3D<'a> {
    base: Gd<PhysicsServer3DExtension>,
    lifetime: std::marker::PhantomData<&'a ()>,
    local: std::marker::PhantomData<*const ()>,
}

impl MotionContext3D<'_> {
    pub fn is_body_excluded(&self, body: Rid) -> bool {
        self.base.body_test_motion_is_excluding_body(body)
    }
    pub fn is_object_excluded(&self, object: u64) -> bool {
        self.base.body_test_motion_is_excluding_object(object)
    }
}

pub struct BodyMotion2D<'a> {
    pub context: MotionContext2D<'a>,
    pub body: Rid,
    pub from: Transform2D,
    pub motion: Vector2,
    pub margin: real,
    pub collide_separation_ray: bool,
    pub recovery_as_collision: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct MotionCollision2D {
    pub point: Vector2,
    pub normal: Vector2,
    pub collider_velocity: Vector2,
    pub depth: real,
    pub safe_fraction: real,
    pub unsafe_fraction: real,
    pub local_shape: i32,
    pub collider_id: u64,
    pub collider: Rid,
    pub collider_shape: i32,
}

/// `collision: None` reports free motion: Godot then expects `travel` to be the
/// full motion and `remainder` to be zero.
#[derive(Clone, Copy, Debug)]
pub struct MotionTest2D {
    pub travel: Vector2,
    pub remainder: Vector2,
    pub collision: Option<MotionCollision2D>,
}

#[derive(Clone, Copy, Debug)]
pub struct BodyShapeQuery2D {
    pub body: Rid,
    pub body_shape: i32,
    pub shape: Rid,
    pub shape_transform: Transform2D,
    pub motion: Vector2,
}

#[derive(Clone, Copy, Debug)]
pub struct ShapePairQuery2D {
    pub shape_a: Rid,
    pub transform_a: Transform2D,
    pub motion_a: Vector2,
    pub shape_b: Rid,
    pub transform_b: Transform2D,
    pub motion_b: Vector2,
}

/// Independent, thread-compatible server state (Arc/Mutex/atomics). Godot may
/// call these from the physics thread. Contact pairs are `[on_a, on_b]`; at
/// most `capacity` pairs are written.
pub trait ServerQueries2D: Send + Sync + 'static {
    fn body_test_motion(&self, query: BodyMotion2D) -> MotionTest2D;
    fn body_collide_shape(&self, query: BodyShapeQuery2D, capacity: usize) -> Vec<[Vector2; 2]>;
    fn shape_collide(&self, query: ShapePairQuery2D, capacity: usize) -> Vec<[Vector2; 2]>;
}

pub struct BodyMotion3D<'a> {
    pub context: MotionContext3D<'a>,
    pub body: Rid,
    pub from: Transform3D,
    pub motion: Vector3,
    pub margin: real,
    /// Requested collisions, already clamped to Godot's fixed capacity of 32.
    pub max_collisions: usize,
    pub collide_separation_ray: bool,
    pub recovery_as_collision: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct MotionCollision3D {
    pub position: Vector3,
    pub normal: Vector3,
    pub collider_velocity: Vector3,
    pub collider_angular_velocity: Vector3,
    pub depth: real,
    pub local_shape: i32,
    pub collider_id: u64,
    pub collider: Rid,
    pub collider_shape: i32,
}

/// An empty `collisions` list reports free motion. Fractions describe the
/// deepest collision when there is one.
#[derive(Clone, Debug)]
pub struct MotionTest3D {
    pub travel: Vector3,
    pub remainder: Vector3,
    pub depth: real,
    pub safe_fraction: real,
    pub unsafe_fraction: real,
    pub collisions: Vec<MotionCollision3D>,
}

pub trait ServerQueries3D: Send + Sync + 'static {
    fn body_test_motion(&self, query: BodyMotion3D) -> MotionTest3D;
}

const MAX_COLLISIONS_3D: usize = 32;

fn finite2(values: &[Vector2]) -> bool {
    values.iter().all(|v| v.x.is_finite() && v.y.is_finite())
}

fn finite3(values: &[Vector3]) -> bool {
    values.iter().all(|v| v.x.is_finite() && v.y.is_finite() && v.z.is_finite())
}

fn fractions(safe: real, unsafe_fraction: real) -> bool {
    safe.is_finite() && unsafe_fraction.is_finite() && 0.0 <= safe && safe <= unsafe_fraction && unsafe_fraction <= 1.0
}

fn valid_2d(test: &MotionTest2D) -> bool {
    finite2(&[test.travel, test.remainder])
        && test.collision.is_none_or(|c| {
            finite2(&[c.point, c.normal, c.collider_velocity])
                && c.depth.is_finite()
                && fractions(c.safe_fraction, c.unsafe_fraction)
        })
}

fn valid_3d(test: &MotionTest3D, maximum: usize) -> bool {
    finite3(&[test.travel, test.remainder])
        && test.depth.is_finite()
        && test.collisions.len() <= maximum
        && (test.collisions.is_empty() || fractions(test.safe_fraction, test.unsafe_fraction))
        && test.collisions.iter().all(|c| {
            finite3(&[c.position, c.normal, c.collider_velocity, c.collider_angular_velocity]) && c.depth.is_finite()
        })
}

fn native_2d(test: &MotionTest2D) -> PhysicsServer2DExtensionMotionResult {
    let collision = test.collision.unwrap_or(MotionCollision2D {
        point: Vector2::ZERO,
        normal: Vector2::ZERO,
        collider_velocity: Vector2::ZERO,
        depth: 0.0,
        safe_fraction: 0.0,
        unsafe_fraction: 0.0,
        local_shape: 0,
        collider_id: 0,
        collider: Rid::Invalid,
        collider_shape: 0,
    });
    PhysicsServer2DExtensionMotionResult {
        travel: test.travel,
        remainder: test.remainder,
        collision_point: collision.point,
        collision_normal: collision.normal,
        collider_velocity: collision.collider_velocity,
        collision_depth: collision.depth,
        collision_safe_fraction: collision.safe_fraction,
        collision_unsafe_fraction: collision.unsafe_fraction,
        collision_local_shape: collision.local_shape,
        collider_id: ObjectId { id: collision.collider_id },
        collider: collision.collider,
        collider_shape: collision.collider_shape,
    }
}

fn empty_collision_3d() -> PhysicsServer3DExtensionMotionCollision {
    PhysicsServer3DExtensionMotionCollision {
        position: Vector3::ZERO,
        normal: Vector3::ZERO,
        collider_velocity: Vector3::ZERO,
        collider_angular_velocity: Vector3::ZERO,
        depth: 0.0,
        local_shape: 0,
        collider_id: ObjectId { id: 0 },
        collider: Rid::Invalid,
        collider_shape: 0,
    }
}

fn native_3d(test: &MotionTest3D) -> PhysicsServer3DExtensionMotionResult {
    let mut collisions: [PhysicsServer3DExtensionMotionCollision; MAX_COLLISIONS_3D] =
        std::array::from_fn(|_| empty_collision_3d());
    for (slot, c) in collisions.iter_mut().zip(&test.collisions) {
        *slot = PhysicsServer3DExtensionMotionCollision {
            position: c.position,
            normal: c.normal,
            collider_velocity: c.collider_velocity,
            collider_angular_velocity: c.collider_angular_velocity,
            depth: c.depth,
            local_shape: c.local_shape,
            collider_id: ObjectId { id: c.collider_id },
            collider: c.collider,
            collider_shape: c.collider_shape,
        };
    }
    PhysicsServer3DExtensionMotionResult {
        travel: test.travel,
        remainder: test.remainder,
        collision_depth: test.depth,
        collision_safe_fraction: test.safe_fraction,
        collision_unsafe_fraction: test.unsafe_fraction,
        collision_count: test.collisions.len() as i32,
        collisions,
    }
}

/// Writes at most `maximum` contact pairs into Godot's `Vector2[2 * maximum]`.
///
/// # Safety
/// `output` must be the engine-lent array of `2 * maximum` Vector2 slots and
/// `count` its exclusive result counter, both valid for this call.
unsafe fn write_pairs(output: *mut c_void, maximum: i32, count: *mut i32, pairs: Vec<[Vector2; 2]>) -> bool {
    let pairs: Vec<_> = pairs.into_iter().take(maximum.max(0) as usize).collect();
    if !pairs.iter().all(|pair| finite2(pair)) {
        godot_error!("Rust physics server returned a non-finite contact pair");
        return false;
    }
    let output = output.cast::<Vector2>();
    for (index, pair) in pairs.iter().enumerate() {
        unsafe {
            output.add(index * 2).write(pair[0]);
            output.add(index * 2 + 1).write(pair[1]);
        }
    }
    unsafe { count.write(pairs.len() as i32) };
    !pairs.is_empty()
}

/// Fallback for a required server virtual that the attached script does not
/// define. Godot calls the script first, so this only runs for a missing method.
pub(crate) fn missing_server_method<T: Default>(class: &str, method: &str) -> T {
    godot_error!("{class}: the attached Rust script must implement {method}");
    T::default()
}

pub(crate) fn missing_server_enum<T: godot::obj::EngineEnum>(class: &str, method: &str) -> T {
    godot_error!("{class}: the attached Rust script must implement {method}");
    T::from_ord(0)
}

pub(crate) fn missing_server_rid(class: &str, method: &str) -> Rid {
    godot_error!("{class}: the attached Rust script must implement {method}");
    Rid::Invalid
}

fn endpoint<T: ?Sized>(slot: &Mutex<Option<Arc<T>>>) -> Option<Arc<T>> {
    slot.lock().unwrap_or_else(|e| e.into_inner()).clone()
}

/// Public native base for scripts implementing RustObjectScript::native_physics_server_2d.
/// Attach the script to this class instead of PhysicsServer2DExtension.
#[derive(GodotClass)]
#[class(base = PhysicsServer2DExtension, tool, init)]
pub struct RustPhysicsServer2D {
    pub(crate) endpoint: Arc<Mutex<Option<Arc<dyn ServerQueries2D>>>>,
    base: Base<PhysicsServer2DExtension>,
}

impl RustPhysicsServer2D {
    /// # Safety
    /// `result` is null or Godot's exclusively lent MotionResult for this call.
    pub(crate) unsafe fn test_motion(
        &self,
        body: Rid,
        from: Transform2D,
        motion: Vector2,
        margin: f32,
        collide_separation_ray: bool,
        recovery_as_collision: bool,
        result: RawPtr<*mut PhysicsServer2DExtensionMotionResult>,
    ) -> bool {
        guarded("server2d.body_test_motion", || {
            let Some(endpoint) = endpoint(&self.endpoint) else {
                godot_error!("RustPhysicsServer2D has no native_physics_server_2d endpoint");
                return false;
            };
            let test = endpoint.body_test_motion(BodyMotion2D {
                context: MotionContext2D {
                    base: self.base().clone(),
                    lifetime: std::marker::PhantomData,
                    local: std::marker::PhantomData,
                },
                body,
                from,
                motion,
                margin: margin as real,
                collide_separation_ray,
                recovery_as_collision,
            });
            drop(endpoint);
            // An invalid answer must not move the body: report no travel.
            let test = if valid_2d(&test) {
                test
            } else {
                godot_error!("Rust physics server returned an invalid 2D motion result");
                MotionTest2D { travel: Vector2::ZERO, remainder: motion, collision: None }
            };
            if !result.ptr().is_null() {
                // SAFETY: Godot lends one exclusively writable MotionResult for this call.
                unsafe { result.ptr().write(native_2d(&test)) };
            }
            test.collision.is_some()
        })
    }

    /// # Safety
    /// `results` holds 2 * `result_max` Vector2 slots and `result_count` is exclusive, both lent by Godot.
    pub(crate) unsafe fn collide_body_shape(
        &self,
        body: Rid,
        body_shape: i32,
        shape: Rid,
        shape_transform: Transform2D,
        motion: Vector2,
        results: RawPtr<*mut c_void>,
        result_max: i32,
        result_count: RawPtr<*mut i32>,
    ) -> bool {
        if result_count.ptr().is_null() {
            return false;
        }
        unsafe { result_count.ptr().write(0) };
        if result_max <= 0 || results.ptr().is_null() {
            return false;
        }
        guarded("server2d.body_collide_shape", || {
            let Some(endpoint) = endpoint(&self.endpoint) else { return false };
            let pairs = endpoint.body_collide_shape(
                BodyShapeQuery2D { body, body_shape, shape, shape_transform, motion },
                result_max as usize,
            );
            drop(endpoint);
            // SAFETY: the engine lends 2 * result_max Vector2 slots and the counter.
            unsafe { write_pairs(results.ptr(), result_max, result_count.ptr(), pairs) }
        })
    }

    /// # Safety
    /// Same buffer contract as `collide_body_shape`.
    pub(crate) unsafe fn collide_shapes(
        &self,
        shape_a: Rid,
        transform_a: Transform2D,
        motion_a: Vector2,
        shape_b: Rid,
        transform_b: Transform2D,
        motion_b: Vector2,
        results: RawPtr<*mut c_void>,
        result_max: i32,
        result_count: RawPtr<*mut i32>,
    ) -> bool {
        if result_count.ptr().is_null() {
            return false;
        }
        unsafe { result_count.ptr().write(0) };
        if result_max <= 0 || results.ptr().is_null() {
            return false;
        }
        guarded("server2d.shape_collide", || {
            let Some(endpoint) = endpoint(&self.endpoint) else { return false };
            let pairs = endpoint.shape_collide(
                ShapePairQuery2D { shape_a, transform_a, motion_a, shape_b, transform_b, motion_b },
                result_max as usize,
            );
            drop(endpoint);
            // SAFETY: the engine lends 2 * result_max Vector2 slots and the counter.
            unsafe { write_pairs(results.ptr(), result_max, result_count.ptr(), pairs) }
        })
    }
}

/// Public native base for scripts implementing RustObjectScript::native_physics_server_3d.
#[derive(GodotClass)]
#[class(base = PhysicsServer3DExtension, tool, init)]
pub struct RustPhysicsServer3D {
    pub(crate) endpoint: Arc<Mutex<Option<Arc<dyn ServerQueries3D>>>>,
    base: Base<PhysicsServer3DExtension>,
}

impl RustPhysicsServer3D {
    /// # Safety
    /// `result` is null or Godot's exclusively lent MotionResult for this call.
    pub(crate) unsafe fn test_motion(
        &self,
        body: Rid,
        from: Transform3D,
        motion: Vector3,
        margin: f32,
        max_collisions: i32,
        collide_separation_ray: bool,
        recovery_as_collision: bool,
        result: RawPtr<*mut PhysicsServer3DExtensionMotionResult>,
    ) -> bool {
        let maximum = (max_collisions.max(0) as usize).min(MAX_COLLISIONS_3D);
        guarded("server3d.body_test_motion", || {
            let Some(endpoint) = endpoint(&self.endpoint) else {
                godot_error!("RustPhysicsServer3D has no native_physics_server_3d endpoint");
                return false;
            };
            let test = endpoint.body_test_motion(BodyMotion3D {
                context: MotionContext3D {
                    base: self.base().clone(),
                    lifetime: std::marker::PhantomData,
                    local: std::marker::PhantomData,
                },
                body,
                from,
                motion,
                margin: margin as real,
                max_collisions: maximum,
                collide_separation_ray,
                recovery_as_collision,
            });
            drop(endpoint);
            let test = if valid_3d(&test, maximum) {
                test
            } else {
                godot_error!("Rust physics server returned an invalid 3D motion result");
                MotionTest3D {
                    travel: Vector3::ZERO,
                    remainder: motion,
                    depth: 0.0,
                    safe_fraction: 0.0,
                    unsafe_fraction: 0.0,
                    collisions: Vec::new(),
                }
            };
            if !result.ptr().is_null() {
                // SAFETY: Godot lends one exclusively writable MotionResult for this call.
                unsafe { result.ptr().write(native_3d(&test)) };
            }
            !test.collisions.is_empty()
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn collision() -> MotionCollision2D {
        MotionCollision2D {
            point: Vector2::new(1.0, 2.0),
            normal: Vector2::UP,
            collider_velocity: Vector2::ZERO,
            depth: 0.5,
            safe_fraction: 0.25,
            unsafe_fraction: 0.5,
            local_shape: 1,
            collider_id: 9,
            collider: Rid::Invalid,
            collider_shape: 2,
        }
    }

    #[test]
    fn motion_results_reject_invalid_fractions_and_non_finite_values() {
        let ok = MotionTest2D { travel: Vector2::ONE, remainder: Vector2::ZERO, collision: Some(collision()) };
        assert!(valid_2d(&ok));
        let mut inverted = ok;
        inverted.collision.as_mut().unwrap().safe_fraction = 0.75;
        assert!(!valid_2d(&inverted));
        let mut nan = ok;
        nan.travel.x = real::NAN;
        assert!(!valid_2d(&nan));
        let free = MotionTest2D { travel: Vector2::ONE, remainder: Vector2::ZERO, collision: None };
        assert!(valid_2d(&free));
    }

    #[test]
    fn native_2d_result_copies_every_collision_field() {
        let native = native_2d(&MotionTest2D {
            travel: Vector2::new(3.0, 4.0),
            remainder: Vector2::new(5.0, 6.0),
            collision: Some(collision()),
        });
        assert_eq!(native.travel, Vector2::new(3.0, 4.0));
        assert_eq!(native.collision_point, Vector2::new(1.0, 2.0));
        assert_eq!(native.collision_local_shape, 1);
        assert_eq!(native.collider_id.id, 9);
        assert_eq!(native.collider_shape, 2);
    }

    #[test]
    fn three_d_results_respect_the_requested_collision_capacity() {
        let hit = MotionCollision3D {
            position: Vector3::ONE,
            normal: Vector3::UP,
            collider_velocity: Vector3::ZERO,
            collider_angular_velocity: Vector3::ZERO,
            depth: 0.1,
            local_shape: 0,
            collider_id: 4,
            collider: Rid::Invalid,
            collider_shape: 3,
        };
        let test = MotionTest3D {
            travel: Vector3::ZERO,
            remainder: Vector3::ONE,
            depth: 0.1,
            safe_fraction: 0.2,
            unsafe_fraction: 0.3,
            collisions: vec![hit; 2],
        };
        assert!(valid_3d(&test, 2));
        assert!(!valid_3d(&test, 1));
        let native = native_3d(&test);
        assert_eq!(native.collision_count, 2);
        assert_eq!(native.collisions[1].collider_shape, 3);
        assert_eq!(native.collisions[2].collider_shape, 0);
    }

    #[test]
    fn contact_pairs_are_bounded_and_counted() {
        let mut slots = [Vector2::ZERO; 4];
        let mut count = -1;
        let pairs = vec![[Vector2::ONE, Vector2::UP], [Vector2::DOWN, Vector2::LEFT], [Vector2::RIGHT, Vector2::ONE]];
        // SAFETY: four Vector2 slots hold two pairs, matching maximum = 2.
        let hit = unsafe { write_pairs(slots.as_mut_ptr().cast(), 2, &mut count, pairs) };
        assert!(hit);
        assert_eq!(count, 2);
        assert_eq!(slots, [Vector2::ONE, Vector2::UP, Vector2::DOWN, Vector2::LEFT]);
    }
}
