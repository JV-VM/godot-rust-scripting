//! Small persistent LSP client used only by the Godot editor.
use std::collections::HashMap;
use std::env;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

// Godot does not inherit Rust executable startup's SIGPIPE disposition.
// UnixStream writes suppress SIGPIPE per call, without altering host signals.
type Input = Arc<Mutex<Box<dyn Write + Send>>>;
use std::sync::{Arc, Mutex, OnceLock, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use std::sync::atomic::{AtomicBool, Ordering};
#[path = "analyzer_actions.rs"]
mod actions;
#[path = "analyzer_requests.rs"]
mod requests;
use requests::{Completions, Purpose, Requests, RpcError};

#[derive(Clone)]
pub struct Diagnostic {
    pub line: i32,
    pub column: i32,
    pub message: String,
    pub severity: i32,
}

pub struct Completion {
    pub label: String,
    pub insert: String,
    pub kind: i32,
    pub detail: String,
}

#[derive(Clone)]
#[cfg(test)]
pub struct Location {
    pub path: String,
    pub line: i32,
    pub column: i32,
}

#[cfg(test)]
pub struct TextEdit {
    pub location: Location,
    pub end_line: i32,
    pub end_column: i32,
    pub new_text: String,
}

#[cfg(test)]
pub struct CodeAction {
    pub title: String,
    pub edits: Vec<TextEdit>,
}

#[derive(Clone)]
pub struct SemanticToken {
    pub line: i32,
    pub column: i32,
    pub length: i32,
    pub kind: String,
}

struct PublishedTokens {
    version: i64,
    items: Vec<SemanticToken>,
}

struct Published {
    version: i64,
    items: Vec<Diagnostic>,
}

#[derive(Default)]
struct Shared {
    status: String,
    versions: HashMap<String, i64>,
    sources: HashMap<String, String>,
    diagnostics: HashMap<String, Published>,
    last_pull: HashMap<String, Instant>,
    semantic: HashMap<String, PublishedTokens>,
    last_semantic_pull: HashMap<String, Instant>,
    semantic_legend: Vec<String>,
    completions: Completions,
    last_error: Option<RpcError>,
    workspace_ready: bool,
    pid: u32,
    actions: actions::Actions,
    pinned_documents: std::collections::HashSet<String>,
    compat_actions: HashMap<String, (u64, Option<Value>)>,
    retry_actions: std::collections::VecDeque<(Instant, actions::Job)>,
    pending_buffers: Option<HashMap<String, String>>,
}

enum Request {
    Sync {
        uri: String,
        source: String,
    },
    Pull {
        uri: String,
    },
    Semantic {
        uri: String,
    },
    Call {
        method: &'static str,
        params: Value,
        reply: mpsc::Sender<Result<Value, RpcError>>,
        cancelled: Arc<AtomicBool>,
    },
    Complete {
        uri: String,
        cache_key: String,
        source: String,
        offset: usize,
        generation: u64,
        method: &'static str,
    },
    Action(actions::Job),
    OpenBuffers(HashMap<String, String>),
    Stop,
}

struct Client {
    root: String,
    sender: mpsc::SyncSender<Request>,
    shared: Arc<Mutex<Shared>>,
    worker: thread::JoinHandle<()>,
    pending: Arc<Mutex<Requests>>,
    stopping: Arc<AtomicBool>,
}

static CLIENT: OnceLock<Mutex<Option<Client>>> = OnceLock::new();
static RETIRED: OnceLock<Mutex<Vec<Client>>> = OnceLock::new();

fn slot() -> &'static Mutex<Option<Client>> {
    CLIENT.get_or_init(|| Mutex::new(None))
}

fn sender(root: &str) -> Option<(mpsc::SyncSender<Request>, Arc<Mutex<Shared>>)> {
    reap_finished();
    let mut current = slot().lock().ok()?;
    if current.as_ref().is_some_and(|client| client.root != root) {
        if let Some(client) = current.take() {
            retire(client);
        }
    }
    if current.is_none() {
        if RETIRED.get_or_init(Default::default).lock().unwrap().len() >= 8 {
            return None;
        }
        let shared = Arc::new(Mutex::new(Shared {
            status: "Starting rust-analyzer…".into(),
            ..Shared::default()
        }));
        let (tx, rx) = mpsc::sync_channel(128);
        let root_owned = root.to_owned();
        let state = shared.clone();
        let pending = Arc::new(Mutex::new(Requests::default()));
        let requests = pending.clone();
        let stopping = Arc::new(AtomicBool::new(false));
        let stop_worker = stopping.clone();
        let worker = thread::spawn(move || {
            run(&root_owned, rx, state.clone(), requests, stop_worker);
            let mut state = state.lock().unwrap();
            let message = state.status.clone();
            state.actions.fail_all(&message);
        });
        *current = Some(Client {
            root: root.into(),
            sender: tx,
            shared,
            worker,
            pending,
            stopping,
        });
    }
    current
        .as_ref()
        .map(|client| (client.sender.clone(), client.shared.clone()))
}

/// Editor-only observability for qualification and support diagnostics.
pub fn metrics() -> Value {
    let current = slot().lock().unwrap();
    let Some(client) = current.as_ref() else {
        return json!({"started":false});
    };
    let state = client.shared.lock().unwrap();
    let pending = client.pending.lock().unwrap();
    json!({"started":true,"status":state.status,"pid":state.pid,
        "workspace_ready":state.workspace_ready,"documents":state.sources.len(),
        "completion_contexts":state.completions.len(),"completion_capacity":requests::MAX_CONTEXTS,
        "requests":pending.metrics(),"actions":state.actions.len()})
}

pub fn status() -> String {
    slot()
        .lock()
        .ok()
        .and_then(|client| client.as_ref().map(|client| client.shared.clone()))
        .and_then(|shared| {
            shared.lock().ok().map(|state| match &state.last_error {
                Some(error) => format!(
                    "{} — last LSP error {}: {}",
                    state.status, error.code, error.message
                ),
                None => state.status.clone(),
            })
        })
        .unwrap_or_else(|| "rust-analyzer has not started".into())
}

fn retire(client: Client) {
    client.stopping.store(true, Ordering::Release);
    client
        .shared
        .lock()
        .unwrap()
        .actions
        .fail_all("rust-analyzer restarting");
    let _ = client.sender.try_send(Request::Stop);
    RETIRED
        .get_or_init(Default::default)
        .lock()
        .unwrap()
        .push(client);
}

pub fn reap_finished() {
    let Some(retired) = RETIRED.get() else { return };
    let mut retired = retired.lock().unwrap();
    let mut index = 0;
    while index < retired.len() {
        if retired[index].worker.is_finished() {
            let client = retired.swap_remove(index);
            let _ = client.worker.join();
        } else {
            index += 1;
        }
    }
}

/// UI restart is nonblocking. Teardown joins every retired worker before unload.
pub fn restart() {
    if let Some(client) = slot().lock().unwrap().take() {
        retire(client);
    }
    reap_finished();
}

pub fn stop() {
    restart();
    let retired = std::mem::take(&mut *RETIRED.get_or_init(Default::default).lock().unwrap());
    for client in retired {
        let _ = client.worker.join();
    }
}

fn uri(root: &str, path: &str) -> Option<String> {
    let mapping = script_mapping(root);
    // Newly created node scripts have no generated Cargo mirror until the first
    // build. Analyze their original file as standalone Rust in the meantime.
    let mapped = mapping
        .get(path)
        .map(String::as_str)
        .filter(|candidate| {
            candidate
                .strip_prefix("res://")
                .is_some_and(|relative| Path::new(root).join(relative).is_file())
        })
        .unwrap_or(path);
    if embedded_path(path) && mapped == path {
        return None;
    }
    let relative = mapped.strip_prefix("res://")?;
    let absolute = Path::new(root).join(relative);
    Some(file_uri(&absolute))
}

