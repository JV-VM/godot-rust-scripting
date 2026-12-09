//! Cold-path language services. Engine values stay on the main thread; worker
//! registration contains only owned Rust integers, never Gd or Variant values.
use godot::builtin::{AnyDictionary, Array, VarArray, VarDictionary};
use godot::prelude::*;
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};

static INITIALIZED: AtomicBool = AtomicBool::new(false);
static EPOCH: AtomicU64 = AtomicU64::new(1);
static ENTERED: AtomicU64 = AtomicU64::new(0);
static EXITED: AtomicU64 = AtomicU64::new(0);
const HOOKS: &[&str] = &[
    "_init",
    "_add_global_constant",
    "_add_named_global_constant",
    "_remove_named_global_constant",
    "_thread_enter",
    "_thread_exit",
    "_debug_get_globals",
    "_get_public_functions",
    "_get_public_constants",
    "_get_public_annotations",
    "_profiling_set_save_native_calls",
];
static HITS: [AtomicU64; 11] = [const { AtomicU64::new(0) }; 11];

/// Cold protocol entry counters, never on Node process/physics callback paths.
pub(crate) fn hit(name: &str) {
    if let Some(index) = HOOKS.iter().position(|value| *value == name) {
        HITS[index].fetch_add(1, Ordering::Relaxed);
    }
}
pub(crate) fn protocol_hits() -> VarDictionary {
    let mut result = VarDictionary::new();
    for (name, counter) in HOOKS.iter().zip(&HITS) {
        result.set(*name, counter.load(Ordering::Relaxed) as i64);
    }
    result
}
thread_local! {
    static GLOBALS: RefCell<BTreeMap<String, Variant>> = const {RefCell::new(BTreeMap::new())};
    static THREAD: Cell<ThreadContext> = const {Cell::new(ThreadContext {epoch:0,depth:0})};
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ThreadContext {
    pub epoch: u64,
    pub depth: u32,
}

pub(crate) fn initialize() {
    hit("_init");
    INITIALIZED.store(true, Ordering::Release);
    // Godot can deliver global constants before language initialization.
    // Keep them until finish instead of discarding the engine's registrations.
    let _ = thread_context();
}

pub(crate) fn finish() {
    INITIALIZED.store(false, Ordering::Release);
    EPOCH.fetch_add(1, Ordering::AcqRel);
    if godot::init::is_main_thread() {
        let previous = GLOBALS.with(|globals| std::mem::take(&mut *globals.borrow_mut()));
        // Releasing a RefCounted global may execute its user Drop implementation.
        // Never keep the registry borrowed while destructors can reenter it.
        drop(previous);
    }
    THREAD.with(|context| context.set(ThreadContext { epoch: 0, depth: 0 }));
}

pub fn thread_context() -> ThreadContext {
    let epoch = EPOCH.load(Ordering::Acquire);
    THREAD.with(|context| {
        let mut value = context.get();
        if value.epoch != epoch {
            value = ThreadContext { epoch, depth: 0 };
            context.set(value);
        }
        value
    })
}

pub(crate) fn thread_enter() {
    hit("_thread_enter");
    let mut value = thread_context();
    value.depth = value.depth.saturating_add(1);
    THREAD.with(|context| context.set(value));
    ENTERED.fetch_add(1, Ordering::Relaxed);
}

pub(crate) fn thread_exit() {
    hit("_thread_exit");
    let mut value = thread_context();
    if value.depth != 0 {
        value.depth -= 1;
        THREAD.with(|context| context.set(value));
        EXITED.fetch_add(1, Ordering::Relaxed);
    }
}

pub(crate) fn add_constant(name: &str, value: Variant) {
    if !godot::init::is_main_thread() || name.is_empty() {
        return;
    }
    let previous = GLOBALS.with(|globals| globals.borrow_mut().insert(name.into(), value));
    drop(previous);
}

pub(crate) fn remove_constant(name: &str) {
    if godot::init::is_main_thread() {
        let previous = GLOBALS.with(|globals| globals.borrow_mut().remove(name));
        drop(previous);
    }
}

/// Engine/named global constants registered by ScriptLanguageExtension.
pub fn global_constant(name: &str) -> Option<Variant> {
    if !godot::init::is_main_thread() {
        return None;
    }
    GLOBALS.with(|globals| globals.borrow().get(name).cloned())
}

pub fn global_constants() -> VarDictionary {
    let mut result = VarDictionary::new();
    if godot::init::is_main_thread() {
        GLOBALS.with(|globals| {
            for (name, value) in globals.borrow().iter() {
                result.set(name.as_str(), value);
            }
        });
    }
    result
}

pub fn thread_context_info() -> VarDictionary {
    let context = thread_context();
    let mut result = VarDictionary::new();
    result.set("initialized", INITIALIZED.load(Ordering::Acquire));
    result.set("epoch", context.epoch as i64);
    result.set("depth", i64::from(context.depth));
    result.set("entered", ENTERED.load(Ordering::Relaxed) as i64);
    result.set("exited", EXITED.load(Ordering::Relaxed) as i64);
    result
}

pub(crate) fn debug_globals(max_subitems: i32) -> AnyDictionary {
    hit("_debug_get_globals");
    let mut names = PackedStringArray::new();
    let mut values = VarArray::new();
    let limit = if max_subitems < 0 {
        usize::MAX
    } else {
        max_subitems as usize
    };
    if godot::init::is_main_thread() {
        GLOBALS.with(|globals| {
            for (name, value) in globals.borrow().iter().take(limit) {
                names.push(name.as_str());
                values.push(value);
            }
        });
    }
    let mut result = VarDictionary::new();
    result.set("globals", &names);
    result.set("values", &values);
    result.upcast_any_dictionary()
}

fn property(name: &str, kind: VariantType) -> VarDictionary {
    let mut result = VarDictionary::new();
    result.set("name", name);
    result.set("type", kind.ord());
    result.set("hint", 0);
    result.set("hint_string", "");
    result.set("usage", 6);
    result
}

fn signature(name: &str, arguments: &[(&str, VariantType)], output: VariantType) -> AnyDictionary {
    let mut result = VarDictionary::new();
    let mut args = Array::<VarDictionary>::new();
    for (name, kind) in arguments {
        args.push(&property(name, *kind));
    }
    result.set("name", name);
    result.set("args", &args);
    result.set("default_args", &VarArray::new());
    result.set("return", &property("", output));
    result.set("flags", 1);
    result.upcast_any_dictionary()
}

pub(crate) fn public_constants() -> AnyDictionary {
    hit("_get_public_constants");
    // Godot 4.7.2 reads consecutive integer keys containing name/value
    // dictionaries. Keep the Rust-facing get-by-name API separate.
    let mut result = VarDictionary::new();
    for (index, (name, value)) in global_constants().iter_shared().enumerate() {
        let mut entry = VarDictionary::new();
        entry.set("name", &name);
        entry.set("value", &value);
        result.set(index as i64, &entry);
    }
    result.upcast_any_dictionary()
}

pub(crate) fn public_functions() -> Array<AnyDictionary> {
    hit("_get_public_functions");
    let mut result = Array::new();
    result.push(signature(
        "global_constant",
        &[("name", VariantType::STRING)],
        VariantType::NIL,
    ));
    result.push(signature("global_constants", &[], VariantType::DICTIONARY));
    result.push(signature(
        "thread_context_info",
        &[],
        VariantType::DICTIONARY,
    ));
    result
}

pub(crate) fn public_annotations() -> Array<AnyDictionary> {
    hit("_get_public_annotations");
    let mut result = Array::new();
    // Only declarations actually accepted by the shipped procedural macros.
    for name in [
        "rust_script",
        "rust_handlers",
        "func",
        "signal",
        "constant",
        "constructor",
        "callback",
        "virtual_method",
        "owner",
        "default",
        "export",
    ] {
        result.push(signature(name, &[], VariantType::NIL));
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn thread_hooks_are_balanced_and_thread_local_without_engine_values() {
        let before = thread_context();
        std::thread::spawn(|| {
            assert_eq!(thread_context().depth, 0);
            thread_enter();
            thread_enter();
            assert_eq!(thread_context().depth, 2);
            thread_exit();
            thread_exit();
            thread_exit();
            assert_eq!(thread_context().depth, 0);
        })
        .join()
        .unwrap();
        assert_eq!(thread_context(), before);
    }
}
