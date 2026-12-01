//! Explicit .rustgraph Resource loader/saver. Native formats retain their own
//! semantics. Graph data uses object-free Variant bytes; user scripts attach
//! only after shape validation, on the main thread.
use godot::classes::{
    FileAccess, IResourceFormatLoader, IResourceFormatSaver, Resource, ResourceFormatLoader,
    ResourceFormatSaver, ResourceLoader, ResourceUid,
};
use godot::global::Error;
use godot::prelude::*;
use std::cell::RefCell;
use std::io::Write;
use std::sync::atomic::{AtomicU64, Ordering};

const HELPER: &str = "res://addons/rust_scripting/resource_graph.gd";
// The envelope puts identity and content in the same atomic write. Legacy
// files remain readable and acquire an embedded identity on a project save.
const UID_MAGIC: &[u8] = b"RUSTGRAPH2\n";
const UID_HEADER: usize = UID_MAGIC.len() + 8;
const LIMIT: usize = 64 * 1024 * 1024;
thread_local! {
    static LOADER:RefCell<Option<Gd<RustGraphLoader>>>=const {RefCell::new(None)};
    static SAVER:RefCell<Option<Gd<RustGraphSaver>>>=const {RefCell::new(None)};
}
fn extensions() -> PackedStringArray {
    let mut result = PackedStringArray::new();
    result.push("rustgraph");
    result
}
fn invoke(name: &str, args: &[Variant]) -> Option<Variant> {
    let mut helper = ResourceLoader::singleton().load(HELPER)?;
    helper.try_call(name, args).ok()
}

pub(crate) fn start() {
    let loader = RustGraphLoader::new_gd();
    let saver = RustGraphSaver::new_gd();
    ResourceLoader::singleton().add_resource_format_loader(&loader);
    godot::classes::ResourceSaver::singleton().add_resource_format_saver(&saver);
    LOADER.with(|slot| *slot.borrow_mut() = Some(loader));
    SAVER.with(|slot| *slot.borrow_mut() = Some(saver));
}
pub(crate) fn shutdown() {
    LOADER.with(|slot| {
        if let Some(loader) = slot.borrow_mut().take() {
            ResourceLoader::singleton().remove_resource_format_loader(&loader);
        }
    });
    SAVER.with(|slot| {
        if let Some(saver) = slot.borrow_mut().take() {
            godot::classes::ResourceSaver::singleton().remove_resource_format_saver(&saver);
        }
    });
}

#[derive(GodotClass)]
#[class(base=ResourceFormatLoader,tool,init)]
struct RustGraphLoader {
    base: Base<ResourceFormatLoader>,
}
#[godot_api]
impl IResourceFormatLoader for RustGraphLoader {
    fn get_recognized_extensions(&self) -> PackedStringArray {
        extensions()
    }
    fn handles_type(&self, type_: StringName) -> bool {
        type_.is_empty() || type_ == "Resource"
    }
    fn get_resource_type(&self, path: GString) -> GString {
        if path.to_string().ends_with(".rustgraph") {
            "Resource".into()
        } else {
            GString::new()
        }
    }
    fn get_resource_uid(&self, path: GString) -> i64 {
        if path.to_string().ends_with(".rustgraph") {
            graph_uid(&path).unwrap_or(-1)
        } else {
            -1
        }
    }
    fn get_dependencies(&self, path: GString, add_types: bool) -> PackedStringArray {
        let Some(bytes) = read(&path) else {
            return PackedStringArray::new();
        };
        invoke(
            "dependencies",
            &[bytes.to_variant(), add_types.to_variant()],
        )
        .and_then(|value| value.try_to::<PackedStringArray>().ok())
        .unwrap_or_default()
    }
    fn rename_dependencies(&self, path: GString, renames: VarDictionary) -> Error {
        let Some(bytes) = read(&path) else {
            return Error::ERR_CANT_OPEN;
        };
        let Some(updated) = invoke(
            "rewrite_dependencies",
            &[bytes.to_variant(), renames.to_variant()],
        )
        .and_then(|v| v.try_to::<PackedByteArray>().ok()) else {
            return Error::ERR_FILE_CORRUPT;
        };
        if updated.is_empty() {
            return Error::ERR_FILE_CORRUPT;
        }
        publish_graph(&path, updated.as_slice(), graph_uid(&path))
    }
    fn load(
        &self,
        path: GString,
        _original_path: GString,
        _use_sub_threads: bool,
        _cache_mode: i32,
    ) -> Variant {
        if !godot::init::is_main_thread() {
            return Error::ERR_UNAVAILABLE.to_variant();
        }
        let Some(bytes) = read(&path) else {
            return Error::ERR_CANT_OPEN.to_variant();
        };
        invoke("decode", &[bytes.to_variant()])
            .filter(|value| value.try_to::<Gd<Resource>>().is_ok())
            .unwrap_or_else(|| Error::ERR_FILE_CORRUPT.to_variant())
    }
}

