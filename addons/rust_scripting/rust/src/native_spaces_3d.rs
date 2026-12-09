//! Native physics query endpoints. Only the engine's typed virtual trampolines
//! construct output pointers; script methods never turn integer Variants into
//! references. Author implementations exchange owned values and bounded results.
use crate::native_spaces::{MotionFractions, QueryFilter, filter, guarded};
use godot::builtin::real;
use godot::classes::{
    CollisionObject3D, IPhysicsDirectSpaceState3DExtension, PhysicsDirectSpaceState3DExtension,
    native::{
        ObjectId, PhysicsServer3DExtensionRayResult, PhysicsServer3DExtensionShapeRestInfo,
        PhysicsServer3DExtensionShapeResult,
    },
};
use godot::meta::conv::RawPtr;
use godot::prelude::*;
use std::ffi::c_void;
use std::sync::Arc;

/// Borrowed query authority; construction is private to the native callback.
/// It cannot be sent to another thread or retained beyond that invocation.
#[derive(Debug)]
pub struct QueryContext3D<'a> {
    base: Gd<PhysicsDirectSpaceState3DExtension>,
    lifetime: std::marker::PhantomData<&'a ()>,
    local: std::marker::PhantomData<std::rc::Rc<()>>,
}
impl QueryContext3D<'_> {
    pub fn is_body_excluded(&self, body: Rid) -> bool {
        self.base.is_body_excluded_from_query(body)
    }
}

#[derive(Debug)]
pub struct RayQuery3D<'a> {
    pub context: QueryContext3D<'a>,
    pub from: Vector3,
    pub to: Vector3,
    pub filter: QueryFilter,
    pub hit_from_inside: bool,
    pub hit_back_faces: bool,
    pub pick_ray: bool,
}

#[derive(Debug)]
pub struct PointQuery3D<'a> {
    pub context: QueryContext3D<'a>,
    pub position: Vector3,
    pub filter: QueryFilter,
}

#[derive(Debug)]
pub struct ShapeQuery3D<'a> {
    pub context: QueryContext3D<'a>,
    pub shape: Rid,
    pub transform: Transform3D,
    pub motion: Vector3,
    pub margin: real,
    pub filter: QueryFilter,
}

/// Collider handles are transient callback results, never part of Send state.
/// Non-null colliders are accepted only on the main thread, where no engine
/// operation/event is run between validating the Node and returning its result.
pub struct ShapeHit3D {
    pub rid: Rid,
    pub collider: Option<Gd<CollisionObject3D>>,
    pub shape: i32,
}

pub struct RayHit3D {
    pub position: Vector3,
    pub normal: Vector3,
    pub hit: ShapeHit3D,
    pub face_index: i32,
}

pub struct RestHit3D {
    pub point: Vector3,
    pub normal: Vector3,
    pub rid: Rid,
    pub collider_id: u64,
    pub shape: i32,
    pub linear_velocity: Vector3,
}

/// Independent, thread-compatible query state. Use Arc/Mutex/atomics for shared
/// author data. No attached Rust behavior, editor object or Rc is moved here.
/// Engine API restrictions still apply on the invoking thread. Calls on one
/// proxy are serialized by the pinned binding's instance storage.
pub trait Space3D: Send + Sync + 'static {
    fn intersect_ray(&self, query: RayQuery3D) -> Option<RayHit3D>;
    fn intersect_point(&self, query: PointQuery3D, capacity: usize) -> Vec<ShapeHit3D>;
    fn intersect_shape(&self, query: ShapeQuery3D, capacity: usize) -> Vec<ShapeHit3D>;
    fn cast_motion(&self, query: ShapeQuery3D) -> Option<(MotionFractions, Option<RestHit3D>)>;
    fn collide_shape(&self, query: ShapeQuery3D, capacity: usize) -> Vec<[Vector3; 2]>;
    fn rest_info(&self, query: ShapeQuery3D) -> Option<RestHit3D>;
    fn closest_point_to_object_volume(&self, object: Rid, point: Vector3) -> Vector3;
}

fn native_hit(hit: ShapeHit3D) -> Option<PhysicsServer3DExtensionShapeResult> {
    let mut result = PhysicsServer3DExtensionShapeResult {
        rid: hit.rid,
        collider_id: ObjectId { id: 0 },
        // Null is the native representation for a hit without an object.
        raw_collider_ptr: unsafe { RawPtr::new(std::ptr::null_mut::<c_void>()) },
        shape: hit.shape,
    };
    if let Some(collider) = hit.collider {
        if !godot::init::is_main_thread() || !collider.is_instance_valid() {
            return None;
        }
        // SAFETY: a main-thread Node cannot disappear between this conversion
        // and the engine consuming the output: there are no engine calls,
        // callbacks or yields in that interval. Gd<Node> dropping does not free it.
        unsafe { result.set_collider(collider) };
    }
    Some(result)
}

