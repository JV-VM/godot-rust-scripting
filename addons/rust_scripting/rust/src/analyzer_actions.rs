//! Nonblocking, cancellable editor actions. Only owned Rust/JSON data crosses threads.
use super::{
    Input, Shared, position, requests::RpcError, sync_document, uri, uri_to_project_path,
    write_message,
};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicBool, AtomicU64, Ordering},
};
use std::time::{Duration, Instant};

static NEXT_ACTION: AtomicU64 = AtomicU64::new(1);
const CAPACITY: usize = 16;
const MAX_FILES: usize = 8192;
const MAX_SOURCE_BYTES: usize = 32 * 1024 * 1024;
const DEADLINE: Duration = Duration::from_secs(60);

struct Entry {
    cancelled: Arc<AtomicBool>,
    created: Instant,
    result: Option<Value>,
}

#[derive(Default)]
pub(super) struct Actions {
    entries: HashMap<u64, Entry>,
}
impl Actions {
    pub fn begin(&mut self) -> (u64, Arc<AtomicBool>) {
        if self.entries.len() >= CAPACITY {
            let id = *self
                .entries
                .iter()
                .min_by_key(|(_, e)| e.created)
                .unwrap()
                .0;
            self.cancel(id);
            self.entries.remove(&id);
        }
        let id = NEXT_ACTION.fetch_add(1, Ordering::Relaxed);
        let cancelled = Arc::new(AtomicBool::new(false));
        self.entries.insert(
            id,
            Entry {
                cancelled: cancelled.clone(),
                created: Instant::now(),
                result: None,
            },
        );
        (id, cancelled)
    }
    pub fn cancel(&mut self, id: u64) {
        if let Some(entry) = self.entries.get_mut(&id) {
            entry.cancelled.store(true, Ordering::Release);
            entry.result =
                Some(json!({"status":"cancelled","message":"Request cancelled or superseded"}));
        }
    }
    pub fn finish(&mut self, id: u64, result: Result<Value, RpcError>) {
        let Some(entry) = self.entries.get_mut(&id) else {
            return;
        };
        if entry.cancelled.load(Ordering::Acquire) {
            return;
        }
        entry.result = Some(match result {
            Ok(data) => json!({"status":"ready","data":data}),
            Err(error) => json!({"status":"error","code":error.code,"message":error.message}),
        });
    }
    pub fn poll(&mut self, id: u64) -> Value {
        self.expire();
        let Some(entry) = self.entries.get_mut(&id) else {
            return json!({"status":"cancelled","message":"Request no longer available"});
        };
        if let Some(result) = entry.result.take() {
            self.entries.remove(&id);
            return result;
        }
        json!({"status":"pending"})
    }
    pub fn expire(&mut self) {
        for entry in self.entries.values_mut() {
            if entry.result.is_none() && entry.created.elapsed() >= DEADLINE {
                entry.cancelled.store(true, Ordering::Release);
                entry.result = Some(
                    json!({"status":"error","message":"Rust analysis request timed out; retry or restart rust-analyzer"}),
                );
            }
        }
    }
    pub fn fail_all(&mut self, message: &str) {
        for entry in self.entries.values_mut() {
            if entry.result.is_none() {
                entry.cancelled.store(true, Ordering::Release);
                entry.result = Some(json!({"status":"error","message":message}));
            }
        }
    }
    pub fn len(&self) -> usize {
        self.entries.len()
    }
}

#[derive(Clone)]
pub(super) struct Job {
    pub id: u64,
    pub kind: String,
    pub root: String,
    pub path: String,
    pub source: String,
    pub offset: usize,
    pub argument: String,
    pub buffers: HashMap<String, String>,
    pub cancelled: Arc<AtomicBool>,
}

pub(super) struct Context {
    pub job: Job,
    snapshots: HashMap<String, String>,
    disk_overrides: HashMap<String, String>,
    versions: HashMap<String, i64>,
    temporary: Vec<String>,
}

