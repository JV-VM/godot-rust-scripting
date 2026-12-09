//! Optional batched callbacks for attached Rust scripts.
//!
//! The script instances keep ownership of their compiled behavior. This module
//! only keeps weak handles, so removing a script or freeing its node cannot
//! keep either object alive.

use std::any::Any;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::rc::{Rc, Weak};
use std::sync::{
    Arc,
    atomic::{AtomicU64, Ordering},
};

use godot::classes::{
    Engine, INode, IScriptExtension, Node,
    node::{ProcessMode, ProcessThreadGroup},
};
use godot::prelude::*;

use crate::{bridge::RustNodeScript, debug, profiling, script::RustScript};

pub(crate) type Behavior = Rc<crate::dispatch_state::State>;

/// Return an extracted behavior to its script instance even if a callback panics.
pub(crate) struct BehaviorLease {
    shared: Behavior,
    value: Option<Box<dyn RustNodeScript>>,
}

impl BehaviorLease {
    pub(crate) fn take(shared: &Behavior) -> Option<Self> {
        let value = shared.borrow_mut().take()?;
        let lease = Self {
            shared: Rc::clone(shared),
            value: Some(value),
        };
        shared.capture(lease.value.as_deref().expect("occupied lease"));
        Some(lease)
    }

    pub(crate) fn get_mut(&mut self) -> &mut dyn RustNodeScript {
        self.value
            .as_deref_mut()
            .expect("behavior lease is occupied")
    }
}

impl Drop for BehaviorLease {
    fn drop(&mut self) {
        if let Some(value) = self.value.take() {
            *self.shared.borrow_mut() = Some(value);
        }
    }
}

pub(crate) fn panic_text(payload: &(dyn Any + Send)) -> &str {
    if let Some(message) = payload.downcast_ref::<String>() {
        message
    } else if let Some(message) = payload.downcast_ref::<&'static str>() {
        message
    } else {
        "non-string panic payload"
    }
}

struct Entry {
    id: InstanceId,
    owner: Gd<Node>,
    behavior: Weak<crate::dispatch_state::State>,
    script: Gd<RustScript>,
    script_revision: Arc<AtomicU64>,
    applied_revision: Weak<Cell<u64>>,
    batching: Weak<Cell<bool>>,
    revision: u64,
    path: String,
    process: bool,
    physics: bool,
    batchable: bool,
    process_line: i32,
    physics_line: i32,
    tree_order: Vec<i32>,
    process_priority: i32,
    physics_priority: i32,
}

#[derive(Default)]
struct Schedule {
    entries: Vec<Entry>,
    physics_order: Vec<usize>,
    dirty: bool,
    dispatching: bool,
    manager_id: i64,
}

thread_local! {
    static SCHEDULE: RefCell<Schedule> = RefCell::new(Schedule::default());
}

/// Batching is opt-in until it can match the per-node path's semantics and cost.
pub(crate) fn enabled() -> bool {
    if Engine::singleton().is_editor_hint() {
        return false;
    }
    let settings = godot::classes::ProjectSettings::singleton();
    let name = "rust_scripting/batch_callbacks";
    settings.has_setting(name) && settings.get_setting(name).try_to::<bool>().unwrap_or(false)
}

