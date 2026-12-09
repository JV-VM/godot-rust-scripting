//! Main-thread lifetime tokens. They never keep an engine object or script alive.
use crate::dispatch_state::{OwnerStamp, State};
use godot::{
    classes::{Node, Object},
    prelude::*,
};
use std::{
    cell::RefCell,
    collections::HashMap,
    rc::{Rc, Weak},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
};
thread_local! { static OWNERS: RefCell<HashMap<InstanceId,Weak<State>>> = RefCell::new(HashMap::new()); }

pub(crate) fn bind(id: InstanceId, state: &Rc<State>) {
    OWNERS.with(|owners| owners.borrow_mut().insert(id, Rc::downgrade(state)));
}
pub(crate) fn unbind(id: InstanceId, state: &State) {
    OWNERS.with(|owners| {
        let mut owners = owners.borrow_mut();
        if owners
            .get(&id)
            .is_some_and(|old| std::ptr::eq(old.as_ptr(), state))
        {
            owners.remove(&id);
        }
    });
}

/// Identifies one particular attached Rust behavior generation, not just a Node ID.
#[derive(Clone)]
pub struct OwnerToken {
    owner: InstanceId,
    state: Weak<State>,
    generation: u64,
}
impl OwnerToken {
    pub fn resolve(&self) -> Option<Gd<Object>> {
        if !godot::init::is_main_thread() {
            return None;
        }
        let state = self.state.upgrade()?;
        if !state.alive(self.generation) {
            return None;
        }
        let owner = Gd::<Object>::try_from_instance_id(self.owner).ok()?;
        if owner
            .clone()
            .try_cast::<Node>()
            .is_ok_and(|node| node.is_queued_for_deletion())
        {
            return None;
        }
        Some(owner)
    }
    pub(crate) fn watch(&self, cancelled: &Arc<AtomicBool>) {
        if let Some(state) = self
            .state
            .upgrade()
            .filter(|state| state.alive(self.generation))
        {
            state.watch(cancelled);
        } else {
            cancelled.store(true, Ordering::Release);
        }
    }
}
/// Capture on the main thread, while the object has an attached Rust script.
pub fn token(owner: &Gd<Object>) -> Option<OwnerToken> {
    if !godot::init::is_main_thread() || !owner.is_instance_valid() {
        return None;
    }
    let id = owner.instance_id();
    OWNERS.with(|owners| {
        let state = owners.borrow().get(&id)?.upgrade()?;
        Some(OwnerToken {
            owner: id,
            generation: state.generation(),
            state: Rc::downgrade(&state),
        })
    })
}

pub(crate) fn notify_properties_changed(owner: &mut Gd<Object>) -> bool {
    if !godot::init::is_main_thread() || !owner.is_instance_valid() {
        return false;
    }
    let state = OWNERS.with(|owners| {
        owners
            .borrow()
            .get(&owner.instance_id())
            .and_then(Weak::upgrade)
    });
    let Some(state) = state else { return false };
    state.mark_metadata();
    if state.borrow().is_some() {
        owner.notify_property_list_changed();
    }
    true
}
pub(crate) fn defer_metadata(owner: &Gd<Object>, state: &State) {
    if !state.schedule_metadata() {
        return;
    }
    let Some(token) = token(owner) else {
        return;
    };
    godot::builtin::Callable::from_fn("RustPropertyRefresh", move |_| {
        if let Some(mut owner) = token.resolve() {
            let _ = owner.try_call(crate::script::REFRESH_PROPERTIES, &[]);
        }
        Variant::nil()
    })
    .call_deferred(&[]);
}

/// Resolve only during a main-thread debugger query. The stamp rejects replaced,
/// detached and refreshed behaviors, including a new script on the same object.
pub(crate) fn instance_for_stamp(
    stamp: OwnerStamp,
) -> Option<godot::meta::conv::RawPtr<*mut std::ffi::c_void>> {
    if !godot::init::is_main_thread() {
        return None;
    }
    let state = OWNERS.with(|owners| owners.borrow().get(&stamp.owner).and_then(Weak::upgrade))?;
    let instance = state.instance_for_stamp(stamp)?;
    let owner = Gd::<Object>::try_from_instance_id(stamp.owner).ok()?;
    if owner
        .try_cast::<Node>()
        .is_ok_and(|node| node.is_queued_for_deletion())
    {
        return None;
    }
    Some(instance)
}

/// Main-thread application of value-only commands from a parallel callback.
pub(crate) enum OwnerResolution {
    Stale,
    Busy,
    Ready(Gd<Object>),
}
pub(crate) fn owner_for_stamp(stamp: OwnerStamp) -> OwnerResolution {
    if !godot::init::is_main_thread() {
        return OwnerResolution::Stale;
    }
    let Some(state) =
        OWNERS.with(|owners| owners.borrow().get(&stamp.owner).and_then(Weak::upgrade))
    else {
        return OwnerResolution::Stale;
    };
    if state.stamp() != Some(stamp) {
        return OwnerResolution::Stale;
    }
    let Ok(owner) = Gd::<Object>::try_from_instance_id(stamp.owner) else {
        return OwnerResolution::Stale;
    };
    if owner
        .clone()
        .try_cast::<Node>()
        .is_ok_and(|node| node.is_queued_for_deletion())
    {
        return OwnerResolution::Stale;
    }
    if state.borrow().is_none() {
        return OwnerResolution::Busy;
    }
    OwnerResolution::Ready(owner)
}

/// Cold editor deletion guard; no counters or path polling on runtime callbacks.
pub(crate) fn has_script_instances(script_id: InstanceId) -> bool {
    if !godot::init::is_main_thread() {
        return true;
    }
    let ids = OWNERS.with(|owners| {
        owners
            .borrow()
            .iter()
            .filter(|(_, state)| state.strong_count() > 0)
            .map(|(id, _)| *id)
            .collect::<Vec<_>>()
    });
    ids.into_iter().any(|id| {
        Gd::<Object>::try_from_instance_id(id)
            .ok()
            .and_then(|owner| owner.get_script())
            .is_some_and(|script| script.instance_id() == script_id)
    })
}