pub(super) fn safe_path(root: &str, resource: &str) -> Result<PathBuf, RpcError> {
    let relative = resource
        .strip_prefix("res://")
        .ok_or_else(|| RpcError::local("Only project Rust files may be edited"))?;
    let rel = Path::new(relative);
    if !relative.ends_with(".rs")
        || relative.contains('\\')
        || rel.components().any(|c| !matches!(c, Component::Normal(_)))
        || relative.starts_with("addons/rust_scripting/")
    {
        return Err(RpcError::local(
            "Generated/internal or unsafe target rejected",
        ));
    }
    let root = Path::new(root)
        .canonicalize()
        .map_err(|e| RpcError::local(&e.to_string()))?;
    let full = root
        .join(rel)
        .canonicalize()
        .map_err(|e| RpcError::local(&e.to_string()))?;
    if !full.starts_with(&root) {
        return Err(RpcError::local("Target escapes the project"));
    }
    Ok(full)
}

fn snapshot(root: &str, cancelled: &AtomicBool) -> Result<HashMap<String, String>, RpcError> {
    let mut output = HashMap::new();
    let mut stack = vec![PathBuf::from(root)];
    let mut bytes = 0;
    while let Some(dir) = stack.pop() {
        if cancelled.load(Ordering::Acquire) {
            return Err(RpcError::local("Request cancelled"));
        }
        for entry in std::fs::read_dir(dir).map_err(|e| RpcError::local(&e.to_string()))? {
            let entry = entry.map_err(|e| RpcError::local(&e.to_string()))?;
            let path = entry.path();
            let kind = entry
                .file_type()
                .map_err(|e| RpcError::local(&e.to_string()))?;
            let name = entry.file_name();
            let name = name.to_string_lossy();
            if kind.is_symlink() {
                continue;
            }
            if kind.is_dir() {
                if name.starts_with('.')
                    || matches!(
                        name.as_ref(),
                        "target" | "staged" | "export" | "dist" | "build" | "node_modules"
                    )
                    || path == Path::new(root).join("addons/rust_scripting")
                {
                    continue;
                }
                stack.push(path);
                continue;
            }
            if !kind.is_file() || path.extension().is_none_or(|e| e != "rs") {
                continue;
            }
            if entry
                .metadata()
                .map_err(|e| RpcError::local(&e.to_string()))?
                .len()
                > MAX_SOURCE_BYTES as u64
            {
                return Err(RpcError::local("Refactor source file exceeds budget"));
            }
            let text =
                std::fs::read_to_string(&path).map_err(|e| RpcError::local(&e.to_string()))?;
            bytes += text.len();
            if output.len() >= MAX_FILES || bytes > MAX_SOURCE_BYTES {
                return Err(RpcError::local(
                    "Refactor snapshot exceeds 8192 files / 32 MiB; narrow the workspace",
                ));
            }
            let relative = path
                .strip_prefix(root)
                .map_err(|e| RpcError::local(&e.to_string()))?
                .to_string_lossy()
                .replace('\\', "/");
            output.insert(format!("res://{relative}"), text);
        }
    }
    Ok(output)
}