// Original Rust text, separate from debug-instrumented Cargo mirrors and binary
// scene bytes. Produced only by the build's non-executing source readers.
fn embedded_sources(root: &str) -> HashMap<String, String> {
    let path = Path::new(root).join(".godot/rust_scripting/embedded_sources.json");
    if fs::metadata(&path).is_ok_and(|m| m.len() <= 32 * 1024 * 1024) {
        fs::read_to_string(path)
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default()
    } else {
        HashMap::new()
    }
}
fn embedded_path(path: &str) -> bool {
    let (container, id) = path
        .split_once("::")
        .map_or((path, None), |(file, id)| (file, Some(id)));
    path.starts_with("res://")
        && !path.contains('\\')
        && !container.starts_with("res://addons/rust_scripting/")
        && container.strip_prefix("res://").is_some_and(|rel| {
            Path::new(rel)
                .components()
                .all(|p| matches!(p, std::path::Component::Normal(_)))
        })
        && [".tscn", ".tres", ".scn", ".res"]
            .iter()
            .any(|ext| container.ends_with(ext))
        && id.is_none_or(|id| !id.is_empty() && !id.contains(['/', '\\', ':']))
}
fn script_mapping(root: &str) -> HashMap<String, String> {
    fs::read_to_string(Path::new(root).join("addons/rust_scripting/rust/script_map.json"))
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

/// False means the editor must retry this buffer on the next refresh.
pub fn sync(root: &str, path: &str, source: &str) -> bool {
    let Some(uri) = uri(root, path) else {
        return false;
    };
    let Some((sender, shared)) = sender(root) else {
        return false;
    };
    let mut state = shared.lock().unwrap();
    state.pinned_documents.insert(uri.clone());
    state.completions.invalidate_source(&uri, source);
    state
        .completions
        .invalidate_source(&cache_key(&uri, "textDocument/signatureHelp"), source);
    drop(state);
    sender
        .try_send(Request::Sync {
            uri,
            source: source.into(),
        })
        .is_ok()
}

pub fn action_offset(source: &str, line: i32, column: i32) -> Option<usize> {
    actions::offset_at(source, line, column)
}

/// Submit an editor action without waiting for the server, analysis or disk snapshot.
pub fn request_action(
    root: &str,
    kind: &str,
    path: &str,
    code: &str,
    argument: &str,
    buffers: &str,
) -> u64 {
    if !matches!(
        kind,
        "definition" | "hover" | "references" | "rename" | "code_actions" | "format"
    ) || code.len() > 4 * 1024 * 1024
        || buffers.len() > 8 * 1024 * 1024
    {
        return 0;
    }
    let Some((sender, shared)) = sender(root) else {
        return 0;
    };
    let (source, offset) = cursor_source(code);
    let Ok(buffers) = serde_json::from_str::<HashMap<String, String>>(buffers) else {
        return 0;
    };
    let (id, cancelled) = shared.lock().unwrap().actions.begin();
    if kind == "rename" && syn::parse_str::<syn::Ident>(argument).is_err() {
        shared.lock().unwrap().actions.finish(
            id,
            Err(RpcError::local(
                "Rename requires a valid Rust identifier (raw identifiers are supported)",
            )),
        );
        return id;
    }
    let job = actions::Job {
        id,
        kind: kind.into(),
        root: root.into(),
        path: path.into(),
        source,
        offset,
        argument: argument.into(),
        buffers,
        cancelled,
    };
    if sender.try_send(Request::Action(job)).is_err() {
        shared
            .lock()
            .unwrap()
            .actions
            .finish(id, Err(RpcError::local("Analysis queue is full; retry")));
    }
    id
}

pub fn poll_action(id: u64) -> Value {
    let current = slot().lock().unwrap();
    current
        .as_ref()
        .map(|c| c.shared.lock().unwrap().actions.poll(id))
        .unwrap_or_else(|| json!({"status":"error","message":"rust-analyzer is not connected"}))
}

pub fn cancel_action(id: u64) {
    if let Some(client) = slot().lock().unwrap().as_ref() {
        client.shared.lock().unwrap().actions.cancel(id);
    }
}

/// Compatibility hooks are now cached/nonblocking; new consumers use ticket/poll.
pub fn cached_action(
    root: &str,
    kind: &str,
    path: &str,
    code: &str,
    argument: &str,
) -> Option<Value> {
    let key = format!("{kind}\0{path}\0{code}\0{argument}");
    let (_, shared) = sender(root)?;
    let existing = shared.lock().unwrap().compat_actions.get(&key).cloned();
    if let Some((id, value)) = existing {
        if value.is_some() {
            return value;
        }
        let result = shared.lock().unwrap().actions.poll(id);
        if result["status"] == "ready" {
            let data = result["data"].clone();
            let mut state = shared.lock().unwrap();
            let empty = data["text"].as_str().is_none_or(str::is_empty)
                && ["locations", "edits", "actions"]
                    .iter()
                    .all(|k| data[*k].as_array().is_none_or(Vec::is_empty));
            if empty && !state.workspace_ready {
                state.compat_actions.remove(&key);
                return None;
            }
            state.compat_actions.insert(key, (id, Some(data.clone())));
            return Some(data);
        }
        if result["status"] != "pending" {
            shared.lock().unwrap().compat_actions.remove(&key);
        }
        return None;
    }
    let (source, _) = cursor_source(code);
    let buffers = json!({path:source}).to_string();
    let id = request_action(root, kind, path, code, argument, &buffers);
    if id == 0 {
        return None;
    }
    let mut state = shared.lock().unwrap();
    if state.compat_actions.len() >= 16 {
        let old = state.compat_actions.keys().next().cloned().unwrap();
        if let Some((ticket, _)) = state.compat_actions.remove(&old) {
            state.actions.cancel(ticket);
        }
    }
    state.compat_actions.insert(key, (id, None));
    None
}

pub fn open_buffers(root: &str, buffers: &str) {
    if buffers.len() > 8 * 1024 * 1024 {
        return;
    }
    let Ok(values) = serde_json::from_str::<HashMap<String, String>>(buffers) else {
        return;
    };
    // An empty snapshot can close documents on an existing client. During
    // startup or command-line export it has no documents to send at all.
    let shared = if values.is_empty() {
        slot()
            .lock()
            .unwrap()
            .as_ref()
            .filter(|client| client.root == root)
            .map(|client| client.shared.clone())
    } else {
        sender(root).map(|(_, shared)| shared)
    };
    if let Some(shared) = shared {
        shared.lock().unwrap().pending_buffers = Some(values);
    }
}

#[cfg(test)]
fn call(root: &str, method: &'static str, params: Value) -> Option<Value> {
    let (sender, _) = sender(root)?;
    let (reply, result) = mpsc::channel();
    let cancelled = Arc::new(AtomicBool::new(false));
    sender
        .try_send(Request::Call {
            method,
            params,
            reply,
            cancelled: cancelled.clone(),
        })
        .ok()?;
    let response = result.recv_timeout(Duration::from_millis(650));
    cancelled.store(true, Ordering::Release);
    response.ok()?.ok()
}

/// Queue once and return immediately. A reply may arrive during slow indexing;
/// retain it for the same source/caret instead of abandoning it after 650ms.
pub fn completion(root: &str, path: &str, code: &str) -> Vec<Completion> {
    let Some(value) = queue_completion(root, path, code, "textDocument/completion") else {
        return Vec::new();
    };
    let items = value.as_array().or_else(|| value.get("items")?.as_array());
    items
        .into_iter()
        .flatten()
        .filter_map(parse_completion)
        .take(200)
        .collect()
}

fn cache_key(uri: &str, method: &str) -> String {
    if method == "textDocument/signatureHelp" {
        format!("signature:{uri}")
    } else {
        uri.into()
    }
}

fn queue_completion(root: &str, path: &str, code: &str, method: &'static str) -> Option<Value> {
    let uri = uri(root, path)?;
    let key = cache_key(&uri, method);
    let (source, offset) = cursor_source(code);
    let (sender, shared) = sender(root)?;
    let (value, generation) =
        shared
            .lock()
            .unwrap()
            .completions
            .request(&key, &source, offset, Instant::now());
    if let Some(generation) = generation {
        if sender
            .try_send(Request::Complete {
                uri,
                cache_key: key.clone(),
                source,
                offset,
                generation,
                method,
            })
            .is_err()
        {
            shared.lock().unwrap().completions.finish(
                &key,
                generation,
                &Err(RpcError::local("LSP command queue full or disconnected")),
                Instant::now(),
                false,
            );
        }
    }
    value
}

/// Poll only previously requested contexts. No unsolicited popup on editor focus.
/// Empty replies during indexing retry at most twice a second, never in parallel.
pub fn completion_update(root: &str, path: &str, code: &str) -> bool {
    let Some(uri) = uri(root, path) else {
        return false;
    };
    let (source, offset) = cursor_source(code);
    let shared = {
        let current = slot().lock().unwrap();
        let Some(client) = current.as_ref().filter(|client| client.root == root) else {
            return false;
        };
        client.shared.clone()
    };
    let mut updated = false;
    for method in ["textDocument/completion", "textDocument/signatureHelp"] {
        let key = cache_key(&uri, method);
        let retry = {
            let mut state = shared.lock().unwrap();
            updated |= state.completions.take_update(&key, &source, offset);
            state
                .completions
                .needs_retry(&key, &source, offset, Instant::now())
        };
        if retry {
            let _ = queue_completion(root, path, code, method);
        }
    }
    updated
}

fn parse_completion(item: &Value) -> Option<Completion> {
    // Godot's ScriptLanguage completion only accepts a single plain-text edit.
    // Never insert snippet placeholders or an item that also needs import edits.
    if item["insertTextFormat"].as_i64() == Some(2)
        || item["additionalTextEdits"]
            .as_array()
            .is_some_and(|edits| !edits.is_empty())
    {
        return None;
    }
    let label = item["label"].as_str()?.to_owned();
    let insert = item["textEdit"]["newText"]
        .as_str()
        .or_else(|| item["insertText"].as_str())
        .unwrap_or(&label)
        .to_owned();
    Some(Completion {
        label,
        insert,
        kind: completion_kind(item["kind"].as_i64().unwrap_or(1)),
        detail: item["detail"].as_str().unwrap_or("").to_owned(),
    })
}

pub fn signature_help(root: &str, path: &str, code: &str) -> Option<String> {
    let value = queue_completion(root, path, code, "textDocument/signatureHelp")?;
    let index = value["activeSignature"].as_u64().unwrap_or(0) as usize;
    value["signatures"].as_array()?.get(index)?["label"]
        .as_str()
        .map(str::to_owned)
}

#[cfg(test)]
pub fn definition(root: &str, path: &str, code: &str, symbol: &str) -> Option<(String, i32)> {
    let uri = uri(root, path)?;
    let (source, marker_offset) = cursor_source(code);
    let offset = if code.contains('\u{ffff}') {
        marker_offset
    } else {
        source.rfind(symbol)?
    };
    if !sync(root, path, &source) {
        return None;
    }
    let value = call(
        root,
        "textDocument/definition",
        json!({"textDocument": {"uri": uri}, "position": position(&source, offset)}),
    )?;
    let location = value
        .as_array()
        .and_then(|array| array.first())
        .unwrap_or(&value);
    let target = location
        .get("targetUri")
        .or_else(|| location.get("uri"))?
        .as_str()?;
    let range = location
        .get("targetSelectionRange")
        .or_else(|| location.get("range"))?;
    let line = range.get("start")?.get("line")?.as_i64()? as i32;
    let path = uri_to_project_path(root, target)?;
    Some((path, line))
}

pub fn diagnostics(root: &str, path: &str, source: &str) -> Vec<Diagnostic> {
    let Some(uri) = uri(root, path) else {
        return Vec::new();
    };
    let Some((sender, shared)) = sender(root) else {
        return Vec::new();
    };
    let Ok(mut state) = shared.lock() else {
        return Vec::new();
    };
    if state.sources.get(&uri).is_none_or(|known| known != source) {
        return Vec::new();
    }
    if state
        .last_pull
        .get(&uri)
        .is_none_or(|last| last.elapsed() >= Duration::from_secs(1))
    {
        state.last_pull.insert(uri.clone(), Instant::now());
        let _ = sender.try_send(Request::Pull { uri: uri.clone() });
    }
    let Some(published) = state.diagnostics.get(&uri) else {
        return Vec::new();
    };
    if state.versions.get(&uri) != Some(&published.version) {
        return Vec::new();
    }
    published.items.clone()
}

pub fn semantic_tokens(root: &str, path: &str, source: &str) -> Vec<SemanticToken> {
    let Some(uri) = uri(root, path) else {
        return Vec::new();
    };
    let Some((sender, shared)) = sender(root) else {
        return Vec::new();
    };
    let Ok(mut state) = shared.lock() else {
        return Vec::new();
    };
    if state.sources.get(&uri).is_none_or(|known| known != source) {
        return Vec::new();
    }
    if state
        .last_semantic_pull
        .get(&uri)
        .is_none_or(|last| last.elapsed() >= Duration::from_secs(2))
    {
        state.last_semantic_pull.insert(uri.clone(), Instant::now());
        let _ = sender.try_send(Request::Semantic { uri: uri.clone() });
    }
    state
        .semantic
        .get(&uri)
        .filter(|published| state.versions.get(&uri) == Some(&published.version))
        .map(|published| published.items.clone())
        .unwrap_or_default()
}

#[cfg(test)]
fn at_cursor(
    root: &str,
    path: &str,
    code: &str,
    method: &'static str,
    extra: Value,
) -> Option<Value> {
    let uri = uri(root, path)?;
    let (source, offset) = cursor_source(code);
    if !sync(root, path, &source) {
        return None;
    }
    let mut params = json!({"textDocument": {"uri": uri}, "position": position(&source, offset)});
    if let (Some(target), Some(extra)) = (params.as_object_mut(), extra.as_object()) {
        target.extend(extra.clone());
    }
    call(root, method, params)
}

#[cfg(test)]
pub fn hover(root: &str, path: &str, code: &str) -> Option<String> {
    let value = at_cursor(root, path, code, "textDocument/hover", Value::Null)?;
    let contents = &value["contents"];
    let text = contents
        .as_str()
        .or_else(|| contents["value"].as_str())
        .or_else(|| contents.as_array()?.first()?.get("value")?.as_str())?;
    Some(text.to_owned())
}

#[cfg(test)]
fn location(root: &str, value: &Value) -> Option<Location> {
    let uri = value["uri"].as_str()?;
    let start = &value["range"]["start"];
    Some(Location {
        path: uri_to_project_path(root, uri)?,
        line: start["line"].as_i64()? as i32,
        column: start["character"].as_i64()? as i32,
    })
}

#[cfg(test)]
pub fn references(root: &str, path: &str, code: &str) -> Vec<Location> {
    at_cursor(
        root,
        path,
        code,
        "textDocument/references",
        json!({"context": {"includeDeclaration": true}}),
    )
    .and_then(|value| value.as_array().cloned())
    .unwrap_or_default()
    .iter()
    .filter_map(|item| location(root, item))
    .collect()
}

#[cfg(test)]
pub fn rename(root: &str, path: &str, code: &str, new_name: &str) -> Vec<TextEdit> {
    let Some(value) = at_cursor(
        root,
        path,
        code,
        "textDocument/rename",
        json!({"newName": new_name}),
    ) else {
        return Vec::new();
    };
    workspace_edits(root, &value).unwrap_or_default()
}

#[cfg(test)]
pub fn code_actions(
    root: &str,
    path: &str,
    source: &str,
    line: i32,
    column: i32,
) -> Vec<CodeAction> {
    let Some(uri) = uri(root, path) else {
        return Vec::new();
    };
    if !sync(root, path, source) {
        return Vec::new();
    }
    let point = json!({"line": line.max(0), "character": column.max(0)});
    let value = call(
        root,
        "textDocument/codeAction",
        json!({
            "textDocument": {"uri": uri}, "range": {"start": point, "end": point},
            "context": {"diagnostics": [], "only": ["quickfix", "refactor"]}
        }),
    );
    value
        .and_then(|value| value.as_array().cloned())
        .unwrap_or_default()
        .into_iter()
        .filter_map(|action| {
            let title = action["title"].as_str()?.to_owned();
            let edits = workspace_edits(root, &action["edit"])?;
            (!edits.is_empty()).then_some(CodeAction { title, edits })
        })
        .take(40)
        .collect()
}

#[cfg(test)]
fn workspace_edits(root: &str, value: &Value) -> Option<Vec<TextEdit>> {
    let mut edits = Vec::new();
    if let Some(changes) = value["changes"].as_object() {
        for (uri, items) in changes {
            if !collect_edits(root, uri, items, &mut edits) {
                return None;
            }
        }
    }
    if let Some(changes) = value["documentChanges"].as_array() {
        for change in changes {
            if let Some(uri) = change["textDocument"]["uri"].as_str() {
                if !collect_edits(root, uri, &change["edits"], &mut edits) {
                    return None;
                }
            } else {
                return None;
            }
        }
    }
    Some(edits)
}

#[cfg(test)]
fn collect_edits(root: &str, uri: &str, items: &Value, output: &mut Vec<TextEdit>) -> bool {
    let Some(path) = uri_to_project_path(root, uri) else {
        return false;
    };
    // A partial workspace edit could break the script contract or leave call sites stale.
    if !path.ends_with(".rs") || path.starts_with("res://addons/rust_scripting/rust/") {
        return false;
    }
    for item in items.as_array().into_iter().flatten() {
        let start = &item["range"]["start"];
        let end = &item["range"]["end"];
        if let (Some(line), Some(column), Some(end_line), Some(end_column), Some(new_text)) = (
            start["line"].as_i64(),
            start["character"].as_i64(),
            end["line"].as_i64(),
            end["character"].as_i64(),
            item["newText"].as_str(),
        ) {
            output.push(TextEdit {
                location: Location {
                    path: path.clone(),
                    line: line as i32,
                    column: column as i32,
                },
                end_line: end_line as i32,
                end_column: end_column as i32,
                new_text: new_text.into(),
            });
        } else {
            return false;
        }
    }
    true
}

fn configure_stdin(command: &mut Command) -> std::io::Result<Option<Box<dyn Write + Send>>> {
    #[cfg(unix)]
    {
        use std::os::{fd::OwnedFd, unix::net::UnixStream};
        let (writer, reader) = UnixStream::pair()?;
        writer.set_write_timeout(Some(Duration::from_secs(2)))?;
        command.stdin(Stdio::from(OwnedFd::from(reader)));
        Ok(Some(Box::new(writer)))
    }
    #[cfg(not(unix))]
    {
        command.stdin(Stdio::piped());
        Ok(None)
    }
}

fn run(
    root: &str,
    commands: mpsc::Receiver<Request>,
    shared: Arc<Mutex<Shared>>,
    pending: Arc<Mutex<Requests>>,
    stopping: Arc<AtomicBool>,
) {
    let executable = env::var_os("HOME")
        .map(PathBuf::from)
        .map(|home| home.join(".cargo/bin/rust-analyzer"))
        .filter(|path| path.is_file())
        .unwrap_or_else(|| PathBuf::from("rust-analyzer"));
    let mut command = Command::new(executable);
    command
        .current_dir(Path::new(root).join("addons/rust_scripting/rust"))
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    if cfg!(target_os = "linux")
        && !Path::new("/usr/bin/cc").is_file()
        && Path::new("/run/host/usr/bin/gcc").is_file()
        && Path::new("/run/host/usr/lib/x86_64-linux-gnu").is_dir()
    {
        let path = env::var("PATH").unwrap_or_default();
        let libraries = env::var("LD_LIBRARY_PATH").unwrap_or_default();
        let flags = env::var("RUSTFLAGS").unwrap_or_default();
        command
            .env("PATH", format!("/run/host/usr/bin:{path}"))
            .env(
                "LD_LIBRARY_PATH",
                format!(
                    "/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu:{libraries}"
                ),
            )
            .env(
                "RUSTFLAGS",
                format!("{flags} -Clinker=/run/host/usr/bin/gcc -Clink-arg=--sysroot=/run/host"),
            );
    }
    let writer = match configure_stdin(&mut command) {
        Ok(writer) => writer,
        Err(error) => {
            shared.lock().unwrap().status = format!("rust-analyzer transport failed: {error}");
            return;
        }
    };
    let mut process = match command.spawn() {
        Ok(process) => process,
        Err(error) => {
            shared.lock().unwrap().status = format!("rust-analyzer unavailable: {error}");
            return;
        }
    };
    let input: Input = Arc::new(Mutex::new(
        writer.unwrap_or_else(|| Box::new(process.stdin.take().unwrap())),
    ));
    let output = process.stdout.take().unwrap();
    shared.lock().unwrap().pid = process.id();
    let reader_input = input.clone();
    let reader_pending = pending.clone();
    let reader_shared = shared.clone();
    let reader =
        thread::spawn(move || read_loop(output, reader_input, reader_pending, reader_shared));
    let (init_sender, init_reply) = mpsc::channel();
    let _ = pending.lock().unwrap().insert(
        1,
        Purpose::Call {
            reply: init_sender,
            cancelled: Arc::new(AtomicBool::new(false)),
        },
    );
    let root_uri = file_uri(Path::new(root));
    let manifests = cargo_manifests(Path::new(root));
    let init = json!({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "processId": std::process::id(), "rootUri": root_uri,
            "workspaceFolders": [{"uri": root_uri, "name": "Rust scripts"}],
            "capabilities": {"workspace":{"workspaceEdit":{"documentChanges":true,"resourceOperations":["create","rename","delete"],"failureHandling":"transactional"}},"experimental": {"serverStatusNotification": true}, "textDocument": {
                "completion": {"completionItem": {"snippetSupport": false}},
                "hover": {}, "references": {}, "rename": {}, "signatureHelp": {}, "codeAction": {"codeActionLiteralSupport": {"codeActionKind": {"valueSet": ["quickfix", "refactor"]}}},
                "semanticTokens": {"requests": {"full": true}, "tokenTypes": ["namespace", "type", "class", "enum", "interface", "struct", "typeParameter", "parameter", "variable", "property", "enumMember", "event", "function", "method", "macro", "keyword", "modifier", "comment", "string", "number", "regexp", "operator"], "tokenModifiers": [], "formats": ["relative"]}
            }},
            "initializationOptions": {
                "linkedProjects": manifests,
                "checkOnSave": false,
                "completion": {
                    "callable": {"snippets": "none"},
                    "fullFunctionSignatures": {"enable": true},
                    "postfix": {"enable": false}
                }
            }
        }
    });
    let init_result = if write_message(&input, &init).is_ok() {
        let started = Instant::now();
        loop {
            if stopping.load(Ordering::Acquire) || started.elapsed() >= Duration::from_secs(20) {
                break None;
            }
            match init_reply.recv_timeout(Duration::from_millis(100)) {
                Ok(value) => break value.ok(),
                Err(mpsc::RecvTimeoutError::Disconnected) => break None,
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
            }
        }
    } else {
        None
    };
    if init_result.is_none() {
        let _ = process.kill();
        let _ = process.wait();
        let _ = reader.join();
        shared.lock().unwrap().status = "rust-analyzer initialization failed".into();
        return;
    }
    if let Some(legend) = init_result.as_ref().and_then(|value| {
        value["capabilities"]["semanticTokensProvider"]["legend"]["tokenTypes"].as_array()
    }) {
        shared.lock().unwrap().semantic_legend = legend
            .iter()
            .filter_map(|item| item.as_str().map(str::to_owned))
            .collect();
    }
    shared.lock().unwrap().status = "rust-analyzer connected; loading workspace…".into();
    let _ = write_message(
        &input,
        &json!({"jsonrpc": "2.0", "method": "initialized", "params": {}}),
    );
    let mut next_id = 2_i64;
    'worker: loop {
        if stopping.load(Ordering::Acquire) || shared.lock().unwrap().pid == 0 {
            break;
        }
        let expired = {
            let mut state = shared.lock().unwrap();
            state.actions.expire();
            pending
                .lock()
                .unwrap()
                .reap(&state.completions, &state.versions, Instant::now())
        };
        for (id, request) in expired {
            if let Purpose::Action { context, .. } = &request.purpose {
                context.close_temporary(&input, &shared);
            }
            if let Err(error) = write_message(
                &input,
                &json!({"jsonrpc":"2.0", "method":"$/cancelRequest", "params":{"id":id}}),
            ) {
                write_failure(&shared, error);
                break 'worker;
            }
            fail_request(
                request.purpose,
                &shared,
                RpcError::local("LSP request cancelled or expired"),
            );
        }
        let buffers = shared
            .lock()
            .unwrap()
            .pending_buffers
            .take()
            .map(Request::OpenBuffers);
        let retry = if buffers.is_some() {
            None
        } else {
            let mut state = shared.lock().unwrap();
            while state
                .retry_actions
                .front()
                .is_some_and(|(_, job)| job.cancelled.load(Ordering::Acquire))
            {
                state.retry_actions.pop_front();
            }
            if state
                .retry_actions
                .front()
                .is_some_and(|(when, _)| *when <= Instant::now())
            {
                state
                    .retry_actions
                    .pop_front()
                    .map(|(_, job)| Request::Action(job))
            } else {
                None
            }
        };
        let command = if let Some(buffers) = buffers {
            buffers
        } else if let Some(retry) = retry {
            retry
        } else {
            match commands.recv_timeout(Duration::from_millis(100)) {
                Ok(command) => command,
                Err(mpsc::RecvTimeoutError::Timeout) => {
                    if process.try_wait().ok().flatten().is_some() {
                        break;
                    }
                    continue;
                }
                Err(_) => break,
            }
        };
        let is_semantic = matches!(&command, Request::Semantic { .. });
        let (method, params, purpose) = match command {
            Request::Sync { uri, source } => {
                if let Err(error) = sync_document(&input, &shared, &uri, &source) {
                    write_failure(&shared, error);
                    break;
                }
                continue;
            }
            Request::OpenBuffers(buffers) => {
                let mut pinned = std::collections::HashSet::new();
                for (path, source) in buffers {
                    if let Some(target) = uri(root, &path) {
                        pinned.insert(target.clone());
                        if let Err(error) = sync_document(&input, &shared, &target, &source) {
                            write_failure(&shared, error);
                            break 'worker;
                        }
                    }
                }
                let closed = {
                    let mut state = shared.lock().unwrap();
                    let closed = state
                        .pinned_documents
                        .difference(&pinned)
                        .cloned()
                        .collect::<Vec<_>>();
                    state.pinned_documents = pinned;
                    for target in &closed {
                        state.sources.remove(target);
                        state.versions.remove(target);
                        state.diagnostics.remove(target);
                        state.semantic.remove(target);
                        state.completions.forget(target);
                        state
                            .completions
                            .forget(&cache_key(target, "textDocument/signatureHelp"));
                    }
                    closed
                };
                for target in closed {
                    if let Err(error) = write_message(
                        &input,
                        &json!({"jsonrpc":"2.0","method":"textDocument/didClose","params":{"textDocument":{"uri":target}}}),
                    ) {
                        write_failure(&shared, error);
                        break 'worker;
                    }
                }
                continue;
            }
            Request::Action(job) => {
                if job.cancelled.load(Ordering::Acquire) {
                    continue;
                }
                let id = job.id;
                let cancelled = job.cancelled.clone();
                let context = match actions::Context::prepare(job, &input, &shared) {
                    Ok(context) => context,
                    Err(error) => {
                        shared.lock().unwrap().actions.finish(id, Err(error));
                        continue;
                    }
                };
                let method = context.method();
                let params = context.params();
                (
                    method,
                    params,
                    Purpose::Action {
                        id,
                        context: Box::new(context),
                        cancelled,
                    },
                )
            }
            Request::Call {
                method,
                params,
                reply,
                cancelled,
            } => {
                if cancelled.load(Ordering::Acquire) {
                    continue;
                }
                (method, params, Purpose::Call { reply, cancelled })
            }
            Request::Complete {
                uri,
                cache_key,
                source,
                offset,
                generation,
                method,
            } => {
                if !shared
                    .lock()
                    .unwrap()
                    .completions
                    .current(&cache_key, generation)
                {
                    continue;
                }
                if let Err(error) = sync_document(&input, &shared, &uri, &source) {
                    write_failure(&shared, error);
                    break;
                }
                (
                    method,
                    json!({"textDocument":{"uri":uri}, "position":position(&source, offset)}),
                    Purpose::Completion {
                        uri: cache_key,
                        generation,
                    },
                )
            }
            Request::Pull { uri } | Request::Semantic { uri } => {
                let semantic = is_semantic;
                if pending.lock().unwrap().has_pull(&uri, semantic) {
                    continue;
                }
                let version = shared
                    .lock()
                    .unwrap()
                    .versions
                    .get(&uri)
                    .copied()
                    .unwrap_or(0);
                let method = if semantic {
                    "textDocument/semanticTokens/full"
                } else {
                    "textDocument/diagnostic"
                };
                let params = json!({"textDocument":{"uri":uri}});
                let purpose = if semantic {
                    Purpose::Semantic { uri, version }
                } else {
                    Purpose::Diagnostics { uri, version }
                };
                (method, params, purpose)
            }
            Request::Stop => break,
        };
        next_id += 1;
        // Never grow an unbounded map while an unhealthy server is silent.
        let inserted = pending.lock().unwrap().insert(next_id, purpose);
        if let Err(purpose) = inserted {
            let error = RpcError::local("Too many outstanding LSP requests");
            shared.lock().unwrap().last_error = Some(error.clone());
            if let Purpose::Action { context, .. } = &purpose {
                context.close_temporary(&input, &shared);
            }
            fail_request(purpose, &shared, error);
            continue;
        }
        if let Err(error) = write_message(
            &input,
            &json!({"jsonrpc":"2.0", "id":next_id, "method":method, "params":params}),
        ) {
            write_failure(&shared, error);
            break;
        }
    }
    let _ = write_message(
        &input,
        &json!({"jsonrpc":"2.0", "method":"exit", "params":{}}),
    );
    let _ = process.kill();
    let _ = process.wait();
    let _ = reader.join();
}

