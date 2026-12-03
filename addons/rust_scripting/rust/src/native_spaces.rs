//! Native physics query endpoints. Only the engine's typed virtual trampolines
//! construct output pointers; script methods never turn integer Variants into
//! references. Author implementations exchange owned values and bounded results.
use godot::builtin::real;
use godot::classes::{
    CollisionObject2D, IPhysicsDirectSpaceState2DExtension, Object,
    PhysicsDirectSpaceState2DExtension,
    native::{
        ObjectId, PhysicsServer2DExtensionRayResult, PhysicsServer2DExtensionShapeRestInfo,
        PhysicsServer2DExtensionShapeResult,
    },
};
use godot::meta::conv::RawPtr;
use godot::prelude::*;
use std::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Arc;

#[derive(Clone, Copy, Debug)]
pub struct QueryFilter {
    pub collision_mask: u32,
    pub collide_with_bodies: bool,
    pub collide_with_areas: bool,
}

/// Borrowed query authority; construction is private to the native callback.
/// It cannot be sent to another thread or retained beyond that invocation.
#[derive(Debug)]
pub struct QueryContext2D<'a> {
    base: Gd<PhysicsDirectSpaceState2DExtension>,
    lifetime: std::marker::PhantomData<&'a ()>,
    local: std::marker::PhantomData<std::rc::Rc<()>>,
}
impl QueryContext2D<'_> {
    pub fn is_body_excluded(&self, body: Rid) -> bool {
        self.base.is_body_excluded_from_query(body)
    }
}

#[derive(Debug)]
pub struct RayQuery2D<'a> {
    pub context: QueryContext2D<'a>,
    pub from: Vector2,
    pub to: Vector2,
    pub filter: QueryFilter,
    pub hit_from_inside: bool,
}

#[derive(Debug)]
pub struct PointQuery2D<'a> {
    pub context: QueryContext2D<'a>,
    pub position: Vector2,
    pub canvas_instance_id: u64,
    pub filter: QueryFilter,
}

#[derive(Debug)]
pub struct ShapeQuery2D<'a> {
    pub context: QueryContext2D<'a>,
    pub shape: Rid,
    pub transform: Transform2D,
    pub motion: Vector2,
    pub margin: real,
    pub filter: QueryFilter,
}

/// Collider handles are transient callback results, never part of Send state.
/// Non-null colliders are accepted only on the main thread, where no engine
/// operation/event is run between validating the Node and returning its result.
pub struct ShapeHit2D {
    pub rid: Rid,
    pub collider: Option<Gd<CollisionObject2D>>,
    pub shape: i32,
}

pub struct RayHit2D {
    pub position: Vector2,
    pub normal: Vector2,
    pub hit: ShapeHit2D,
}

pub struct RestHit2D {
    pub point: Vector2,
    pub normal: Vector2,
    pub rid: Rid,
    pub collider_id: u64,
    pub shape: i32,
    pub linear_velocity: Vector2,
}

#[derive(Clone, Copy, Debug)]
pub struct MotionFractions {
    pub safe: real,
    pub unsafe_fraction: real,
}

impl MotionFractions {
    pub(crate) fn valid(self) -> bool {
        self.safe.is_finite()
            && self.unsafe_fraction.is_finite()
            && 0.0 <= self.safe
            && self.safe <= self.unsafe_fraction
            && self.unsafe_fraction <= 1.0
    }
}

/// Independent, thread-compatible query state. Use Arc/Mutex/atomics for shared
/// author data. No attached Rust behavior, editor object or Rc is moved here.
/// Engine API restrictions still apply on the invoking thread. Calls on one
/// proxy are serialized by the pinned binding's instance storage.
pub trait Space2D: Send + Sync + 'static {
    fn intersect_ray(&self, query: RayQuery2D) -> Option<RayHit2D>;
    fn intersect_point(&self, query: PointQuery2D, capacity: usize) -> Vec<ShapeHit2D>;
    fn intersect_shape(&self, query: ShapeQuery2D, capacity: usize) -> Vec<ShapeHit2D>;
    fn cast_motion(&self, query: ShapeQuery2D) -> Option<MotionFractions>;
    fn collide_shape(&self, query: ShapeQuery2D, capacity: usize) -> Vec<[Vector2; 2]>;
    fn rest_info(&self, query: ShapeQuery2D) -> Option<RestHit2D>;
}