/// Public native base for scripts implementing RustObjectScript::native_space_3d.
#[derive(GodotClass)]
#[class(base = PhysicsDirectSpaceState3DExtension, tool, init)]
pub struct RustPhysicsSpace3D {
    pub(crate) endpoint: Arc<std::sync::Mutex<Option<Arc<dyn Space3D>>>>,
    base: Base<PhysicsDirectSpaceState3DExtension>,
}

impl RustPhysicsSpace3D {
    fn context(&self) -> QueryContext3D<'_> {
        QueryContext3D {
            base: self.base().clone(),
            lifetime: std::marker::PhantomData,
            local: std::marker::PhantomData,
        }
    }

    fn shape_query(
        &self,
        shape: Rid,
        transform: Transform3D,
        motion: Vector3,
        margin: real,
        collision_mask: u32,
        bodies: bool,
        areas: bool,
    ) -> ShapeQuery3D<'_> {
        ShapeQuery3D {
            context: self.context(),
            shape,
            transform,
            motion,
            margin,
            filter: filter(collision_mask, bodies, areas),
        }
    }
}

#[godot_api]
impl IPhysicsDirectSpaceState3DExtension for RustPhysicsSpace3D {
    unsafe fn intersect_ray_rawptr(
        &mut self,
        from: Vector3,
        to: Vector3,
        collision_mask: u32,
        bodies: bool,
        areas: bool,
        hit_from_inside: bool,
        hit_back_faces: bool,
        pick_ray: bool,
        output: RawPtr<*mut PhysicsServer3DExtensionRayResult>,
    ) -> bool {
        if output.ptr().is_null() {
            return false;
        }
        guarded("3d.intersect_ray", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let Some(hit) = endpoint.intersect_ray(RayQuery3D {
                context: self.context(),
                from,
                to,
                filter: filter(collision_mask, bodies, areas),
                hit_from_inside,
                hit_back_faces,
                pick_ray,
            }) else {
                return false;
            };
            // Release author state before validating any raw collider output.
            // A detach during the callback may make this its final Arc, and
            // author Drop code may free colliders. No author destructor runs
            // after the last validity check.
            drop(endpoint);
            let Some(identity) = native_hit(hit.hit) else {
                return false;
            };
            let result = PhysicsServer3DExtensionRayResult {
                position: hit.position,
                normal: hit.normal,
                rid: identity.rid,
                collider_id: identity.collider_id,
                raw_collider_ptr: identity.raw_collider_ptr,
                shape: identity.shape,
                face_index: hit.face_index,
            };
            // SAFETY: typed native virtual supplies one exclusively writable
            // RayResult for this invocation. Nothing borrowed escapes it.
            unsafe { output.ptr().write(result) };
            true
        })
    }

    unsafe fn intersect_point_rawptr(
        &mut self,
        position: Vector3,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer3DExtensionShapeResult>,
        maximum: i32,
    ) -> i32 {
        if maximum <= 0 || output.ptr().is_null() {
            return 0;
        }
        guarded("3d.intersect_point", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return 0;
            };
            let results = endpoint.intersect_point(
                PointQuery3D {
                    context: self.context(),
                    position,
                    filter: filter(mask, bodies, areas),
                },
                maximum as usize,
            );
            drop(endpoint);
            // SAFETY: engine owns exactly maximum writable native result slots.
            unsafe { write_shapes(output.ptr(), maximum as usize, results) }
        })
    }

    unsafe fn intersect_shape_rawptr(
        &mut self,
        shape: Rid,
        transform: Transform3D,
        motion: Vector3,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer3DExtensionShapeResult>,
        maximum: i32,
    ) -> i32 {
        if maximum <= 0 || output.ptr().is_null() {
            return 0;
        }
        guarded("3d.intersect_shape", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return 0;
            };
            let results = endpoint.intersect_shape(
                self.shape_query(
                    shape,
                    transform,
                    motion,
                    margin as real,
                    mask,
                    bodies,
                    areas,
                ),
                maximum as usize,
            );
            drop(endpoint);
            // SAFETY: authenticated native callback supplies maximum slots.
            unsafe { write_shapes(output.ptr(), maximum as usize, results) }
        })
    }

    unsafe fn cast_motion_rawptr(
        &mut self,
        shape: Rid,
        transform: Transform3D,
        motion: Vector3,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        safe: RawPtr<*mut f64>,
        unsafe_fraction: RawPtr<*mut f64>,
        info: RawPtr<*mut PhysicsServer3DExtensionShapeRestInfo>,
    ) -> bool {
        // The pinned API erases real_t* to float*, which the SDK maps to f64*.
        // No f64 reference/dereference is made. Engine/native ABI uses real_t.
        let safe = safe.ptr().cast::<real>();
        let unsafe_fraction = unsafe_fraction.ptr().cast::<real>();
        if safe.is_null() || unsafe_fraction.is_null() {
            return false;
        }
        // SAFETY: these are separate engine real_t output slots, not Variant
        // integers. The extension's compiled precision matches the engine ABI.
        unsafe {
            safe.write(1.0);
            unsafe_fraction.write(1.0);
        }
        guarded("3d.cast_motion", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let Some((fractions, rest)) = endpoint
                .cast_motion(self.shape_query(
                    shape,
                    transform,
                    motion,
                    margin as real,
                    mask,
                    bodies,
                    areas,
                ))
                .filter(|(value, _)| value.valid())
            else {
                return false;
            };
            if !info.ptr().is_null() {
                let rest = rest.unwrap_or(RestHit3D {
                    point: Vector3::ZERO,
                    normal: Vector3::ZERO,
                    rid: Rid::Invalid,
                    collider_id: 0,
                    shape: 0,
                    linear_velocity: Vector3::ZERO,
                });
                unsafe {
                    info.ptr().write(PhysicsServer3DExtensionShapeRestInfo {
                        point: rest.point,
                        normal: rest.normal,
                        rid: rest.rid,
                        collider_id: ObjectId {
                            id: rest.collider_id,
                        },
                        shape: rest.shape,
                        linear_velocity: rest.linear_velocity,
                    })
                };
            }
            unsafe {
                safe.write(fractions.safe);
                unsafe_fraction.write(fractions.unsafe_fraction);
            }
            true
        })
    }

    unsafe fn collide_shape_rawptr(
        &mut self,
        shape: Rid,
        transform: Transform3D,
        motion: Vector3,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut c_void>,
        maximum: i32,
        count: RawPtr<*mut i32>,
    ) -> bool {
        if count.ptr().is_null() {
            return false;
        }
        unsafe { count.ptr().write(0) };
        if maximum <= 0 || output.ptr().is_null() {
            return false;
        }
        guarded("3d.collide_shape", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let results = endpoint.collide_shape(
                self.shape_query(
                    shape,
                    transform,
                    motion,
                    margin as real,
                    mask,
                    bodies,
                    areas,
                ),
                maximum as usize,
            );
            let length = results.len().min(maximum as usize);
            // Native collide_shape owns 2 * maximum Vector3 slots, one pair
            // per reported contact. Write initialized values, never references
            // to uninitialized output storage.
            let output = output.ptr().cast::<Vector3>();
            for (index, pair) in results.into_iter().take(length).enumerate() {
                unsafe {
                    output.add(index * 2).write(pair[0]);
                    output.add(index * 2 + 1).write(pair[1]);
                }
            }
            unsafe { count.ptr().write(length as i32) };
            length > 0
        })
    }

    fn get_closest_point_to_object_volume(&self, object: Rid, point: Vector3) -> Vector3 {
        guarded("3d.closest_point", || {
            self.endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone()
                .as_ref()
                .map_or(point, |endpoint| {
                    endpoint.closest_point_to_object_volume(object, point)
                })
        })
    }

    unsafe fn rest_info_rawptr(
        &mut self,
        shape: Rid,
        transform: Transform3D,
        motion: Vector3,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer3DExtensionShapeRestInfo>,
    ) -> bool {
        if output.ptr().is_null() {
            return false;
        }
        guarded("3d.rest_info", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let Some(hit) = endpoint.rest_info(self.shape_query(
                shape,
                transform,
                motion,
                margin as real,
                mask,
                bodies,
                areas,
            )) else {
                return false;
            };
            let result = PhysicsServer3DExtensionShapeRestInfo {
                point: hit.point,
                normal: hit.normal,
                rid: hit.rid,
                collider_id: ObjectId {
                    id: hit.collider_id,
                },
                shape: hit.shape,
                linear_velocity: hit.linear_velocity,
            };
            unsafe { output.ptr().write(result) };
            true
        })
    }
}

/// Caller authenticates an engine-owned, exclusive output allocation.
unsafe fn write_shapes(
    output: *mut PhysicsServer3DExtensionShapeResult,
    maximum: usize,
    hits: Vec<ShapeHit3D>,
) -> i32 {
    let mut length = 0;
    for hit in hits.into_iter().take(maximum) {
        let Some(result) = native_hit(hit) else { break };
        unsafe { output.add(length).write(result) };
        length += 1;
    }
    length as i32
}