fn sync_document(
    input: &Input,
    shared: &Arc<Mutex<Shared>>,
    uri: &str,
    source: &str,
) -> std::io::Result<()> {
    let (method, version) = {
        let mut state = shared.lock().unwrap();
        if state.sources.get(uri).is_some_and(|old| old == source) {
            return Ok(());
        }
        let method = if state.sources.contains_key(uri) {
            "textDocument/didChange"
        } else {
            "textDocument/didOpen"
        };
        let version = state.versions.get(uri).copied().unwrap_or(0) + 1;
        state.sources.insert(uri.into(), source.into());
        state.versions.insert(uri.into(), version);
        state.diagnostics.remove(uri);
        state.last_pull.remove(uri);
        state.semantic.remove(uri);
        state.last_semantic_pull.remove(uri);
        (method, version)
    };
    let params = if method == "textDocument/didOpen" {
        json!({"textDocument":{"uri":uri,"languageId":"rust","version":version,"text":source}})
    } else {
        json!({"textDocument":{"uri":uri,"version":version},"contentChanges":[{"text":source}]})
    };
    write_message(
        input,
        &json!({"jsonrpc":"2.0","method":method,"params":params}),
    )
}

fn write_failure(shared: &Arc<Mutex<Shared>>, error: std::io::Error) {
    shared.lock().unwrap().last_error =
        Some(RpcError::local(&format!("LSP transport failed: {error}")));
}