pub(crate) fn guarded<T: Default>(name: &str, call: impl FnOnce() -> T) -> T {
    catch_unwind(AssertUnwindSafe(call)).unwrap_or_else(|payload| {
        godot_error!(
            "Rust native query {} panicked: {}",
            name,
            crate::runtime::panic_text(payload.as_ref())
        );
        T::default()
    })
}

pub(crate) fn filter(mask: u32, bodies: bool, areas: bool) -> QueryFilter {
    QueryFilter {
        collision_mask: mask,
        collide_with_bodies: bodies,
        collide_with_areas: areas,
    }
}

fn native_hit(hit: ShapeHit2D) -> Option<PhysicsServer2DExtensionShapeResult> {
    let mut result = PhysicsServer2DExtensionShapeResult {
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

/// Public native base for scripts implementing RustObjectScript::native_space_2d.
#[derive(GodotClass)]
#[class(base = PhysicsDirectSpaceState2DExtension, tool, init)]
pub struct RustPhysicsSpace2D {
    endpoint: Arc<std::sync::Mutex<Option<Arc<dyn Space2D>>>>,
    base: Base<PhysicsDirectSpaceState2DExtension>,
}

impl RustPhysicsSpace2D {
    fn context(&self) -> QueryContext2D<'_> {
        QueryContext2D {
            base: self.base().clone(),
            lifetime: std::marker::PhantomData,
            local: std::marker::PhantomData,
        }
    }

    fn shape_query(
        &self,
        shape: Rid,
        transform: Transform2D,
        motion: Vector2,
        margin: real,
        collision_mask: u32,
        bodies: bool,
        areas: bool,
    ) -> ShapeQuery2D<'_> {
        ShapeQuery2D {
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
impl IPhysicsDirectSpaceState2DExtension for RustPhysicsSpace2D {
    unsafe fn intersect_ray_rawptr(
        &mut self,
        from: Vector2,
        to: Vector2,
        collision_mask: u32,
        bodies: bool,
        areas: bool,
        hit_from_inside: bool,
        output: RawPtr<*mut PhysicsServer2DExtensionRayResult>,
    ) -> bool {
        if output.ptr().is_null() {
            return false;
        }
        guarded("2d.intersect_ray", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let Some(hit) = endpoint.intersect_ray(RayQuery2D {
                context: self.context(),
                from,
                to,
                filter: filter(collision_mask, bodies, areas),
                hit_from_inside,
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
            let result = PhysicsServer2DExtensionRayResult {
                position: hit.position,
                normal: hit.normal,
                rid: identity.rid,
                collider_id: identity.collider_id,
                raw_collider_ptr: identity.raw_collider_ptr,
                shape: identity.shape,
            };
            // SAFETY: typed native virtual supplies one exclusively writable
            // RayResult for this invocation. Nothing borrowed escapes it.
            unsafe { output.ptr().write(result) };
            true
        })
    }

    unsafe fn intersect_point_rawptr(
        &mut self,
        position: Vector2,
        canvas_instance_id: u64,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer2DExtensionShapeResult>,
        maximum: i32,
    ) -> i32 {
        if maximum <= 0 || output.ptr().is_null() {
            return 0;
        }
        guarded("2d.intersect_point", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return 0;
            };
            let results = endpoint.intersect_point(
                PointQuery2D {
                    context: self.context(),
                    position,
                    canvas_instance_id,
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
        transform: Transform2D,
        motion: Vector2,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer2DExtensionShapeResult>,
        maximum: i32,
    ) -> i32 {
        if maximum <= 0 || output.ptr().is_null() {
            return 0;
        }
        guarded("2d.intersect_shape", || {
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
        transform: Transform2D,
        motion: Vector2,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        safe: RawPtr<*mut f64>,
        unsafe_fraction: RawPtr<*mut f64>,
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
        guarded("2d.cast_motion", || {
            let endpoint = self
                .endpoint
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .clone();
            let Some(endpoint) = endpoint else {
                return false;
            };
            let Some(fractions) = endpoint
                .cast_motion(self.shape_query(
                    shape,
                    transform,
                    motion,
                    margin as real,
                    mask,
                    bodies,
                    areas,
                ))
                .filter(|value| value.valid())
            else {
                return false;
            };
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
        transform: Transform2D,
        motion: Vector2,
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
        guarded("2d.collide_shape", || {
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
            // Native collide_shape owns 2 * maximum Vector2 slots, one pair
            // per reported contact. Write initialized values, never references
            // to uninitialized output storage.
            let output = output.ptr().cast::<Vector2>();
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

    unsafe fn rest_info_rawptr(
        &mut self,
        shape: Rid,
        transform: Transform2D,
        motion: Vector2,
        margin: f32,
        mask: u32,
        bodies: bool,
        areas: bool,
        output: RawPtr<*mut PhysicsServer2DExtensionShapeRestInfo>,
    ) -> bool {
        if output.ptr().is_null() {
            return false;
        }
        guarded("2d.rest_info", || {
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
            let result = PhysicsServer2DExtensionShapeRestInfo {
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
    output: *mut PhysicsServer2DExtensionShapeResult,
    maximum: usize,
    hits: Vec<ShapeHit2D>,
) -> i32 {
    let mut length = 0;
    for hit in hits.into_iter().take(maximum) {
        let Some(result) = native_hit(hit) else { break };
        unsafe { output.add(length).write(result) };
        length += 1;
    }
    length as i32
}

fn set_endpoint<T: ?Sized>(slot: &std::sync::Mutex<Option<Arc<T>>>, endpoint: Option<Arc<T>>) {
    let previous = {
        let mut current = slot.lock().unwrap_or_else(|e| e.into_inner());
        std::mem::replace(&mut *current, endpoint)
    };
    drop(previous); // Author destructors never run while the slot lock is held.
}

type Server2DSlot = std::sync::Mutex<Option<Arc<dyn crate::native_physics_server::ServerQueries2D>>>;
type Server3DSlot = std::sync::Mutex<Option<Arc<dyn crate::native_physics_server::ServerQueries3D>>>;
enum AttachmentSlot {
    Space2D(std::sync::Weak<std::sync::Mutex<Option<Arc<dyn Space2D>>>>),
    Space3D(std::sync::Weak<std::sync::Mutex<Option<Arc<dyn crate::native_spaces_3d::Space3D>>>>),
    Server2D(std::sync::Weak<Server2DSlot>),
    Server3D(std::sync::Weak<Server3DSlot>),
}

/// Native endpoints a behavior offers; exactly the one matching its proxy base may be set.
struct Offered {
    space_2d: Option<Arc<dyn Space2D>>,
    space_3d: Option<Arc<dyn crate::native_spaces_3d::Space3D>>,
    server_2d: Option<Arc<dyn crate::native_physics_server::ServerQueries2D>>,
    server_3d: Option<Arc<dyn crate::native_physics_server::ServerQueries3D>>,
}

impl Offered {
    fn of(behavior: &dyn crate::bridge::RustObjectScript, active: bool) -> Self {
        if !active {
            return Self { space_2d: None, space_3d: None, server_2d: None, server_3d: None };
        }
        Self {
            space_2d: behavior.native_space_2d(),
            space_3d: behavior.native_space_3d(),
            server_2d: behavior.native_physics_server_2d(),
            server_3d: behavior.native_physics_server_3d(),
        }
    }
    fn count(&self) -> usize {
        [self.space_2d.is_some(), self.space_3d.is_some(), self.server_2d.is_some(), self.server_3d.is_some()]
            .into_iter()
            .filter(|offered| *offered)
            .count()
    }
}
pub(crate) struct Attachment {
    slot: AttachmentSlot,
    armed: std::cell::Cell<bool>,
}
impl Drop for Attachment {
    fn drop(&mut self) {
        self.clear();
    }
}
impl Attachment {
    pub(crate) fn replace(
        &self,
        behavior: &dyn crate::bridge::RustObjectScript,
        active: bool,
    ) -> bool {
        self.armed.set(true);
        let offered = Offered::of(behavior, active);
        let others = offered.count();
        let matched = match &self.slot {
            AttachmentSlot::Space2D(slot) if others == usize::from(offered.space_2d.is_some()) => {
                slot.upgrade().map(|slot| set_endpoint(&slot, offered.space_2d));
                true
            }
            AttachmentSlot::Space3D(slot) if others == usize::from(offered.space_3d.is_some()) => {
                slot.upgrade().map(|slot| set_endpoint(&slot, offered.space_3d));
                true
            }
            AttachmentSlot::Server2D(slot) if others == usize::from(offered.server_2d.is_some()) => {
                slot.upgrade().map(|slot| set_endpoint(&slot, offered.server_2d));
                true
            }
            AttachmentSlot::Server3D(slot) if others == usize::from(offered.server_3d.is_some()) => {
                slot.upgrade().map(|slot| set_endpoint(&slot, offered.server_3d));
                true
            }
            _ => false,
        };
        if !matched {
            godot_error!("Native endpoint does not match its proxy base");
        }
        matched
    }
    pub(crate) fn clear(&self) {
        if !self.armed.replace(false) {
            return;
        }
        match &self.slot {
            AttachmentSlot::Space2D(slot) => {
                if let Some(slot) = slot.upgrade() {
                    set_endpoint(&slot, None);
                }
            }
            AttachmentSlot::Space3D(slot) => {
                if let Some(slot) = slot.upgrade() {
                    set_endpoint(&slot, None);
                }
            }
            AttachmentSlot::Server2D(slot) => {
                if let Some(slot) = slot.upgrade() {
                    set_endpoint(&slot, None);
                }
            }
            AttachmentSlot::Server3D(slot) => {
                if let Some(slot) = slot.upgrade() {
                    set_endpoint(&slot, None);
                }
            }
        }
    }
}

pub(crate) fn install(
    owner: &Gd<Object>,
    behavior: &dyn crate::bridge::RustObjectScript,
    active: bool,
) -> Result<Option<Attachment>, ()> {
    // Resolving the owner is legal here, while the constructor caller owns it.
    // Later refresh/drop uses only weak endpoint slots, never resurrecting a
    // RefCounted object whose refcount has already reached zero.
    let attachment = if let Ok(proxy) = owner.clone().try_cast::<RustPhysicsSpace2D>() {
        Some(Attachment {
            slot: AttachmentSlot::Space2D(Arc::downgrade(&proxy.bind().endpoint)),
            armed: std::cell::Cell::new(false),
        })
    } else if let Ok(proxy) = owner
        .clone()
        .try_cast::<crate::native_spaces_3d::RustPhysicsSpace3D>()
    {
        Some(Attachment {
            slot: AttachmentSlot::Space3D(Arc::downgrade(&proxy.bind().endpoint)),
            armed: std::cell::Cell::new(false),
        })
    } else if let Ok(proxy) = owner
        .clone()
        .try_cast::<crate::native_physics_server::RustPhysicsServer2D>()
    {
        Some(Attachment {
            slot: AttachmentSlot::Server2D(Arc::downgrade(&proxy.bind().endpoint)),
            armed: std::cell::Cell::new(false),
        })
    } else if let Ok(proxy) = owner
        .clone()
        .try_cast::<crate::native_physics_server::RustPhysicsServer3D>()
    {
        Some(Attachment {
            slot: AttachmentSlot::Server3D(Arc::downgrade(&proxy.bind().endpoint)),
            armed: std::cell::Cell::new(false),
        })
    } else {
        None
    };
    if let Some(slot) = &attachment {
        if !slot.replace(behavior, active) {
            return Err(());
        }
    } else if Offered::of(behavior, active).count() > 0 {
        godot_error!(
            "Native endpoints require RustPhysicsSpace2D/3D or RustPhysicsServer2D/3D as their base"
        );
        return Err(());
    }
    Ok(attachment)
}
