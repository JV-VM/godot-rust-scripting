use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::Instant;

use godot::classes::{Engine, native::ScriptLanguageExtensionProfilingInfo};
use godot::prelude::*;

#[derive(Default, Clone)]
struct Sample {
    calls: u64,
    micros: u64,
}

#[derive(Default)]
struct State {
    accumulated: HashMap<String, Sample>,
    frame: HashMap<String, Sample>,
    completed_frame: HashMap<String, Sample>,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();
static ACTIVE: AtomicBool = AtomicBool::new(false);
static SAVE_NATIVE: AtomicBool = AtomicBool::new(false);

pub fn set_save_native_calls(enable: bool) {
    SAVE_NATIVE.store(enable, Ordering::Release);
}

/// Profile an explicitly instrumented engine call without retaining its owner.
/// Ordinary godot-rust API calls are not intercepted by this opt-in boundary.
pub fn native_call<T>(name: &str, call: impl FnOnce() -> T) -> T {
    let _guard = if SAVE_NATIVE.load(Ordering::Acquire) {
        Guard::new(|| format!("native::{name}"))
    } else {
        Guard::Inactive
    };
    call()
}

fn state() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::default()))
}

pub fn start() {
    if let Ok(mut state) = state().lock() {
        state.accumulated.clear();
        state.frame.clear();
        state.completed_frame.clear();
        ACTIVE.store(true, Ordering::Release);
    }
}

pub fn stop() {
    ACTIVE.store(false, Ordering::Release);
}

pub fn is_active() -> bool {
    ACTIVE.load(Ordering::Acquire)
}

pub fn next_frame() {
    if let Ok(mut state) = state().lock() {
        let State {
            frame,
            completed_frame,
            ..
        } = &mut *state;
        std::mem::swap(frame, completed_frame);
        frame.clear();
    }
}

pub enum Guard {
    Inactive,
    Active { signature: String, started: Instant },
}

impl Guard {
    pub fn new(signature: impl FnOnce() -> String) -> Self {
        if !ACTIVE.load(Ordering::Acquire) {
            return Self::Inactive;
        }
        Self::Active {
            signature: signature(),
            started: Instant::now(),
        }
    }
}

impl Drop for Guard {
    fn drop(&mut self) {
        let Self::Active { signature, started } = self else {
            return;
        };
        let micros = started.elapsed().as_micros().min(u64::MAX as u128) as u64;
        if let Ok(mut state) = state().lock() {
            record(&mut state.accumulated, signature, micros);
            record(&mut state.frame, signature, micros);
        }
    }
}

fn record(map: &mut HashMap<String, Sample>, name: &str, micros: u64) {
    let sample = map.entry(name.to_string()).or_default();
    sample.calls += 1;
    sample.micros = sample.micros.saturating_add(micros);
}

// The pinned engine passes its ScriptLanguage::ProfilingInfo array directly.
// Its public extension API describes only the first four fields.
#[repr(C)]
struct OfficialGodot472ProfilingInfo {
    signature: StringName,
    call_count: u64,
    total_time: u64,
    self_time: u64,
    internal_time: u64,
}

fn native_layout_verified() -> bool {
    static SUPPORTS_LAYOUT: OnceLock<bool> = OnceLock::new();
    *SUPPORTS_LAYOUT.get_or_init(|| {
        let version = Engine::singleton().get_version_info();
        version
            .get("build")
            .and_then(|value| value.try_to::<GString>().ok())
            .is_some_and(|build| build == "official")
            && version
                .get("hash")
                .and_then(|value| value.try_to::<GString>().ok())
                .is_some_and(|hash| hash == "ed1daf0bf001b61586d9930840f2f1394092c079")
    })
}

/// Signatures recorded since profiling started (`frame == false`) or during the
/// last completed frame, ordered by descending time. Safe Rust callers use this
/// instead of `copy_to`, whose buffer layout belongs to the engine.
pub fn recorded_signatures(frame: bool) -> Vec<String> {
    let Ok(state) = state().lock() else { return Vec::new() };
    let map = if frame { &state.completed_frame } else { &state.accumulated };
    let mut entries: Vec<_> = map.iter().collect();
    entries.sort_by(|a, b| b.1.micros.cmp(&a.1.micros));
    entries.into_iter().map(|(name, _)| name.clone()).collect()
}

/// Writes only as many entries as Godot allocated and returns that count.
///
/// # Safety
/// `buffer` must be the initialized `ScriptLanguage::ProfilingInfo` array that
/// the pinned engine lends to `_profiling_get_*_data`, with at least `max`
/// entries. Its native stride is larger than the binding's
/// `ScriptLanguageExtensionProfilingInfo`; a buffer of that binding type is
/// too small and is corrupted by this call.
pub unsafe fn copy_to(
    buffer: *mut ScriptLanguageExtensionProfilingInfo,
    max: i32,
    frame: bool,
) -> i32 {
    let buffer = buffer.cast::<OfficialGodot472ProfilingInfo>();
    if buffer.is_null() || !buffer.is_aligned() || max <= 0 || !native_layout_verified() {
        return 0;
    }
    let Ok(state) = state().lock() else { return 0 };
    let map = if frame {
        &state.completed_frame
    } else {
        &state.accumulated
    };
    let mut entries: Vec<_> = map.iter().collect();
    entries.sort_by(|a, b| b.1.micros.cmp(&a.1.micros));
    let count = entries.len().min(max as usize);
    for (index, (name, sample)) in entries.into_iter().take(count).enumerate() {
        // SAFETY: The exact engine above lends an initialized array of at least `max` entries.
        unsafe {
            *buffer.add(index) = OfficialGodot472ProfilingInfo {
                signature: StringName::from(name.as_str()),
                call_count: sample.calls,
                total_time: sample.micros,
                self_time: sample.micros,
                internal_time: 0,
            };
        }
    }
    count as i32
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inactive_callbacks_skip_signature_and_active_callbacks_are_recorded() {
        stop();
        let _inactive = Guard::new(|| panic!("inactive profiling evaluated its signature"));

        start();
        drop(Guard::new(|| "res://sample.rs::_process".to_owned()));
        stop();

        let guard = state().lock().unwrap();
        assert_eq!(guard.accumulated["res://sample.rs::_process"].calls, 1);
        assert_eq!(guard.frame["res://sample.rs::_process"].calls, 1);
        drop(guard);
        start();
        set_save_native_calls(false);
        assert_eq!(native_call("disabled", || 7), 7);
        set_save_native_calls(true);
        assert_eq!(native_call("enabled", || 9), 9);
        stop();
        set_save_native_calls(false);
        let state = state().lock().unwrap();
        assert!(!state.accumulated.contains_key("native::disabled"));
        assert_eq!(state.accumulated["native::enabled"].calls, 1);
    }
}