#[derive(GodotClass)]
#[class(base=ResourceFormatSaver,tool,init)]
struct RustGraphSaver {
    base: Base<ResourceFormatSaver>,
}
#[godot_api]
impl IResourceFormatSaver for RustGraphSaver {
    fn recognize(&self, resource: Option<Gd<Resource>>) -> bool {
        resource.is_some_and(|value| value.get_class() == "Resource")
    }
    fn get_recognized_extensions(&self, resource: Option<Gd<Resource>>) -> PackedStringArray {
        if self.recognize(resource) {
            extensions()
        } else {
            PackedStringArray::new()
        }
    }
    fn recognize_path(&self, resource: Option<Gd<Resource>>, path: GString) -> bool {
        path.to_string().ends_with(".rustgraph") && self.recognize(resource)
    }
    fn set_uid(&mut self, path: GString, uid: i64) -> Error {
        if !path.to_string().ends_with(".rustgraph") {
            return Error::ERR_UNAVAILABLE;
        }
        if uid < 0 {
            return Error::ERR_INVALID_PARAMETER;
        }
        let ids = ResourceUid::singleton();
        if ids.has_id(uid) {
            let original = ids.get_id_path(uid);
            if original != path && FileAccess::file_exists(&original) {
                return Error::ERR_ALREADY_EXISTS;
            }
        }
        let Some(bytes) = read(&path) else {
            return Error::ERR_FILE_CORRUPT;
        };
        publish_graph(&path, bytes.as_slice(), Some(uid))
    }
    fn save(&mut self, resource: Option<Gd<Resource>>, path: GString, _flags: u32) -> Error {
        if !godot::init::is_main_thread() {
            return Error::ERR_UNAVAILABLE;
        }
        let Some(resource) = resource else {
            return Error::ERR_INVALID_PARAMETER;
        };
        let Some(bytes) = invoke("encode", &[resource.to_variant()])
            .and_then(|v| v.try_to::<PackedByteArray>().ok())
        else {
            return Error::ERR_PARSE_ERROR;
        };
        if bytes.is_empty() || bytes.len() > LIMIT {
            return Error::ERR_INVALID_DATA;
        }
        let uid = graph_uid(&path).or_else(|| {
            path.to_string()
                .starts_with("res://")
                .then(|| ResourceUid::singleton().create_id())
        });
        publish_graph(&path, bytes.as_slice(), uid)
    }
}

fn embedded_uid(header: &[u8]) -> Option<i64> {
    let raw = header.strip_prefix(UID_MAGIC)?.get(..8)?;
    let uid = i64::from_le_bytes(raw.try_into().ok()?);
    (uid >= 0).then_some(uid)
}

fn graph_uid(path: &GString) -> Option<i64> {
    if !FileAccess::file_exists(path) {
        return None;
    }
    let mut file = FileAccess::open(path, godot::classes::file_access::ModeFlags::READ)?;
    if let Some(uid) = embedded_uid(file.get_buffer(UID_HEADER as i64).as_slice()) {
        return Some(uid);
    }
    let old = crate::source_identity::uid(path);
    (old >= 0).then_some(old)
}

fn read(path: &GString) -> Option<PackedByteArray> {
    let mut file = FileAccess::open(path, godot::classes::file_access::ModeFlags::READ)?;
    let length = usize::try_from(file.get_length()).ok()?;
    if length > LIMIT + UID_HEADER {
        return None;
    }
    let bytes = file.get_buffer(length as i64);
    let raw = bytes.as_slice();
    let payload = if raw.starts_with(UID_MAGIC) {
        embedded_uid(raw)?;
        &raw[UID_HEADER..]
    } else {
        raw
    };
    (payload.len() <= LIMIT && payload.starts_with(b"RUSTGRAPH1\n"))
        .then(|| PackedByteArray::from(payload))
}

fn publish_graph(path: &GString, payload: &[u8], uid: Option<i64>) -> Error {
    let Some(uid) = uid else {
        return publish(path, payload);
    };
    let mut bytes = Vec::with_capacity(UID_HEADER + payload.len());
    bytes.extend_from_slice(UID_MAGIC);
    bytes.extend_from_slice(&uid.to_le_bytes());
    bytes.extend_from_slice(payload);
    publish(path, &bytes)
}
fn publish(path: &GString, bytes: &[u8]) -> Error {
    let absolute = godot::classes::ProjectSettings::singleton()
        .globalize_path(path)
        .to_string();
    match atomic_write(std::path::Path::new(&absolute), bytes) {
        Ok(()) => Error::OK,
        Err(error) => {
            godot_error!("Rust resource graph publication failed: {}", error);
            Error::ERR_CANT_CREATE
        }
    }
}

fn atomic_write(path: &std::path::Path, bytes: &[u8]) -> std::io::Result<()> {
    static SERIAL: AtomicU64 = AtomicU64::new(0);
    let parent = path
        .parent()
        .ok_or_else(|| std::io::Error::other("missing parent directory"))?;
    if std::fs::metadata(path).is_ok_and(|metadata| metadata.permissions().readonly()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "Graph is read-only",
        ));
    }
    if std::fs::symlink_metadata(path).is_ok_and(|metadata| metadata.file_type().is_symlink()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "Refusing to replace a symlink",
        ));
    }
    let name = path
        .file_name()
        .ok_or_else(|| std::io::Error::other("missing file name"))?
        .to_string_lossy();
    let temporary = parent.join(format!(
        ".{name}.rustgraph-{}-{}",
        std::process::id(),
        SERIAL.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)?;
    let result = (|| {
        if let Ok(metadata) = std::fs::metadata(path) {
            file.set_permissions(metadata.permissions())?;
        }
        file.write_all(bytes)?;
        file.sync_all()?;
        drop(file);
        std::fs::rename(&temporary, path)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&temporary);
    }
    result
}