fn fail_request(purpose: Purpose, shared: &Arc<Mutex<Shared>>, error: RpcError) {
    match purpose {
        Purpose::Call { reply, .. } => {
            let _ = reply.send(Err(error));
        }
        Purpose::Action { id, .. } => shared.lock().unwrap().actions.finish(id, Err(error)),
        Purpose::Completion { uri, generation } => shared.lock().unwrap().completions.finish(
            &uri,
            generation,
            &Err(error),
            Instant::now(),
            false,
        ),
        _ => {}
    }
}

fn cargo_manifests(root: &Path) -> Vec<String> {
    let mut manifests = Vec::new();
    let mut pending = vec![root.to_path_buf()];
    while let Some(dir) = pending.pop() {
        let Ok(entries) = fs::read_dir(dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_file() && path.file_name().is_some_and(|name| name == "Cargo.toml") {
                manifests.push(path.to_string_lossy().into_owned());
            } else if kind.is_dir()
                && !path.file_name().is_some_and(|name| {
                    name.to_string_lossy().starts_with(".rust_scripting.")
                        || matches!(
                            name.to_str(),
                            Some(
                                "target"
                                    | ".git"
                                    | ".godot"
                                    | ".codex"
                                    | "staged"
                                    | "export"
                                    | "dist"
                                    | "build"
                            )
                        )
                })
            {
                pending.push(path);
            }
        }
    }
    manifests.sort();
    manifests
}