pub(crate) fn register(
    owner: &Gd<godot::classes::Object>,
    behavior: &Behavior,
    script: &Gd<RustScript>,
    script_revision: &Arc<AtomicU64>,
    applied_revision: &Rc<Cell<u64>>,
    batching: &Rc<Cell<bool>>,
    path: &str,
    process: bool,
    physics: bool,
    process_line: i32,
    physics_line: i32,
) -> bool {
    if !enabled() || (!process && !physics) {
        batching.set(false);
        return false;
    }
    let Ok(node) = owner.clone().try_cast::<Node>() else {
        batching.set(false);
        return false;
    };
    if !node.is_inside_tree() || !on_main_thread_group(&node) || !ensure_manager(&node) {
        batching.set(false);
        return false;
    }
    SCHEDULE.with(|slot| {
        let mut schedule = slot.borrow_mut();
        let id = node.instance_id();
        if let Some(entry) = schedule.entries.iter_mut().find(|entry| entry.id == id) {
            entry.owner = node.clone();
            entry.behavior = Rc::downgrade(behavior);
            entry.script = script.clone();
            entry.script_revision = Arc::clone(script_revision);
            entry.applied_revision = Rc::downgrade(applied_revision);
            entry.batching = Rc::downgrade(batching);
            entry.revision = applied_revision.get();
            entry.path = path.to_owned();
            entry.process = process;
            entry.physics = physics;
            entry.batchable = true;
            entry.process_line = process_line;
            entry.physics_line = physics_line;
        } else {
            schedule.entries.push(Entry {
                id,
                owner: node.clone(),
                behavior: Rc::downgrade(behavior),
                script: script.clone(),
                script_revision: Arc::clone(script_revision),
                applied_revision: Rc::downgrade(applied_revision),
                batching: Rc::downgrade(batching),
                revision: applied_revision.get(),
                path: path.to_owned(),
                process,
                physics,
                batchable: true,
                process_line,
                physics_line,
                tree_order: Vec::new(),
                process_priority: 0,
                physics_priority: 0,
            });
        }
        schedule.dirty = true;
    });
    // Godot's processing flags remain user-controlled. The ScriptInstance
    // receives a cheap no-op callback; the manager invokes the behavior.
    batching.set(true);
    true
}

pub(crate) fn update(
    owner: &Gd<godot::classes::Object>,
    process: bool,
    physics: bool,
    process_line: i32,
    physics_line: i32,
) {
    let id = owner.instance_id();
    SCHEDULE.with(|slot| {
        let mut schedule = slot.borrow_mut();
        if let Some(entry) = schedule.entries.iter_mut().find(|entry| entry.id == id) {
            entry.process = process;
            entry.physics = physics;
            entry.process_line = process_line;
            entry.physics_line = physics_line;
            schedule.dirty = true;
        }
    });
}

pub(crate) fn mark_dirty() {
    SCHEDULE.with(|slot| slot.borrow_mut().dirty = true);
}

fn ensure_manager(node: &Gd<Node>) -> bool {
    let existing = SCHEDULE.with(|slot| slot.borrow().manager_id);
    if let Some(id) = InstanceId::try_from_i64(existing) {
        if Gd::<RustBatchRuntime>::try_from_instance_id(id).is_ok() {
            return true;
        }
    }
    let tree = node.get_tree();
    let mut manager = RustBatchRuntime::new_alloc();
    manager.set_name("RustBatchRuntime");
    // Each participant's own process_mode decides whether it runs while paused.
    manager.set_process_mode(ProcessMode::ALWAYS);
    let id = manager.instance_id().to_i64();
    tree.get_root().add_child(&manager);
    SCHEDULE.with(|slot| slot.borrow_mut().manager_id = id);
    true
}

fn tree_order(node: &Gd<Node>) -> Vec<i32> {
    let mut result = Vec::new();
    let mut current = Some(node.clone());
    while let Some(item) = current {
        result.push(item.get_index());
        current = item.get_parent();
    }
    result.reverse();
    result
}

fn on_main_thread_group(node: &Gd<Node>) -> bool {
    let mut current = Some(node.clone());
    while let Some(item) = current {
        match item.get_process_thread_group() {
            ProcessThreadGroup::MAIN_THREAD => return true,
            ProcessThreadGroup::SUB_THREAD => return false,
            _ => current = item.get_parent(),
        }
    }
    true // Godot's default thread group uses the main thread.
}

fn rebuild(schedule: &mut Schedule) {
    schedule
        .entries
        .retain(|entry| entry.owner.is_instance_valid() && entry.behavior.strong_count() > 0);
    for entry in &mut schedule.entries {
        // Refresh source locations on cold scheduling changes without adding a
        // Godot API call to every batched callback or replacing its behavior.
        entry.path = entry.script.get_path().to_string();
        if entry.owner.is_inside_tree() {
            let batchable = on_main_thread_group(&entry.owner);
            entry.batchable = batchable;
            if let Some(batching) = entry.batching.upgrade() {
                batching.set(batchable);
            }
            entry.tree_order = tree_order(&entry.owner);
            entry.process_priority = entry.owner.get_process_priority();
            entry.physics_priority = entry.owner.get_physics_process_priority();
        }
    }
    schedule.entries.sort_by(|a, b| {
        (a.process_priority, &a.tree_order).cmp(&(b.process_priority, &b.tree_order))
    });
    schedule.physics_order = (0..schedule.entries.len()).collect();
    schedule.physics_order.sort_by(|&a, &b| {
        let a = &schedule.entries[a];
        let b = &schedule.entries[b];
        (a.physics_priority, &a.tree_order).cmp(&(b.physics_priority, &b.tree_order))
    });
    schedule.dirty = false;
}

