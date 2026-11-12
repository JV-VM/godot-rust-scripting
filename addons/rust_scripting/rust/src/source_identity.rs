//! File-backed script identity and atomic author-source/UID writes.
use godot::{
    classes::{FileAccess, ProjectSettings, ResourceUid},
    global::Error,
    prelude::*,
};
use std::{
    cell::RefCell,
    collections::HashMap,
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
};
thread_local! {static MOVES:RefCell<HashMap<String,(String,i64)>>=RefCell::new(HashMap::new());}
static NEXT: AtomicU64 = AtomicU64::new(0);

pub(crate) fn moved(old: &str, new: &str) {
    if old.is_empty() || old == new {
        return;
    }
    let identity = uid(&GString::from(new));
    let original = MOVES
        .with(|m| {
            m.borrow()
                .get(old)
                .filter(|(_, id)| *id == identity)
                .map(|(path, _)| path.clone())
        })
        .unwrap_or_else(|| old.to_owned());
    MOVES.with(|m| {
        m.borrow_mut().insert(new.to_owned(), (original, identity));
    });
}
pub(crate) fn compiled_path(path: &str) -> String {
    let sidecar = format!("{path}.uid");
    if FileAccess::file_exists(sidecar.as_str()) {
        let text = FileAccess::get_file_as_string(sidecar.as_str()).to_string();
        if let Some(compiled) = crate::bridge::compiled_uid_path(text.trim()) {
            return compiled.to_owned();
        }
    }
    let identity = uid(&GString::from(path));
    if let Some(original) = MOVES.with(|m| {
        m.borrow()
            .get(path)
            .filter(|(_, id)| *id == identity)
            .map(|(p, _)| p.clone())
    }) {
        return original;
    }
    path.to_owned()
}
pub(crate) fn uid(path: &GString) -> i64 {
    let sidecar = format!("{path}.uid");
    if !FileAccess::file_exists(sidecar.as_str()) {
        return -1;
    }
    ResourceUid::singleton().text_to_id(
        FileAccess::get_file_as_string(sidecar.as_str())
            .to_string()
            .trim(),
    )
}
fn local_path(path: &str) -> Result<PathBuf, Error> {
    if !path.starts_with("res://")
        || Path::new(path.trim_start_matches("res://"))
            .components()
            .any(|c| !matches!(c, std::path::Component::Normal(_)))
        || path.contains('\\')
    {
        return Err(Error::ERR_INVALID_PARAMETER);
    }
    let root = PathBuf::from(
        ProjectSettings::singleton()
            .globalize_path("res://")
            .to_string(),
    );
    let full = PathBuf::from(
        ProjectSettings::singleton()
            .globalize_path(path)
            .to_string(),
    );
    let parent = full
        .parent()
        .ok_or(Error::ERR_INVALID_PARAMETER)?
        .canonicalize()
        .map_err(|_| Error::ERR_FILE_BAD_PATH)?;
    if !parent.starts_with(root.canonicalize().map_err(|_| Error::ERR_FILE_BAD_PATH)?) {
        return Err(Error::ERR_UNAUTHORIZED);
    }
    Ok(full)
}
fn atomic_write(path: &Path, text: &str) -> std::io::Result<()> {
    if fs::metadata(path).is_ok_and(|m| m.permissions().readonly()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "Source is read-only",
        ));
    }
    if fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_symlink()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "Refusing to replace a symlink",
        ));
    }
    let parent = path
        .parent()
        .ok_or_else(|| std::io::Error::other("Missing parent directory"))?;
    let name = path
        .file_name()
        .ok_or_else(|| std::io::Error::other("Missing filename"))?
        .to_string_lossy();
    let temp = parent.join(format!(
        ".{name}.rust-tmp-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    let result = (|| {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp)?;
        if let Ok(meta) = fs::metadata(path) {
            file.set_permissions(meta.permissions())?;
        }
        file.write_all(text.as_bytes())?;
        file.sync_all()?;
        drop(file);
        fs::rename(&temp, path)?;
        #[cfg(unix)]
        {
            fs::File::open(parent)?.sync_all()?;
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}
pub(crate) fn save_source(path: &GString, text: &GString) -> Error {
    let Ok(local) = local_path(&path.to_string()) else {
        return Error::ERR_UNAUTHORIZED;
    };
    match atomic_write(&local, &text.to_string()) {
        Ok(()) => Error::OK,
        Err(error) => {
            godot_error!("Rust source save failed for {}: {}", path, error);
            Error::ERR_FILE_CANT_WRITE
        }
    }
}
pub(crate) fn set_uid(path: &GString, id: i64) -> Error {
    if id < 0 {
        return Error::ERR_INVALID_PARAMETER;
    }
    let manager = ResourceUid::singleton();
    if manager.has_id(id) {
        let existing = manager.get_id_path(id);
        if existing != *path && FileAccess::file_exists(&existing) {
            return Error::ERR_ALREADY_EXISTS;
        }
    }
    let Ok(local) = local_path(&format!("{path}.uid")) else {
        return Error::ERR_UNAUTHORIZED;
    };
    let text = manager.id_to_text(id).to_string() + "\n";
    match atomic_write(&local, &text) {
        Ok(()) => Error::OK,
        Err(error) => {
            godot_error!("Rust UID save failed for {}: {}", path, error);
            Error::ERR_FILE_CANT_WRITE
        }
    }
}
pub(crate) fn ensure_uid(path: &GString) -> Error {
    if uid(path) >= 0 {
        return Error::OK;
    }
    let id = ResourceUid::singleton().create_id();
    set_uid(path, id)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn writes_replace_complete_content_and_preserve_permissions() {
        let root = std::env::temp_dir().join(format!("rust-source-atomic-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let path = root.join("adapter.rs");
        fs::write(&path, "old").unwrap();
        let permissions = fs::metadata(&path).unwrap().permissions();
        atomic_write(&path, "complete new text 🚀\n").unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "complete new text 🚀\n");
        assert_eq!(fs::metadata(&path).unwrap().permissions(), permissions);
        let mut readonly = permissions.clone();
        readonly.set_readonly(true);
        fs::set_permissions(&path, readonly).unwrap();
        assert!(atomic_write(&path, "bad").is_err());
        fs::set_permissions(&path, permissions).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "complete new text 🚀\n");
        #[cfg(unix)]
        {
            let link = root.join("link.rs");
            std::os::unix::fs::symlink(&path, &link).unwrap();
            assert!(atomic_write(&link, "bad").is_err());
            assert_eq!(fs::read_to_string(&path).unwrap(), "complete new text 🚀\n");
        }
        fs::remove_dir_all(root).unwrap();
    }
}