fn read_loop(
    output: impl Read,
    input: Input,
    pending: Arc<Mutex<Requests>>,
    shared: Arc<Mutex<Shared>>,
) {
    let mut reader = BufReader::new(output);
    while let Ok(Some(message)) = read_message(&mut reader) {
        if env::var_os("RUST_ANALYZER_TRACE").is_some() {
            eprintln!("rust-analyzer LSP: {}", message);
        }
        if let Some(id_value) = message.get("id") {
            if let Some(method) = message.get("method").and_then(Value::as_str) {
                let result = if method == "workspace/configuration" {
                    Value::Array(
                        message["params"]["items"]
                            .as_array()
                            .map(|items| vec![Value::Null; items.len()])
                            .unwrap_or_default(),
                    )
                } else {
                    Value::Null
                };
                if let Err(error) = write_message(
                    &input,
                    &json!({"jsonrpc":"2.0", "id":id_value, "result":result}),
                ) {
                    write_failure(&shared, error);
                    break;
                }
            } else if let Some(id) = id_value.as_i64() {
                let request = pending.lock().unwrap().remove(id);
                let Some(request) = request else {
                    continue;
                };
                let result = requests::response(&message);
                if let Err(error) = &result
                    && !error.is_retryable()
                {
                    shared.lock().unwrap().last_error = Some(error.clone());
                }
                match request.purpose {
                    Purpose::Action {
                        id,
                        context,
                        cancelled,
                    } => {
                        let state = shared.lock().unwrap();
                        let settled = state.workspace_ready;
                        drop(state);
                        let retryable = match &result {
                            Err(error) => error.is_retryable(),
                            Ok(value) => {
                                !settled
                                    && (value.is_null()
                                        || value.as_array().is_some_and(|a| a.is_empty()))
                            }
                        };
                        if retryable && !cancelled.load(Ordering::Acquire) {
                            context.close_temporary(&input, &shared);
                            shared.lock().unwrap().retry_actions.push_back((
                                Instant::now() + Duration::from_millis(500),
                                context.job.clone(),
                            ));
                            continue;
                        }
                        let converted = result.and_then(|value| context.convert(&value));
                        context.close_temporary(&input, &shared);
                        shared.lock().unwrap().actions.finish(id, converted);
                    }
                    Purpose::Call { reply, .. } => {
                        let _ = reply.send(result);
                    }
                    Purpose::Completion { uri, generation } => {
                        let mut state = shared.lock().unwrap();
                        let ready = state.workspace_ready;
                        state
                            .completions
                            .finish(&uri, generation, &result, Instant::now(), ready);
                    }
                    Purpose::Diagnostics { uri, version } => {
                        if let Ok(result) = result {
                            let mut state = shared.lock().unwrap();
                            if result["kind"].as_str() == Some("full")
                                && state.versions.get(&uri) == Some(&version)
                            {
                                state.diagnostics.insert(
                                    uri,
                                    Published {
                                        version,
                                        items: parse_diagnostics(&result["items"]),
                                    },
                                );
                            }
                        }
                    }
                    Purpose::Semantic { uri, version } => {
                        if let Ok(result) = result {
                            let mut state = shared.lock().unwrap();
                            if state.versions.get(&uri) == Some(&version) {
                                let items = parse_semantic(&result["data"], &state.semantic_legend);
                                state
                                    .semantic
                                    .insert(uri, PublishedTokens { version, items });
                            }
                        }
                    }
                }
            }
        } else if message["method"].as_str() == Some("experimental/serverStatus") {
            let params = &message["params"];
            let health = params["health"].as_str().unwrap_or("unknown");
            let label = if health != "ok" {
                format!("rust-analyzer {health}")
            } else if params["quiescent"].as_bool() == Some(true) {
                "rust-analyzer ready".into()
            } else {
                "rust-analyzer loading/indexing workspace…".into()
            };
            let mut state = shared.lock().unwrap();
            state.workspace_ready = health == "ok" && params["quiescent"].as_bool() == Some(true);
            state.status = match params["message"].as_str() {
                Some(message) if !message.is_empty() => format!("{label}: {message}"),
                _ => label,
            };
        } else if message["method"].as_str() == Some("textDocument/publishDiagnostics") {
            let params = &message["params"];
            let Some(uri) = params["uri"].as_str() else {
                continue;
            };
            let mut state = shared.lock().unwrap();
            let current_version = state.versions.get(uri).copied().unwrap_or(0);
            let version = params["version"].as_i64().unwrap_or(current_version);
            if version != current_version {
                continue;
            }
            state.diagnostics.insert(
                uri.into(),
                Published {
                    version,
                    items: parse_diagnostics(&params["diagnostics"]),
                },
            );
        }
    }
    let abandoned = pending.lock().unwrap().drain();
    for request in abandoned {
        if let Purpose::Action { context, .. } = &request.purpose {
            context.close_temporary(&input, &shared);
        }
        fail_request(
            request.purpose,
            &shared,
            RpcError::local("rust-analyzer disconnected"),
        );
    }
    let mut state = shared.lock().unwrap();
    state.completions.clear();
    state
        .actions
        .fail_all("rust-analyzer disconnected; restart and retry");
    state.compat_actions.clear();
    state.retry_actions.clear();
    state.workspace_ready = false;
    state.pid = 0;
    state.status = "rust-analyzer disconnected".into();
}

