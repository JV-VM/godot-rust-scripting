//! Godot pool I/O with owned results; Script resources are materialized only on main.
use godot::{
    builtin::VarDictionary,
    classes::{Engine, FileAccess, IScriptExtension, ProjectSettings, ResourceLoader},
    prelude::*,
};
use std::{
    cell::RefCell,
    collections::HashMap,
    path::{Component, Path},
    sync::atomic::{AtomicI64, Ordering},
    time::SystemTime,
};
const CAPACITY: usize = 16;
const MAX_BYTES: u64 = 4 * 1024 * 1024;
static NEXT: AtomicI64 = AtomicI64::new(0);
#[derive(PartialEq, Eq)]
struct Stamp(u64, Option<SystemTime>);
fn stamp(path: &str) -> Option<Stamp> {
    std::fs::metadata(path)
        .ok()
        .map(|m| Stamp(m.len(), m.modified().ok()))
}
struct Snapshot {
    source: String,
    stamp: Option<Stamp>,
}
struct Job {
    path: String,
    local: String,
    task: crate::tasks::PoolTask<Result<Snapshot, String>>,
}
thread_local! {static JOBS:RefCell<HashMap<i64,Job>>=RefCell::new(HashMap::new());}
fn insert(id: i64, job: Job) -> bool {
    JOBS.with(|jobs| {
        let mut jobs = jobs.borrow_mut();
        if jobs.len() >= CAPACITY {
            let old = *jobs.keys().min().unwrap();
            if id < old {
                return false;
            }
            jobs.remove(&old);
        }
        jobs.insert(id, job);
        true
    })
}
pub(crate) fn request(path: String) -> i64 {
    if !godot::init::is_main_thread() {
        return 0;
    }
    let Some(relative) = path.strip_prefix("res://") else {
        return 0;
    };
    if !relative.ends_with(".rs")
        || relative.contains('\\')
        || Path::new(relative)
            .components()
            .any(|c| !matches!(c, Component::Normal(_)))
    {
        return 0;
    }
    let local = ProjectSettings::singleton()
        .globalize_path(path.as_str())
        .to_string();
    let read_path = path.clone();
    let read_local = local.clone();
    let task = crate::tasks::spawn_cancellable(move |cancel| {
        if cancel.is_cancelled() {
            return Err("Source request cancelled".into());
        }
        let before = stamp(&read_local);
        // This FileAccess is local to the worker. No Gd/Variant is captured or returned,
        // and FileAccess preserves res:// access in exported PCKs as well as on disk.
        let Some(mut file) = FileAccess::open(
            read_path.as_str(),
            godot::classes::file_access::ModeFlags::READ,
        ) else {
            return Err(format!("Cannot open Rust source: {}", read_path));
        };
        let length = file.get_length();
        if length > MAX_BYTES {
            return Err("Rust source exceeds the 4 MiB request budget".into());
        }
        let source = String::from_utf8(file.get_buffer(length as i64).as_slice().to_vec())
            .map_err(|_| "Rust source is not UTF-8".to_owned())?;
        if source.len() as u64 != length || before != stamp(&read_local) {
            return Err("Source changed while being read; request again".into());
        }
        if cancel.is_cancelled() {
            return Err("Source request cancelled".into());
        }
        Ok(Snapshot {
            source,
            stamp: before,
        })
    });
    let Ok(task) = task else { return 0 };
    let id = NEXT.fetch_add(1, Ordering::Relaxed) + 1;
    insert(id, Job { path, local, task });
    id
}
fn response(status: &str, message: &str) -> VarDictionary {
    let mut value = VarDictionary::new();
    value.set("status", status);
    if !message.is_empty() {
        value.set("message", message);
    }
    value
}
pub(crate) fn poll(id: i64) -> VarDictionary {
    if !godot::init::is_main_thread() {
        return response("error", "Rust source polling requires the main thread");
    }
    let Some(mut job) = JOBS.with(|jobs| jobs.borrow_mut().remove(&id)) else {
        return response("cancelled", "Request no longer available");
    };
    match job.task.try_take() {
        Ok(None) => {
            if insert(id, job) {
                response("pending", "")
            } else {
                response("cancelled", "Request superseded")
            }
        }
        Err(error) => response("error", &format!("Source worker failed: {error:?}")),
        Ok(Some(Err(error))) => response("error", &error),
        Ok(Some(Ok(snapshot))) => {
            if stamp(&job.local) != snapshot.stamp {
                return response(
                    "error",
                    "Source changed before materialization; request again",
                );
            }
            if !crate::editor::has_script_marker(&snapshot.source)
                && !Engine::singleton().is_editor_hint()
            {
                return response(
                    "error",
                    "Pure Rust modules are Cargo code, not runtime Script resources",
                );
            }
            let script = if let Some(resource) =
                ResourceLoader::singleton().get_cached_ref(job.path.as_str())
            {
                let Ok(script) = resource.try_cast::<crate::script::RustScript>() else {
                    return response("error", "Cached resource has another type");
                };
                // Respect cached identity and unsaved editor source. A background
                // read must not silently overwrite a live Script or refresh its
                // behavior; the caller must explicitly save/reload conflicting text.
                if script.bind().get_source_code().to_string() != snapshot.source {
                    return response(
                        "error",
                        "Cached Rust source differs from disk; save or explicitly reload before requesting again",
                    );
                }
                script
            } else {
                let mut script =
                    crate::script::RustScript::with_source(snapshot.source.as_str().into());
                script.set_path(job.path.as_str());
                script
            };
            let mut value = response("ready", "");
            value.set("script", &script.to_variant());
            value
        }
    }
}
pub(crate) fn cancel(id: i64) -> bool {
    if !godot::init::is_main_thread() {
        return false;
    }
    JOBS.with(|jobs| jobs.borrow_mut().remove(&id).is_some())
}
pub(crate) fn shutdown() {
    JOBS.with(|jobs| jobs.borrow_mut().clear());
}