impl Context {
    /// Runs on the LSP worker. Refactors open a consistent snapshot before the RPC.
    pub fn prepare(job: Job, input: &Input, shared: &Arc<Mutex<Shared>>) -> Result<Self, RpcError> {
        let mut snapshots = if matches!(job.kind.as_str(), "rename" | "code_actions") {
            snapshot(&job.root, &job.cancelled)?
        } else {
            HashMap::new()
        };
        if job.kind == "format" {
            snapshots.insert(job.path.clone(), job.source.clone());
        }
        let mapping = super::script_mapping(&job.root);
        let embedded = super::embedded_sources(&job.root);
        // Embedded author buffers are logical Rust documents, not container
        // bytes. Include closed saved inline units for cross-file navigation.
        for (path, source) in &embedded {
            if super::embedded_path(path) && mapping.contains_key(path) {
                snapshots.insert(path.clone(), source.clone());
            }
        }
        // Analyze original marked text in every mirror, never the debug-rewritten
        // on-disk columns. This also maps navigation into a closed adapter exactly.
        if !matches!(job.kind.as_str(), "rename" | "code_actions" | "format") {
            let mut targets = std::collections::HashSet::new();
            for (path, target) in &mapping {
                if !targets.insert(target) {
                    return Err(RpcError::local("Ambiguous generated script mapping"));
                }
                if snapshots.contains_key(path) {
                    continue;
                }
                if let Ok(full) = safe_path(&job.root, path) {
                    let text = std::fs::read_to_string(full)
                        .map_err(|e| RpcError::local(&e.to_string()))?;
                    snapshots.insert(path.clone(), text);
                }
            }
        }
        let mut disk_overrides = HashMap::new();
        for (path, text) in &job.buffers {
            if safe_path(&job.root, path).is_ok()
                || (super::embedded_path(path)
                    && mapping.contains_key(path)
                    && embedded.contains_key(path))
            {
                if let Some(old) = snapshots.insert(path.clone(), text.clone()) {
                    if old != *text {
                        disk_overrides.insert(path.clone(), old);
                    }
                }
            }
        }
        if snapshots.len() > MAX_FILES
            || snapshots.values().map(String::len).sum::<usize>() > MAX_SOURCE_BYTES
        {
            return Err(RpcError::local(
                "Analysis snapshot exceeds file/source budget",
            ));
        }
        let mut context = Self {
            job,
            snapshots,
            disk_overrides,
            versions: HashMap::new(),
            temporary: Vec::new(),
        };
        let result = (|| -> Result<(), RpcError> {
            for path in context.job.buffers.keys() {
                if let Some(target) = uri(&context.job.root, path) {
                    shared.lock().unwrap().pinned_documents.insert(target);
                }
            }
            for (path, source) in &context.snapshots {
                if context.job.cancelled.load(Ordering::Acquire) {
                    return Err(RpcError::local("Request cancelled"));
                }
                let target = uri(&context.job.root, path)
                    .ok_or_else(|| RpcError::local("Unmapped project source"))?;
                if !shared.lock().unwrap().pinned_documents.contains(&target) {
                    context.temporary.push(target.clone());
                }
                sync_document(input, shared, &target, source)
                    .map_err(|e| RpcError::local(&e.to_string()))?;
                if let Some(version) = shared.lock().unwrap().versions.get(&target) {
                    context.versions.insert(target, *version);
                }
            }
            let target = uri(&context.job.root, &context.job.path)
                .ok_or_else(|| RpcError::local("Unmapped request source"))?;
            sync_document(input, shared, &target, &context.job.source)
                .map_err(|e| RpcError::local(&e.to_string()))?;
            context.versions = shared.lock().unwrap().versions.clone();
            Ok(())
        })();
        if let Err(error) = result {
            context.close_temporary(input, shared);
            return Err(error);
        }
        Ok(context)
    }
    pub fn method(&self) -> &'static str {
        match self.job.kind.as_str() {
            "definition" => "textDocument/definition",
            "hover" => "textDocument/hover",
            "references" => "textDocument/references",
            "rename" => "textDocument/rename",
            "format" => "textDocument/formatting",
            _ => "textDocument/codeAction",
        }
    }
    pub fn params(&self) -> Value {
        let target = uri(&self.job.root, &self.job.path).unwrap();
        let point = position(&self.job.source, self.job.offset);
        match self.job.kind.as_str() {
            "rename" => {
                json!({"textDocument":{"uri":target},"position":point,"newName":self.job.argument})
            }
            "references" => {
                json!({"textDocument":{"uri":target},"position":point,"context":{"includeDeclaration":true}})
            }
            "code_actions" => {
                json!({"textDocument":{"uri":target},"range":{"start":point,"end":point},"context":{"diagnostics":[],"only":["quickfix","refactor"]}})
            }
            "format" => {
                json!({"textDocument":{"uri":target},"options":{"tabSize":4,"insertSpaces":true}})
            }
            _ => json!({"textDocument":{"uri":target},"position":point}),
        }
    }
    pub fn close_temporary(&self, input: &Input, shared: &Arc<Mutex<Shared>>) {
        for target in &self.temporary {
            let mut state = shared.lock().unwrap();
            if state.pinned_documents.contains(target)
                || state.versions.get(target) != self.versions.get(target)
            {
                continue;
            }
            state.sources.remove(target);
            state.versions.remove(target);
            state.diagnostics.remove(target);
            state.semantic.remove(target);
            drop(state);
            let _ = write_message(
                input,
                &json!({"jsonrpc":"2.0","method":"textDocument/didClose","params":{"textDocument":{"uri":target}}}),
            );
        }
    }
    pub fn convert(&self, raw: &Value) -> Result<Value, RpcError> {
        let mut result = match self.job.kind.as_str() {
            "hover" => json!({"text":hover_text(&raw["contents"])}),
            "definition" | "references" => {
                let items = raw.as_array().cloned().unwrap_or_else(|| {
                    if raw.is_null() {
                        vec![]
                    } else {
                        vec![raw.clone()]
                    }
                });
                let locations: Vec<_> = items
                    .iter()
                    .filter_map(|v| self.location(v))
                    .take(2048)
                    .collect();
                json!({"locations":locations})
            }
            "rename" => json!({"edits":self.edits(raw)?}),
            "format" => {
                let target = uri(&self.job.root, &self.job.path).unwrap();
                json!({"edits":self.edits(&json!({"changes":{target:raw}}))?})
            }
            "code_actions" => {
                let mut actions = Vec::new();
                for a in raw.as_array().into_iter().flatten().take(40) {
                    let Some(title) = a["title"].as_str() else {
                        continue;
                    };
                    if a.get("edit").is_none() {
                        actions.push(json!({"title":title,"edits":[],"disabled_reason":"Action requires an unsupported command/resource operation"}));
                        continue;
                    }
                    match self.edits(&a["edit"]) {
                        Ok(edits) => actions.push(json!({"title":title,"edits":edits})),
                        Err(e) => actions
                            .push(json!({"title":title,"edits":[],"disabled_reason":e.message})),
                    }
                }
                json!({"actions":actions})
            }
            _ => return Err(RpcError::local("Unsupported analysis action")),
        };
        let mut expected = serde_json::Map::new();
        let mut expected_disk = serde_json::Map::new();
        let mut bytes = 0;
        let mut include = |edits: &Value| -> Result<(), RpcError> {
            for edit in edits.as_array().into_iter().flatten() {
                let path = edit["path"]
                    .as_str()
                    .ok_or_else(|| RpcError::local("Edit path missing"))?;
                for path in std::iter::once(path).chain(edit["old_path"].as_str()) {
                    if !expected.contains_key(path) {
                        let source = self.snapshots.get(path);
                        bytes += source.map_or(0, String::len);
                        if bytes > 2 * 1024 * 1024 {
                            return Err(RpcError::local(
                                "Edit preview source budget exceeds 2 MiB",
                            ));
                        }
                        expected.insert(path.into(), json!(source));
                        expected_disk
                            .insert(path.into(), json!(self.disk_overrides.get(path).or(source)));
                    }
                }
            }
            Ok(())
        };
        include(&result["edits"])?;
        for action in result["actions"].as_array().into_iter().flatten() {
            include(&action["edits"])?;
        }
        if !expected.is_empty() {
            result["expected_sources"] = Value::Object(expected);
            result["expected_disk"] = Value::Object(expected_disk);
        }
        if result.to_string().len() > 4 * 1024 * 1024 {
            return Err(RpcError::local(
                "Action result exceeds 4 MiB; narrow the operation",
            ));
        }
        Ok(result)
    }
    fn location(&self, v: &Value) -> Option<Value> {
        let target = v.get("targetUri").or_else(|| v.get("uri"))?.as_str()?;
        let range = v.get("targetSelectionRange").or_else(|| v.get("range"))?;
        Some(
            json!({"path":uri_to_project_path(&self.job.root,target)?,"line":range["start"]["line"].as_i64()?,"column":range["start"]["character"].as_i64()?}),
        )
    }
    fn edits(&self, v: &Value) -> Result<Vec<Value>, RpcError> {
        if v.get("changes").is_some() && v.get("documentChanges").is_some() {
            return Err(RpcError::local(
                "Workspace edit must use either changes or documentChanges",
            ));
        }
        let mut output = Vec::new();
        let mut available = self
            .snapshots
            .keys()
            .cloned()
            .collect::<std::collections::HashSet<_>>();
        if let Some(changes) = v["changes"].as_object() {
            for (target, items) in changes {
                self.collect(target, items, None, &mut output, false)?;
            }
        }
        if let Some(changes) = v["documentChanges"].as_array() {
            for (document, change) in changes.iter().enumerate() {
                if let Some(kind) = change["kind"].as_str() {
                    if output.len() >= 2048 {
                        return Err(RpcError::local("Workspace edit budget exceeded"));
                    }
                    if !matches!(kind, "create" | "rename" | "delete")
                        || change["options"]["overwrite"] == true
                        || change["options"]["recursive"] == true
                    {
                        return Err(RpcError::local(
                            "Unsupported/destructive resource operation",
                        ));
                    }
                    let uri = if kind == "rename" {
                        &change["newUri"]
                    } else {
                        &change["uri"]
                    };
                    let path = self.resource_path(uri)?;
                    let options = change.get("options").cloned().unwrap_or(json!({}));
                    let mut item = json!({"kind":kind,"path":path,"options":options});
                    if kind == "rename" {
                        let old = self.resource_path(&change["oldUri"])?;
                        self.removable_source(&old)?;
                        if !available.contains(&old) {
                            return Err(RpcError::local(
                                "Rename source was absent in the analysis snapshot",
                            ));
                        }
                        if available.contains(&path) {
                            if options["ignoreIfExists"] != true {
                                return Err(RpcError::local("Rename destination already exists"));
                            }
                        } else {
                            available.remove(&old);
                            available.insert(path.clone());
                        }
                        item["old_path"] = json!(old);
                    } else if kind == "create" {
                        if available.contains(&path) && options["ignoreIfExists"] != true {
                            return Err(RpcError::local("Create destination already exists"));
                        }
                        available.insert(path.clone());
                    } else {
                        self.removable_source(&path)?;
                        if !available.remove(&path) && options["ignoreIfNotExists"] != true {
                            return Err(RpcError::local(
                                "Delete source was absent in the analysis snapshot",
                            ));
                        }
                    }
                    output.push(item);
                    continue;
                }
                let target = change["textDocument"]["uri"]
                    .as_str()
                    .ok_or_else(|| RpcError::local("Malformed document edit"))?;
                let path = uri_to_project_path(&self.job.root, target)
                    .ok_or_else(|| RpcError::local("Edit outside project rejected"))?;
                if !available.contains(&path) {
                    return Err(RpcError::local(
                        "Edit target absent after resource operations",
                    ));
                }
                let first = output.len();
                self.collect(
                    target,
                    &change["edits"],
                    change["textDocument"]["version"].as_i64(),
                    &mut output,
                    true,
                )?;
                for edit in &mut output[first..] {
                    edit["document"] = json!(document);
                }
            }
        }
        if v.get("changes").is_none() && v.get("documentChanges").is_none() {
            return Err(RpcError::local("No editable workspace changes"));
        }
        Ok(output)
    }
    fn resource_path(&self, uri: &Value) -> Result<String, RpcError> {
        let path = uri
            .as_str()
            .and_then(|v| uri_to_project_path(&self.job.root, v))
            .ok_or_else(|| RpcError::local("Resource target outside project"))?;
        resource_path(&self.job.root, &path)?;
        Ok(path)
    }
    fn removable_source(&self, path: &str) -> Result<(), RpcError> {
        if self.snapshots.get(path).is_some_and(|s| {
            s.lines()
                .next()
                .is_some_and(|l| l.trim() == "// godot-rust-script")
        }) {
            return Err(RpcError::local(
                "Move/remove attached Rust scripts through Godot FileSystem to preserve scene dependencies",
            ));
        }
        let full = resource_path(&self.job.root, path)?;
        if PathBuf::from(format!("{}.uid", full.display())).exists() {
            return Err(RpcError::local(
                "Move/remove UID-bearing files through Godot FileSystem",
            ));
        }
        Ok(())
    }
    /// Version this request synced for a project path. The server may spell the
    /// same file's URI differently (Windows drive letter case, percent-encoding),
    /// so compare decoded project paths, never URI text.
    fn synced_version(&self, path: &str) -> Option<i64> {
        self.versions
            .iter()
            .find(|(uri, _)| uri_to_project_path(&self.job.root, uri).as_deref() == Some(path))
            .map(|(_, version)| *version)
    }
    fn collect(
        &self,
        target: &str,
        items: &Value,
        version: Option<i64>,
        out: &mut Vec<Value>,
        allow_new: bool,
    ) -> Result<(), RpcError> {
        let path = uri_to_project_path(&self.job.root, target)
            .ok_or_else(|| RpcError::local("Edit outside project rejected"))?;
        if super::embedded_path(&path) {
            if !super::script_mapping(&self.job.root).contains_key(&path) {
                return Err(RpcError::local("Unmapped embedded Rust target"));
            }
        } else {
            resource_path(&self.job.root, &path)?;
        }
        if version.is_some() && version != self.synced_version(&path) {
            return Err(RpcError::local("Server edit version is stale"));
        }
        if !allow_new && !self.snapshots.contains_key(&path) {
            return Err(RpcError::local("Edit has no pre-request source snapshot"));
        }
        let items = items
            .as_array()
            .ok_or_else(|| RpcError::local("Malformed text edit list"))?;
        for edit in items {
            let start = &edit["range"]["start"];
            let end = &edit["range"]["end"];
            let (Some(line), Some(column), Some(end_line), Some(end_column), Some(text)) = (
                start["line"].as_i64(),
                start["character"].as_i64(),
                end["line"].as_i64(),
                end["character"].as_i64(),
                edit["newText"].as_str(),
            ) else {
                return Err(RpcError::local("Malformed text edit"));
            };
            if line < 0
                || column < 0
                || end_line < line
                || end_column < 0
                || (line == end_line && end_column < column)
                || out.len() >= 2048
            {
                return Err(RpcError::local(
                    "Invalid edit range or edit budget exceeded",
                ));
            }
            out.push(json!({"path":path,"line":line,"column":column,"end_line":end_line,"end_column":end_column,"new_text":text}));
        }
        Ok(())
    }
}