fn parse_semantic(data: &Value, legend: &[String]) -> Vec<SemanticToken> {
    let mut line = 0_i32;
    let mut column = 0_i32;
    let mut output = Vec::new();
    let Some(data) = data.as_array() else {
        return output;
    };
    for chunk in data.chunks_exact(5) {
        let (Some(line_delta), Some(column_delta), Some(length), Some(kind_index)) = (
            chunk[0].as_i64(),
            chunk[1].as_i64(),
            chunk[2].as_i64(),
            chunk[3].as_u64(),
        ) else {
            continue;
        };
        line += line_delta as i32;
        column = if line_delta == 0 {
            column + column_delta as i32
        } else {
            column_delta as i32
        };
        if let Some(kind) = legend.get(kind_index as usize) {
            output.push(SemanticToken {
                line,
                column,
                length: length as i32,
                kind: kind.clone(),
            });
        }
    }
    output
}

fn parse_diagnostics(value: &Value) -> Vec<Diagnostic> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| {
            let start = &item["range"]["start"];
            Some(Diagnostic {
                line: start["line"].as_i64()? as i32 + 1,
                column: start["character"].as_i64()? as i32 + 1,
                message: item["message"].as_str()?.to_owned(),
                severity: item["severity"].as_i64().unwrap_or(1) as i32,
            })
        })
        .collect()
}

fn write_message(input: &Input, value: &Value) -> std::io::Result<()> {
    if env::var_os("RUST_ANALYZER_TRACE").is_some() {
        eprintln!("Godot LSP: {}", value);
    }
    let payload = value.to_string();
    let mut input = input.lock().unwrap();
    write!(input, "Content-Length: {}\r\n\r\n", payload.len())?;
    input.write_all(payload.as_bytes())?;
    input.flush()
}

fn read_message(reader: &mut impl BufRead) -> std::io::Result<Option<Value>> {
    let mut length = None;
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line)? == 0 {
            return Ok(None);
        }
        if line == "\r\n" || line == "\n" {
            break;
        }
        if let Some(value) = line.to_ascii_lowercase().strip_prefix("content-length:") {
            length = value.trim().parse::<usize>().ok();
        }
    }
    let length = length
        .filter(|length| *length <= 32 * 1024 * 1024)
        .ok_or_else(|| std::io::Error::other("invalid LSP frame"))?;
    let mut payload = vec![0; length];
    reader.read_exact(&mut payload)?;
    serde_json::from_slice(&payload)
        .map(Some)
        .map_err(std::io::Error::other)
}

