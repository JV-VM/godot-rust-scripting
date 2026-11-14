//! Per-instance state and bounded reentrant event delivery, shared by both runtimes.
use crate::bridge::RustObjectScript;
use godot::classes::{InputEvent, Object};
use godot::prelude::*;
use std::cell::{Cell, Ref, RefCell, RefMut};
use std::collections::{HashMap, VecDeque};
use std::sync::{
    Arc, Weak,
    atomic::{AtomicBool, AtomicU64, Ordering},
};

// Allocated only on construction; frames carry an owned identity, never an Rc or Gd.
static NEXT_SERIAL: AtomicU64 = AtomicU64::new(1);
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct OwnerStamp {
    pub(crate) owner: InstanceId,
    pub(crate) serial: u64,
    pub(crate) generation: u64,
}
type NativeInstance = godot::meta::conv::RawPtr<*mut std::ffi::c_void>;

type Slot = Option<Box<dyn RustObjectScript>>;

pub(crate) enum Event {
    Enter,
    Exit,
    Input(Gd<InputEvent>),
    Unhandled(Gd<InputEvent>),
    Key(Gd<InputEvent>),
    Gui(Gd<InputEvent>),
    Notification(i32, bool),
    Property(StringName, Variant),
}

pub(crate) struct State {
    value: RefCell<Slot>,
    events: RefCell<VecDeque<Event>>,
    detached: Cell<bool>,
    metadata_dirty: Cell<bool>,
    pub(crate) metadata_notifying: Cell<bool>,
    metadata_scheduled: Cell<bool>,
    owner: Cell<Option<InstanceId>>,
    generation: Cell<u64>,
    serial: u64,
    native_instance: Cell<Option<NativeInstance>>,
    cancellations: RefCell<Vec<Weak<AtomicBool>>>,
    snapshot_enabled: Cell<bool>,
    snapshot: RefCell<HashMap<StringName, Variant>>,
    native_attachment: Option<crate::native_spaces::Attachment>,
}