struct DispatchLease {
    entries: Vec<Entry>,
    physics_order: Vec<usize>,
}

impl Drop for DispatchLease {
    fn drop(&mut self) {
        SCHEDULE.with(|slot| {
            let mut schedule = slot.borrow_mut();
            if schedule.manager_id == 0 {
                for entry in &self.entries {
                    if let Some(batching) = entry.batching.upgrade() {
                        batching.set(false);
                    }
                }
                schedule.dispatching = false;
                return;
            }
            if !schedule.entries.is_empty() {
                schedule.dirty = true;
                // While tick owns the old schedule, _ready can register an
                // existing owner again (request_ready + reparent), or attach
                // a replacement script to it. The latest registration owns
                // that ID; appending would run it twice on subsequent frames.
                let mut positions: HashMap<_, _> = self
                    .entries
                    .iter()
                    .enumerate()
                    .map(|(index, entry)| (entry.id, index))
                    .collect();
                for entry in schedule.entries.drain(..) {
                    if let Some(&index) = positions.get(&entry.id) {
                        self.entries[index] = entry;
                    } else {
                        positions.insert(entry.id, self.entries.len());
                        self.entries.push(entry);
                    }
                }
            }
            schedule.entries = std::mem::take(&mut self.entries);
            schedule.physics_order = std::mem::take(&mut self.physics_order);
            schedule.dispatching = false;
        });
    }
}

fn refresh_entry(entry: &mut Entry, shared: &Behavior) {
    let target = entry.script_revision.load(Ordering::Acquire);
    if entry.revision == target {
        return;
    }
    let Some(applied) = entry.applied_revision.upgrade() else {
        return;
    };
    let script = entry.script.bind();
    if !script.is_valid() {
        return;
    }
    if applied.get() != target {
        let Some(mut candidate) = script.compiled_behavior() else {
            return;
        };
        let snapshot = shared
            .borrow()
            .as_ref()
            .map(|old| old.save_state())
            .unwrap_or_default();
        if !candidate.restore_state(&snapshot) {
            return;
        }
        if !shared.replace(candidate, true) {
            return;
        }
        applied.set(target);
    }
    let callbacks = script.callback_methods();
    let lines = script.callback_lines();
    entry.process = callbacks.process;
    entry.physics = callbacks.physics_process;
    entry.process_line = lines.get("process").copied().unwrap_or(0);
    entry.physics_line = lines.get("physics_process").copied().unwrap_or(0);
    entry.revision = target;
}