fn file_uri(path: &Path) -> String {
    let mut output = String::from("file://");
    let normalized = path.to_string_lossy().replace('\\', "/");
    if !normalized.starts_with('/') {
        output.push('/');
    }
    for byte in normalized.bytes() {
        if byte.is_ascii_alphanumeric() || b"/-._~:".contains(&byte) {
            output.push(byte as char);
        } else {
            output.push_str(&format!("%{byte:02X}"));
        }
    }
    output
}

fn uri_to_project_path(root: &str, uri: &str) -> Option<String> {
    let encoded = uri.strip_prefix("file://")?;
    let mut bytes = Vec::new();
    let mut iter = encoded.bytes();
    while let Some(byte) = iter.next() {
        if byte == b'%' {
            let hi = (iter.next()? as char).to_digit(16)?;
            let lo = (iter.next()? as char).to_digit(16)?;
            bytes.push((hi * 16 + lo) as u8);
        } else {
            bytes.push(byte);
        }
    }
    let mut path = String::from_utf8(bytes).ok()?;
    if cfg!(windows) && path.as_bytes().get(2) == Some(&b':') {
        path.remove(0);
    }
    let relative = Path::new(&path).strip_prefix(root).ok()?;
    let project_path = format!("res://{}", relative.to_string_lossy().replace('\\', "/"));
    Some(
        script_mapping(root)
            .into_iter()
            .find_map(|(source, mirror)| (mirror == project_path).then_some(source))
            .unwrap_or(project_path),
    )
}

fn cursor_source(code: &str) -> (String, usize) {
    let offset = code.find('\u{ffff}').unwrap_or(code.len());
    (code.replace('\u{ffff}', ""), offset)
}

fn position(source: &str, offset: usize) -> Value {
    let before = source.get(..offset).unwrap_or(source);
    let line = before.bytes().filter(|byte| *byte == b'\n').count();
    let column = before
        .rsplit('\n')
        .next()
        .unwrap_or("")
        .encode_utf16()
        .count();
    json!({"line": line, "character": column})
}

