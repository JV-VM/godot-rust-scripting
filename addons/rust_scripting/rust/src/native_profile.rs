//! Capability negotiation for an optional, separately qualified engine profile.
//! Official Godot stays on the original code path; version strings alone never
//! authorize unsafe MethodInfo default-argument ABI assumptions.
use godot::{classes::ClassDb, prelude::*};
use std::sync::atomic::{AtomicU8, Ordering};
const MARKER: i64 = 0x52530103;
static FEATURES: AtomicU8 = AtomicU8::new(0);
pub(crate) fn sample() {
    let mut db = ClassDb::singleton();
    let mut flags = if db.class_has_method("ScriptExtension", "get_native_script_contracts") {
        let value = db.class_call_static("ScriptExtension", "get_native_script_contracts", &[]);
        if value.try_to::<i64>().ok() == Some(MARKER) {
            3
        } else {
            0
        }
    } else {
        0
    };
    if flags == 3
        && db.class_has_method("ScriptExtension", "get_native_resource_operations")
        && db
            .class_call_static("ScriptExtension", "get_native_resource_operations", &[])
            .try_to::<i64>()
            .ok()
            == Some(1)
    {
        flags |= 4;
    }
    FEATURES.store(flags, Ordering::Release);
}
pub(crate) fn defaults() -> bool {
    FEATURES.load(Ordering::Acquire) & 1 != 0
}
pub(crate) fn statics() -> bool {
    FEATURES.load(Ordering::Acquire) & 2 != 0
}
pub(crate) fn info() -> godot::builtin::VarDictionary {
    let mut info = godot::builtin::VarDictionary::new();
    info.set(
        "profile",
        if FEATURES.load(Ordering::Acquire) == 7 {
            "godot-4.7.2-contracts-v2"
        } else if FEATURES.load(Ordering::Acquire) == 3 {
            "godot-4.7.2-contracts-v1"
        } else {
            "official"
        },
    );
    info.set("native_defaults", defaults());
    info.set("static_calls", statics());
    info.set(
        "resource_operations",
        FEATURES.load(Ordering::Acquire) & 4 != 0,
    );
    info
}