fn tick(delta: f64, physics: bool) {
    debug::refresh_active();
    let Some(mut dispatch) = SCHEDULE.with(|slot| {
        let mut schedule = slot.borrow_mut();
        if schedule.dispatching {
            return None;
        }
        if schedule.dirty {
            rebuild(&mut schedule);
        }
        schedule.dispatching = true;
        Some(DispatchLease {
            entries: std::mem::take(&mut schedule.entries),
            physics_order: std::mem::take(&mut schedule.physics_order),
        })
    }) else {
        return;
    };
    let count = dispatch.entries.len();
    for index in 0..count {
        let entry = &mut dispatch.entries[if physics {
            dispatch.physics_order[index]
        } else {
            index
        }];
        let Some(shared) = entry.behavior.upgrade() else {
            mark_dirty();
            continue;
        };
        if !entry.owner.is_instance_valid() {
            mark_dirty();
            continue;
        }
        let method = if physics {
            "_physics_process"
        } else {
            "_process"
        };
        let result = catch_unwind(AssertUnwindSafe(|| {
            refresh_entry(entry, &shared);
            if !entry.batchable
                || !(if physics {
                    entry.physics
                } else {
                    entry.process
                })
                || !entry.owner.can_process()
                || !(if physics {
                    entry.owner.is_physics_processing()
                } else {
                    entry.owner.is_processing()
                })
            {
                return;
            }
            let Some(mut behavior) = BehaviorLease::take(&shared) else {
                return;
            };
            let _profile = profiling::Guard::new(|| format!("{}::{method}", entry.path));
            let _frame = if debug::is_active_for_frame() {
                let members = behavior
                    .get_mut()
                    .exported_properties()
                    .into_iter()
                    .map(|property| {
                        (
                            property.name.to_owned(),
                            behavior
                                .get_mut()
                                .get_property(property.name)
                                .unwrap_or(property.default),
                        )
                    })
                    .collect();
                let line = if physics {
                    entry.physics_line
                } else {
                    entry.process_line
                };
                let frame = debug::Frame {
                    path: entry.path.clone(),
                    method: method.into(),
                    line,
                    locals: vec![("delta".into(), delta.to_variant())],
                    members,
                    owner: shared.stamp(),
                };
                let guard = debug::FrameGuard::enter(frame);
                if debug::has_breakpoint(&entry.path, line) {
                    debug::break_now();
                }
                Some(guard)
            } else {
                None
            };
            let mut owner = entry.owner.clone().upcast::<godot::classes::Object>();
            if physics {
                behavior.get_mut().physics_process(&mut owner, delta);
            } else {
                behavior.get_mut().process(&mut owner, delta);
            }
            if shared.has_events() {
                shared.drain(behavior.get_mut(), &mut owner);
            }
            drop(behavior);
            if shared.metadata_dirty() {
                let _ = owner.try_call(crate::script::REFRESH_PROPERTIES, &[]);
            }
        }));
        if let Err(payload) = result {
            shared.clear_events();
            entry.process = false;
            entry.physics = false;
            godot_error!(
                "Rust batch callback {} in {} panicked: {}",
                method,
                entry.path,
                debug::panic_text(payload.as_ref())
            );
        }
    }
}

#[derive(GodotClass)]
#[class(base = Node, init)]
pub(crate) struct RustBatchRuntime {
    process_ticks: u64,
    physics_ticks: u64,
    schedule_listener: Option<Callable>,
    base: Base<Node>,
}

#[godot_api]
impl RustBatchRuntime {
    #[func(gd_self)]
    fn schedule_changed(_manager: Gd<Self>) {
        mark_dirty();
    }

    /// Call after changing a participant's process priority at runtime.
    #[func(gd_self)]
    fn refresh_schedule(_manager: Gd<Self>) {
        mark_dirty();
    }

    #[func]
    fn callback_counts(&self) -> VarDictionary {
        let mut result = VarDictionary::new();
        result.set("process", self.process_ticks as i64);
        result.set("physics_process", self.physics_ticks as i64);
        result
    }

    #[func]
    fn benchmark_ping(&self) {}
}

#[godot_api]
impl INode for RustBatchRuntime {
    fn ready(&mut self) {
        let mut tree = self.base().get_tree();
        // A participant can mutate the tree while process() holds &mut self.
        // The listener touches only the separate schedule, never binds this
        // manager recursively through an ordinary instance method.
        let callable = Callable::from_fn("RustBatchScheduleChanged", |_| {
            mark_dirty();
            Variant::nil()
        });
        tree.connect("tree_changed", &callable);
        self.schedule_listener = Some(callable);
    }

    fn process(&mut self, delta: f64) {
        self.process_ticks += 1;
        tick(delta, false);
    }
    fn physics_process(&mut self, delta: f64) {
        self.physics_ticks += 1;
        tick(delta, true);
    }

    fn exit_tree(&mut self) {
        if let Some(callable) = self.schedule_listener.take() {
            self.base().get_tree().disconnect("tree_changed", &callable);
        }
        SCHEDULE.with(|slot| {
            let mut schedule = slot.borrow_mut();
            schedule.manager_id = 0;
            for entry in &schedule.entries {
                if let Some(batching) = entry.batching.upgrade() {
                    batching.set(false);
                }
            }
            schedule.entries.clear();
            schedule.physics_order.clear();
            schedule.dispatching = false;
        });
    }
}