fn resource_path(root: &str, resource: &str) -> Result<PathBuf, RpcError> {
    let relative = resource
        .strip_prefix("res://")
        .ok_or_else(|| RpcError::local("Only project Rust resources are editable"))?;
    if !relative.ends_with(".rs")
        || relative.contains('\\')
        || relative.starts_with("addons/rust_scripting/")
    {
        return Err(RpcError::local("Unsafe/internal Rust resource target"));
    }
    let root = Path::new(root)
        .canonicalize()
        .map_err(|e| RpcError::local(&e.to_string()))?;
    let mut full = root.clone();
    for part in relative.split('/') {
        if part.is_empty()
            || part.starts_with('.')
            || matches!(
                part,
                "target" | "staged" | "export" | "dist" | "build" | "node_modules"
            )
        {
            return Err(RpcError::local("Unsafe/generated Rust resource target"));
        }
        full.push(part);
        if full
            .symlink_metadata()
            .is_ok_and(|m| m.file_type().is_symlink())
        {
            return Err(RpcError::local("Symlink Rust resource target"));
        }
    }
    if !full.parent().is_some_and(Path::is_dir) {
        return Err(RpcError::local(
            "Create the destination directory before the refactor",
        ));
    }
    if full.exists() && !full.is_file() {
        return Err(RpcError::local("Resource target is not a file"));
    }
    Ok(full)
}