fn completion_kind(kind: i64) -> i32 {
    match kind {
        2 | 3 => 1,      // method or function
        5 | 6 => 4,      // field or variable
        7 | 8 | 22 => 0, // class, interface, struct
        13 => 4,         // enum member
        14 => 10,        // keyword
        21 => 6,         // constant
        _ => 9,
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn embedded_identities_reject_paths_and_do_not_analyze_container_bytes() {
        for path in [
            "res://a.tscn::RustScript_id",
            "res://scene.scn::id",
            "res://source.res",
            "res://source.tres",
        ] {
            assert!(super::embedded_path(path));
            assert!(super::uri("/unused-test-root", path).is_none());
        }
        for path in [
            "res://../outside.scn::id",
            "res://scene.scn::../id",
            "res://scene.scn::",
            "file:///scene.scn::id",
            "res://addons/rust_scripting/internal.res",
        ] {
            assert!(!super::embedded_path(path));
        }
    }
    #[test]
    fn embedded_mirror_navigation_preserves_logical_source_identity() {
        let root = std::env::temp_dir().join(format!("rust-inline-map-{}", std::process::id()));
        let relative = "addons/rust_scripting/rust/src/bridge/scripts/test_inline.rs";
        let mirror = root.join(relative);
        std::fs::create_dir_all(mirror.parent().unwrap()).unwrap();
        std::fs::write(&mirror, "// analysis mirror\n").unwrap();
        let source = "res://scene.scn::RustScript_inline";
        std::fs::write(
            root.join("addons/rust_scripting/rust/script_map.json"),
            serde_json::json!({source:format!("res://{relative}")}).to_string(),
        )
        .unwrap();
        let root_text = root.to_string_lossy();
        let uri = super::uri(&root_text, source).unwrap();
        assert_eq!(
            super::uri_to_project_path(&root_text, &uri).as_deref(),
            Some(source)
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    use super::*;

    #[test]
    fn cancelled_diagnostics_do_not_set_or_overwrite_last_error() {
        let shared = Arc::new(Mutex::new(Shared::default()));
        let pending = Arc::new(Mutex::new(Requests::default()));
        let input: Input = Arc::new(Mutex::new(Box::new(std::io::sink())));
        for (code, expected_error) in [
            (-32802, None),
            (-32603, Some(-32603)),
            (-32802, Some(-32603)),
        ] {
            assert!(
                pending
                    .lock()
                    .unwrap()
                    .insert(
                        1,
                        Purpose::Diagnostics {
                            uri: "file:///test.rs".into(),
                            version: 1,
                        }
                    )
                    .is_ok()
            );
            let reply = json!({"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": "test response"}}).to_string();
            let frame = format!("Content-Length: {}\r\n\r\n{reply}", reply.len());
            read_loop(
                frame.as_bytes(),
                input.clone(),
                pending.clone(),
                shared.clone(),
            );
            assert_eq!(
                shared
                    .lock()
                    .unwrap()
                    .last_error
                    .as_ref()
                    .map(|error| error.code),
                expected_error
            );
        }
    }

    #[test]
    #[cfg(unix)]
    fn disconnected_transport_returns_error() {
        use std::os::unix::net::UnixStream;
        let (writer, peer) = UnixStream::pair().unwrap();
        drop(peer);
        let input: Input = Arc::new(Mutex::new(Box::new(writer)));
        assert!(write_message(&input, &json!({"method":"exit"})).is_err());
    }

    #[test]
    fn lsp_cursor_uses_utf16_columns() {
        let (source, offset) = cursor_source("let x = \"é\";\nfoo\u{ffff}bar");
        assert_eq!(
            position(&source, offset),
            json!({"line": 1, "character": 3})
        );
    }

    #[test]
    fn completion_uses_plain_text_edit_and_skips_unsupported_edits() {
        let item = json!({
            "label": "new()",
            "kind": 3,
            "textEdit": {"range": {}, "newText": "new"},
            "detail": "fn new() -> String"
        });
        let completion = parse_completion(&item).unwrap();
        assert_eq!(completion.insert, "new");
        assert_eq!(completion.kind, 1);
        assert_eq!(completion.detail, "fn new() -> String");
        assert!(parse_completion(&json!({"label": "foo", "insertTextFormat": 2})).is_none());
        assert!(parse_completion(&json!({"label": "foo", "additionalTextEdits": [{}]})).is_none());
    }

    #[test]
    fn analyzer_finds_project_cargo_crates() {
        let root = env::temp_dir().join(format!(
            "rust-analyzer-projects-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(root.join("Core/lib")).unwrap();
        fs::create_dir_all(root.join("target/hidden")).unwrap();
        fs::write(root.join("Cargo.toml"), "").unwrap();
        fs::write(root.join("Core/lib/Cargo.toml"), "").unwrap();
        fs::write(root.join("target/hidden/Cargo.toml"), "").unwrap();
        fs::create_dir_all(root.join("addons/.rust_scripting.previous/rust")).unwrap();
        fs::write(
            root.join("addons/.rust_scripting.previous/rust/Cargo.toml"),
            "",
        )
        .unwrap();
        fs::create_dir_all(root.join("addons/.rust_scripting.installing-test/rust")).unwrap();
        fs::write(
            root.join("addons/.rust_scripting.installing-test/rust/Cargo.toml"),
            "",
        )
        .unwrap();
        let manifests = cargo_manifests(&root);
        assert_eq!(manifests.len(), 2);
        assert!(
            manifests
                .iter()
                .any(|path| path.ends_with("Core/lib/Cargo.toml"))
        );
        assert!(!manifests.iter().any(|path| path.contains("/target/")));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn file_uri_round_trip() {
        let root = "/tmp/a project";
        let uri = file_uri(Path::new(root).join("Scripts/test.rs").as_path());
        assert_eq!(
            uri_to_project_path(root, &uri).as_deref(),
            Some("res://Scripts/test.rs")
        );
    }

    #[test]
    fn attached_script_maps_to_crate_mirror() {
        let root = std::env::temp_dir().join(format!("godot-rust-map-{}", std::process::id()));
        let crate_dir = root.join("addons/rust_scripting/rust");
        let mirror_dir = crate_dir.join("src/bridge/scripts");
        fs::create_dir_all(&crate_dir).unwrap();
        let source = "res://Player.rs";
        fs::write(
            crate_dir.join("script_map.json"),
            r#"{"res://Player.rs":"res://addons/rust_scripting/rust/src/bridge/scripts/source_0.rs"}"#,
        ).unwrap();
        let root = root.to_str().unwrap();
        assert_eq!(
            uri(root, source),
            Some(file_uri(&Path::new(root).join("Player.rs")))
        );
        fs::create_dir_all(&mirror_dir).unwrap();
        fs::write(mirror_dir.join("source_0.rs"), "// generated mirror\n").unwrap();
        let mapped = uri(root, source).unwrap();
        assert!(mapped.contains("/addons/rust_scripting/rust/src/bridge/scripts/source_"));
        assert_eq!(uri_to_project_path(root, &mapped).as_deref(), Some(source));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn decodes_semantic_deltas() {
        let legend = vec!["type".to_owned(), "function".to_owned()];
        let tokens = parse_semantic(
            &json!([0, 2, 4, 0, 0, 0, 6, 3, 1, 0, 1, 1, 5, 0, 0]),
            &legend,
        );
        assert_eq!(
            (tokens[0].line, tokens[0].column, tokens[0].kind.as_str()),
            (0, 2, "type")
        );
        assert_eq!(
            (tokens[1].line, tokens[1].column, tokens[1].kind.as_str()),
            (0, 8, "function")
        );
        assert_eq!((tokens[2].line, tokens[2].column), (1, 1));
    }

    #[test]
    fn refuses_rename_edits_to_cargo_internals() {
        let root = "/tmp/rust-project";
        let uri =
            file_uri(&Path::new(root).join("addons/rust_scripting/rust/src/bridge/generated.rs"));
        let mut edits = Vec::new();
        assert!(!collect_edits(root, &uri, &json!([]), &mut edits));
    }

    #[test]
    #[ignore = "requires a local rust-analyzer server"]
    fn live_server_editor_actions() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_str()
            .unwrap();
        let path = "res://addons/rust_scripting/rust/src/editor.rs";
        let source =
            fs::read_to_string(Path::new(root).join("addons/rust_scripting/rust/src/editor.rs"))
                .unwrap();
        let marked = source.replacen("pub fn metadata", "pub fn meta\u{ffff}data", 1);
        sync(root, path, &source);
        for _ in 0..20 {
            let docs = hover(root, path, &marked);
            let refs = references(root, path, &marked);
            let tokens = semantic_tokens(root, path, &source);
            if docs.is_some() && !refs.is_empty() && !tokens.is_empty() {
                stop();
                return;
            }
            thread::sleep(Duration::from_millis(750));
        }
        stop();
        panic!("rust-analyzer did not provide hover, references, and semantic tokens");
    }

    #[test]
    #[ignore = "requires local rust-analyzer and Scripts/worker.rs copied from the example"]
    fn live_server_renames_original_script_path() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_str()
            .unwrap();
        let path = "res://Scripts/worker.rs";
        let source = fs::read_to_string(Path::new(root).join("Scripts/worker.rs")).unwrap();
        let marked = format!(
            "{source}\nfn rename_probe() {{ let rename_target = 1; let _ = rename_\u{ffff}target; }}\n"
        );
        for _ in 0..20 {
            let edits = rename(root, path, &marked, "renamed_value");
            if edits.len() >= 2 {
                assert!(edits.iter().all(|item| item.location.path == path));
                stop();
                return;
            }
            thread::sleep(Duration::from_millis(750));
        }
        stop();
        panic!("rust-analyzer did not rename the original attached script");
    }

    fn await_completion(root: &str, path: &str, code: &str, label: &str) {
        let started = Instant::now();
        let initial = completion(root, path, code);
        eprintln!("Initial completion returned in {:?}", started.elapsed());
        if initial.iter().any(|item| item.label.starts_with(label)) {
            return;
        }
        // This is a startup watchdog, not a synchronous UI request timeout.
        // Poll exactly as the editor does: retain a pending request, retry only
        // empty/error replies, and consume the publication for this context.
        let deadline = Instant::now() + Duration::from_secs(120);
        while Instant::now() < deadline {
            if completion_update(root, path, code)
                && completion(root, path, code)
                    .iter()
                    .any(|item| item.label.starts_with(label))
            {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let status = status();
        stop();
        panic!("Completion {label} unavailable; analyzer state: {status}");
    }

    fn await_definition(root: &str, path: &str, code: &str, symbol: &str) {
        // Built-in completions can be available before local crate analysis.
        // Navigation deliberately has a bounded 650ms synchronous attempt;
        // startup readiness must not assume that its first attempt succeeds.
        let started = Instant::now();
        let deadline = started + Duration::from_secs(120);
        let mut attempts = 0;
        while Instant::now() < deadline {
            attempts += 1;
            if let Some((target, _)) = definition(root, path, code, symbol) {
                assert_eq!(target, path, "navigation returned the wrong document");
                eprintln!(
                    "Definition ready after {attempts} attempts in {:?}",
                    started.elapsed()
                );
                return;
            }
            eprintln!("Definition not ready: {}", metrics());
            thread::sleep(Duration::from_millis(100));
        }
        let state = status();
        stop();
        panic!("Definition {symbol} unavailable after {attempts} attempts; state: {state}");
    }

    #[test]
    #[ignore = "requires a local rust-analyzer server"]
    fn live_server_completes_unsaved_rust() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)
            .unwrap()
            .to_str()
            .unwrap();
        let path = "res://addons/rust_scripting/rust/src/editor.rs";
        let original =
            fs::read_to_string(Path::new(root).join(path.trim_start_matches("res://"))).unwrap();
        await_completion(
            root,
            path,
            &format!("{original}\nfn analyzer_probe() {{ let _value = String::\u{ffff} }}\n"),
            "new",
        );
        await_completion(
            root,
            path,
            &format!("{original}\nfn analyzer_callable_probe() {{ let _value = Vec::\u{ffff} }}\n"),
            "with_capacity",
        );
        let reference = format!(
            "{original}\nfn analyzer_definition_probe() {{ let _value = \u{ffff}metadata(\"// godot-rust-script\"); }}\n"
        );
        await_definition(root, path, &reference, "metadata");
        // A slow server is an expected bounded miss, not a broken session.
        // Force that condition instead of relying on shared CI CPU timing.
        #[cfg(unix)]
        {
            let pid = metrics()["pid"].as_u64().unwrap().to_string();
            assert!(
                Command::new("kill")
                    .args(["-STOP", &pid])
                    .status()
                    .unwrap()
                    .success()
            );
            let started = Instant::now();
            let missed = definition(root, path, &reference, "metadata");
            let elapsed = started.elapsed();
            assert!(
                Command::new("kill")
                    .args(["-CONT", &pid])
                    .status()
                    .unwrap()
                    .success()
            );
            assert!(missed.is_none(), "suspended analyzer unexpectedly answered");
            assert!(
                elapsed < Duration::from_secs(2),
                "navigation blocked the caller: {elapsed:?}"
            );
            await_definition(root, path, &reference, "metadata");
        }
        stop();
    }

    #[test]
    #[ignore = "requires local rust-analyzer and Scripts/worker.rs copied from the example"]
    fn live_server_diagnoses_attached_script() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_str()
            .unwrap();
        let path = "res://Scripts/worker.rs";
        let original = std::fs::read_to_string(Path::new(root).join("Scripts/worker.rs")).unwrap();
        let source = format!("{original}\nfn analyzer_probe() {{ let _value: i32 = ; }}\n");
        sync(root, path, &source);
        for _ in 0..30 {
            if diagnostics(root, path, &source)
                .iter()
                .any(|item| item.severity == 1 && item.message.contains("expected"))
            {
                let code = format!(
                    "{original}\nfn analyzer_completion_probe() {{ let _value = String::\u{ffff}; }}\n"
                );
                await_completion(root, path, &code, "new");
                stop();
                return;
            }
            thread::sleep(Duration::from_secs(1));
        }
        eprintln!(
            "rust-analyzer status: {:?}",
            call(root, "rust-analyzer/analyzerStatus", json!({}))
        );
        stop();
        panic!("rust-analyzer did not diagnose an unsaved attached script");
    }
}