impl State {
    #[allow(deprecated)] // fetch_update is available on the declared Rust 1.94 MSRV.
    pub(crate) fn new(
        value: Box<dyn RustObjectScript>,
        native_attachment: Option<crate::native_spaces::Attachment>,
    ) -> Self {
        let enabled = value.reentrant_property_snapshot();
        Self {
            value: RefCell::new(Some(value)),
            events: RefCell::new(VecDeque::new()),
            detached: Cell::new(false),
            metadata_dirty: Cell::new(false),
            metadata_notifying: Cell::new(false),
            metadata_scheduled: Cell::new(false),
            owner: Cell::new(None),
            generation: Cell::new(0),
            serial: NEXT_SERIAL
                .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |n| n.checked_add(1))
                .expect("Rust script instance identity exhausted"),
            native_instance: Cell::new(None),
            cancellations: RefCell::new(Vec::new()),
            snapshot_enabled: Cell::new(enabled),
            snapshot: RefCell::new(HashMap::new()),
            native_attachment,
        }
    }
    pub(crate) fn mark_metadata(&self) {
        self.metadata_dirty.set(true);
    }
    pub(crate) fn metadata_dirty(&self) -> bool {
        self.metadata_dirty.get()
    }
    pub(crate) fn clear_metadata(&self) {
        self.metadata_dirty.set(false);
    }
    pub(crate) fn schedule_metadata(&self) -> bool {
        !self.metadata_scheduled.replace(true)
    }
    pub(crate) fn unschedule_metadata(&self) {
        self.metadata_scheduled.set(false);
    }
    pub(crate) fn set_owner(&self, id: InstanceId) {
        self.owner.set(Some(id));
    }
    /// Associate the exact opaque instance returned by the SDK factory.
    ///
    /// # Safety
    /// `instance` must be the engine instance owning this State, and its Rust
    /// destructor must call detach before the native instance is destroyed.
    pub(crate) unsafe fn set_native_instance(&self, instance: NativeInstance) {
        assert!(!instance.ptr().is_null());
        assert!(self.native_instance.get().is_none());
        self.native_instance.set(Some(instance));
    }
    pub(crate) fn stamp(&self) -> Option<OwnerStamp> {
        if self.detached.get() {
            return None;
        }
        Some(OwnerStamp {
            owner: self.owner.get()?,
            serial: self.serial,
            generation: self.generation.get(),
        })
    }
    pub(crate) fn instance_for_stamp(&self, stamp: OwnerStamp) -> Option<NativeInstance> {
        (self.stamp()? == stamp)
            .then(|| self.native_instance.get())
            .flatten()
    }
    pub(crate) fn generation(&self) -> u64 {
        self.generation.get()
    }
    pub(crate) fn alive(&self, generation: u64) -> bool {
        !self.detached.get() && self.generation.get() == generation
    }
    pub(crate) fn watch(&self, flag: &Arc<AtomicBool>) {
        let mut flags = self.cancellations.borrow_mut();
        flags.retain(|old| old.strong_count() > 0);
        flags.push(Arc::downgrade(flag));
    }
    fn cancel_jobs(&self) {
        for flag in self
            .cancellations
            .borrow_mut()
            .drain(..)
            .filter_map(|flag| flag.upgrade())
        {
            flag.store(true, Ordering::Release);
        }
    }
    pub(crate) fn replace(&self, value: Box<dyn RustObjectScript>, activate_native: bool) -> bool {
        if let Some(slot) = &self.native_attachment {
            if !slot.replace(value.as_ref(), activate_native) {
                return false;
            }
        } else if activate_native
            && (value.native_space_2d().is_some() || value.native_space_3d().is_some())
        {
            godot_error!("Native space endpoints require a matching proxy base");
            return false;
        }
        self.cancel_jobs();
        self.generation.set(
            self.generation
                .get()
                .checked_add(1)
                .expect("Rust script revision identity exhausted"),
        );
        self.clear_events();
        self.snapshot_enabled
            .set(value.reentrant_property_snapshot());
        self.snapshot.borrow_mut().clear();
        *self.value.borrow_mut() = Some(value);
        true
    }
    pub(crate) fn capture(&self, value: &dyn RustObjectScript) {
        if !self.snapshot_enabled.get() {
            return;
        }
        let values = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            crate::properties::values(value, &crate::properties::list(value), false)
                .into_iter()
                .collect()
        }));
        match values {
            Ok(values) => *self.snapshot.borrow_mut() = values,
            Err(error) => {
                godot_error!(
                    "Rust reentrant snapshot provider failed; previous snapshot retained: {}",
                    crate::debug::panic_text(error.as_ref())
                );
            }
        }
    }
    pub(crate) fn property_snapshot(&self, name: &StringName) -> Option<Variant> {
        self.snapshot.borrow().get(name).cloned()
    }
    pub(crate) fn borrow(&self) -> Ref<'_, Slot> {
        self.value.borrow()
    }
    pub(crate) fn borrow_mut(&self) -> RefMut<'_, Slot> {
        self.value.borrow_mut()
    }
    pub(crate) fn clear_events(&self) {
        self.events.borrow_mut().clear();
    }
    pub(crate) fn has_events(&self) -> bool {
        !self.events.borrow().is_empty()
    }
    pub(crate) fn detach(&self) {
        if self.detached.replace(true) {
            return;
        }
        self.native_instance.set(None);
        self.cancel_jobs();
        if let Some(slot) = &self.native_attachment {
            slot.clear();
        }
        if let Some(owner) = self.owner.get() {
            crate::ownership::unbind(owner, self);
        }
        self.events.borrow_mut().clear();
    }
    pub(crate) fn queue(&self, event: Event) -> bool {
        let mut events = self.events.borrow_mut();
        if self.detached.get() {
            return false;
        }
        if events.len() >= 128 {
            godot_error!("Rust reentrant event queue limit reached; event rejected");
            return false;
        }
        events.push_back(event);
        true
    }
    pub(crate) fn drain(&self, behavior: &mut dyn RustObjectScript, owner: &mut Gd<Object>) {
        for _ in 0..128 {
            let event = self.events.borrow_mut().pop_front();
            let Some(event) = event else {
                return;
            };
            if self.detached.get() || !owner.is_instance_valid() {
                self.clear_events();
                return;
            }
            match event {
                Event::Property(name, value) => {
                    let revision = behavior.property_list_revision();
                    if !behavior.set_property(&name.to_string(), &value) {
                        godot_error!("Rust deferred property write rejected: {}", name);
                    }
                    if revision != behavior.property_list_revision() {
                        self.mark_metadata();
                    }
                }
                Event::Enter => behavior.enter_tree(owner),
                Event::Exit => behavior.exit_tree(owner),
                Event::Input(event) => behavior.input(owner, event),
                Event::Unhandled(event) => behavior.unhandled_input(owner, event),
                Event::Key(event) => behavior.unhandled_key_input(owner, event),
                Event::Gui(event) => behavior.gui_input(owner, event),
                Event::Notification(what, reversed) => behavior.notification(owner, what, reversed),
            }
        }
        if self.has_events() {
            self.clear_events();
            godot_error!("Rust reentrant delivery limit reached; recursive events discarded");
        }
    }
}

impl Drop for State {
    fn drop(&mut self) {
        self.detach();
    }
}