pub(super) fn offset_at(source: &str, line: i32, column: i32) -> Option<usize> {
    if line < 0 || column < 0 {
        return None;
    }
    let mut start = 0;
    for (row, text) in source.split('\n').enumerate() {
        if row as i32 == line {
            let text = text.strip_suffix('\r').unwrap_or(text);
            let mut units = 0;
            for (index, ch) in text.char_indices() {
                if units == column {
                    return Some(start + index);
                }
                units += ch.len_utf16() as i32;
                if units > column {
                    return None;
                }
            }
            return (units == column).then_some(start + text.len());
        }
        start += text.len() + 1;
    }
    None
}

fn hover_text(v: &Value) -> String {
    if let Some(text) = v.as_str() {
        return text.into();
    }
    if let Some(text) = v["value"].as_str() {
        return text.into();
    }
    v.as_array()
        .map(|items| {
            items
                .iter()
                .map(hover_text)
                .collect::<Vec<_>>()
                .join("\n\n")
        })
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn cancellation_and_capacity_drop_late_results() {
        let mut hub = Actions::default();
        let (id, cancel) = hub.begin();
        hub.cancel(id);
        hub.finish(id, Ok(json!("late")));
        assert_eq!(hub.poll(id)["status"], "cancelled");
        assert!(cancel.load(Ordering::Acquire));
        let (old, flag) = hub.begin();
        for _ in 0..CAPACITY {
            hub.begin();
        }
        assert!(flag.load(Ordering::Acquire));
        assert_eq!(hub.len(), CAPACITY);
        assert_eq!(hub.poll(old)["status"], "cancelled");
    }
    #[test]
    fn disconnected_actions_are_terminal() {
        let mut hub = Actions::default();
        let (id, _) = hub.begin();
        hub.fail_all("disconnected");
        assert_eq!(hub.poll(id)["status"], "error");
        assert_eq!(hub.poll(id)["status"], "cancelled");
    }
    #[test]
    fn utf16_offsets_preserve_crlf_and_reject_half_surrogates() {
        assert_eq!(offset_at("a🚀b\r\nc", 0, 1), Some(1));
        assert_eq!(offset_at("a🚀b\r\nc", 0, 2), None);
        assert_eq!(offset_at("a🚀b\r\nc", 0, 3), Some(5));
        assert_eq!(offset_at("a🚀b\r\nc", 1, 1), Some(9));
        assert_eq!(offset_at("x\n", 1, 0), Some(2));
        assert_eq!(offset_at("x", 0, 2), None);
    }
    #[test]
    fn workspace_edits_require_snapshot_and_matching_version() {
        let root = std::env::temp_dir().join(format!(
            "rust-action-probe-{}-{}",
            std::process::id(),
            NEXT_ACTION.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir_all(&root).unwrap();
        std::fs::write(root.join("a.rs"), "fn a(){}\n").unwrap();
        let root_string = root.to_string_lossy().into_owned();
        let target = super::super::file_uri(&root.join("a.rs"));
        let job = Job {
            id: 1,
            kind: "rename".into(),
            root: root_string,
            path: "res://a.rs".into(),
            source: "fn a(){}\n".into(),
            offset: 3,
            argument: "b".into(),
            buffers: HashMap::new(),
            cancelled: Arc::new(AtomicBool::new(false)),
        };
        let context = Context {
            job,
            snapshots: HashMap::from([("res://a.rs".into(), "fn a(){}\n".into())]),
            disk_overrides: HashMap::new(),
            versions: HashMap::from([(target.clone(), 5)]),
            temporary: vec![],
        };
        let edit = json!({"range":{"start":{"line":0,"character":3},"end":{"line":0,"character":4}},"newText":"b"});
        assert!(context.edits(&json!({"documentChanges":[{"textDocument":{"uri":target,"version":4},"edits":[edit]}]})).is_err());
        assert!(context.edits(&json!({"documentChanges":[{"kind":"rename","oldUri":target,"newUri":"file:///outside.rs"}]})).is_err());
        let result=context.convert(&json!({"documentChanges":[{"textDocument":{"uri":target,"version":5},"edits":[edit]}]})).unwrap();
        // The server may encode the same file's URI differently than the request did.
        let respelled = target.replacen("a.rs", "%61.rs", 1);
        assert_ne!(respelled, target);
        assert!(context.convert(&json!({"documentChanges":[{"textDocument":{"uri":respelled,"version":5},"edits":[edit]}]})).is_ok());
        assert!(context.edits(&json!({"documentChanges":[{"textDocument":{"uri":respelled,"version":4},"edits":[edit]}]})).is_err());
        assert_eq!(result["expected_sources"]["res://a.rs"], "fn a(){}\n");
        assert_eq!(result["edits"][0]["new_text"], "b");
        let created = super::super::file_uri(&root.join("created.rs"));
        let moved = super::super::file_uri(&root.join("moved.rs"));
        let insert = json!({"range":{"start":{"line":0,"character":0},"end":{"line":0,"character":0}},"newText":"pub fn created() {}"});
        let result = context
            .convert(&json!({"documentChanges":[{"kind":"create","uri":created},
            {"textDocument":{"uri":created,"version":null},"edits":[insert]},
            {"kind":"rename","oldUri":created,"newUri":moved},
            {"kind":"delete","uri":target}]}))
            .unwrap();
        assert_eq!(result["edits"].as_array().unwrap().len(), 4);
        assert!(result["expected_sources"]["res://created.rs"].is_null());
        assert_eq!(result["expected_disk"]["res://a.rs"], "fn a(){}\n");
        assert!(context.edits(&json!({"documentChanges":[{"kind":"create","uri":created,"options":{"overwrite":true}}]})).is_err());
        std::fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn rejects_traversal_and_internal_edits() {
        for path in [
            "res://../outside.rs",
            "res://addons/rust_scripting/rust/src/lib.rs",
            "res://a/../../outside.rs",
            "/tmp/a.rs",
        ] {
            assert!(safe_path("/tmp", path).is_err());
        }
    }
}
