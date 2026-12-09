//! Versioned completion results and bounded, cancellable LSP requests.
//! No Godot objects cross the reader/worker threads.
use serde_json::Value;
use std::collections::HashMap;
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
    mpsc,
};
use std::time::{Duration, Instant};

pub(super) const REQUEST_LIFETIME: Duration = Duration::from_secs(60);
pub(super) const MAX_CONTEXTS: usize = 32;
pub(super) const MAX_PENDING: usize = 64;
const RETRY_DELAY: Duration = Duration::from_millis(500);

#[derive(Clone, Debug)]
pub(super) struct RpcError {
    pub code: i64,
    pub message: String,
}

impl RpcError {
    pub fn local(message: &str) -> Self {
        Self {
            code: -32800,
            message: message.into(),
        }
    }

    pub fn is_retryable(&self) -> bool {
        // LSP RequestCancelled, ContentModified, and ServerCancelled.
        matches!(self.code, -32800 | -32801 | -32802)
    }
}

pub(super) fn response(message: &Value) -> Result<Value, RpcError> {
    if let Some(error) = message.get("error") {
        return Err(RpcError {
            code: error["code"].as_i64().unwrap_or(-32603),
            message: error["message"]
                .as_str()
                .unwrap_or("Unknown LSP error")
                .into(),
        });
    }
    Ok(message.get("result").cloned().unwrap_or(Value::Null))
}

struct Entry {
    source: String,
    offset: usize,
    generation: u64,
    pending: bool,
    value: Option<Value>,
    unread: bool,
    retry_after: Instant,
    used: Instant,
}

#[derive(Default)]
pub(super) struct Completions {
    entries: HashMap<String, Entry>,
    generation: u64,
}

impl Completions {
    /// Returns a cached result or a generation to enqueue, never waits for I/O.
    pub fn request(
        &mut self,
        uri: &str,
        source: &str,
        offset: usize,
        now: Instant,
    ) -> (Option<Value>, Option<u64>) {
        if let Some(entry) = self.entries.get_mut(uri) {
            if entry.source == source && entry.offset == offset {
                entry.used = now;
                if entry.value.is_some() || entry.pending || now < entry.retry_after {
                    return (entry.value.clone(), None);
                }
                entry.pending = true;
                return (None, Some(entry.generation));
            }
        }
        if !self.entries.contains_key(uri) && self.entries.len() >= MAX_CONTEXTS {
            if let Some(oldest) = self
                .entries
                .iter()
                .min_by_key(|(_, entry)| entry.used)
                .map(|(uri, _)| uri.clone())
            {
                self.entries.remove(&oldest);
            }
        }
        self.generation += 1;
        self.entries.insert(
            uri.into(),
            Entry {
                source: source.into(),
                offset,
                generation: self.generation,
                pending: true,
                value: None,
                unread: false,
                retry_after: now,
                used: now,
            },
        );
        (None, Some(self.generation))
    }

    pub fn needs_retry(&self, uri: &str, source: &str, offset: usize, now: Instant) -> bool {
        self.entries.get(uri).is_some_and(|e| {
            e.source == source
                && e.offset == offset
                && !e.pending
                && e.value.is_none()
                && now >= e.retry_after
        })
    }

    pub fn current(&self, uri: &str, generation: u64) -> bool {
        self.entries
            .get(uri)
            .is_some_and(|entry| entry.generation == generation)
    }

    pub fn invalidate_source(&mut self, uri: &str, source: &str) {
        if self
            .entries
            .get(uri)
            .is_some_and(|entry| entry.source != source)
        {
            self.entries.remove(uri);
        }
    }

    /// Late replies are useful only for exactly the same text AND caret context.
    pub fn finish(
        &mut self,
        uri: &str,
        generation: u64,
        result: &Result<Value, RpcError>,
        now: Instant,
        settled: bool,
    ) {
        let Some(entry) = self
            .entries
            .get_mut(uri)
            .filter(|e| e.generation == generation)
        else {
            return;
        };
        entry.pending = false;
        entry.retry_after = now + RETRY_DELAY;
        if let Ok(value) = result {
            let items = value.as_array().or_else(|| {
                value
                    .get("items")
                    .or_else(|| value.get("signatures"))
                    .and_then(Value::as_array)
            });
            if items.is_some_and(|items| !items.is_empty()) {
                entry.value = Some(value.clone());
                entry.unread = true;
            } else if settled {
                entry.value = Some(Value::Null);
            }
        }
    }

    pub fn take_update(&mut self, uri: &str, source: &str, offset: usize) -> bool {
        let Some(entry) = self.entries.get_mut(uri) else {
            return false;
        };
        if entry.source != source || entry.offset != offset {
            return false;
        }
        std::mem::take(&mut entry.unread)
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn forget(&mut self, uri: &str) {
        self.entries.remove(uri);
    }

    pub fn clear(&mut self) {
        self.entries.clear();
    }
}

pub(super) enum Purpose {
    Action {
        id: u64,
        context: Box<super::actions::Context>,
        cancelled: Arc<AtomicBool>,
    },
    Call {
        reply: mpsc::Sender<Result<Value, RpcError>>,
        cancelled: Arc<AtomicBool>,
    },
    Completion {
        uri: String,
        generation: u64,
    },
    Diagnostics {
        uri: String,
        version: i64,
    },
    Semantic {
        uri: String,
        version: i64,
    },
}

pub(super) struct Pending {
    pub purpose: Purpose,
    pub sent: Instant,
}

#[derive(Default)]
pub(super) struct Requests {
    items: HashMap<i64, Pending>,
    total: u64,
    peak: usize,
    cancelled: u64,
}

impl Requests {
    pub fn insert(&mut self, id: i64, purpose: Purpose) -> Result<(), Purpose> {
        if self.items.len() >= MAX_PENDING {
            return Err(purpose);
        }
        self.total += 1;
        self.peak = self.peak.max(self.items.len() + 1);
        self.items.insert(
            id,
            Pending {
                purpose,
                sent: Instant::now(),
            },
        );
        Ok(())
    }

    pub fn remove(&mut self, id: i64) -> Option<Pending> {
        self.items.remove(&id)
    }

    /// Reap abandoned calls, expired requests and replaced completion contexts.
    pub fn reap(
        &mut self,
        completions: &Completions,
        versions: &HashMap<String, i64>,
        now: Instant,
    ) -> Vec<(i64, Pending)> {
        let ids: Vec<_> =
            self.items
                .iter()
                .filter_map(|(id, entry)| {
                    let stale = match &entry.purpose {
                        Purpose::Call { cancelled, .. } | Purpose::Action { cancelled, .. } => {
                            cancelled.load(Ordering::Acquire)
                        }
                        Purpose::Completion { uri, generation } => {
                            !completions.current(uri, *generation)
                        }
                        Purpose::Diagnostics { uri, version }
                        | Purpose::Semantic { uri, version } => versions.get(uri) != Some(version),
                    };
                    (stale || now.duration_since(entry.sent) >= REQUEST_LIFETIME).then_some(*id)
                })
                .collect();
        self.cancelled += ids.len() as u64;
        ids.into_iter()
            .filter_map(|id| self.items.remove(&id).map(|entry| (id, entry)))
            .collect()
    }

    pub fn has_pull(&self, uri: &str, semantic: bool) -> bool {
        self.items.values().any(|entry| match &entry.purpose {
            Purpose::Diagnostics { uri: path, .. } => !semantic && path == uri,
            Purpose::Semantic { uri: path, .. } => semantic && path == uri,
            _ => false,
        })
    }

    pub fn metrics(&self) -> Value {
        serde_json::json!({"pending":self.items.len(),"peak_pending":self.peak,"sent":self.total,"cancelled":self.cancelled,"capacity":MAX_PENDING})
    }

    pub fn drain(&mut self) -> Vec<Pending> {
        self.items.drain().map(|(_, entry)| entry).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn slow_completion_survives_old_timeout_and_is_delivered_once() {
        let mut cache = Completions::default();
        let now = Instant::now();
        let (_, generation) = cache.request("file:///a.rs", "String::", 8, now);
        let generation = generation.unwrap();
        assert_eq!(
            cache
                .request("file:///a.rs", "String::", 8, now + Duration::from_secs(2))
                .1,
            None
        );
        cache.finish(
            "file:///a.rs",
            generation,
            &Ok(json!({"items":[{"label":"new"}]})),
            now + Duration::from_secs(22),
            false,
        );
        assert!(cache.take_update("file:///a.rs", "String::", 8));
        assert!(!cache.take_update("file:///a.rs", "String::", 8));
        let (value, queued) =
            cache.request("file:///a.rs", "String::", 8, now + Duration::from_secs(23));
        assert_eq!(value.unwrap()["items"][0]["label"], "new");
        assert_eq!(queued, None);
    }

    #[test]
    fn old_text_or_caret_reply_never_overwrites_new_context() {
        let mut cache = Completions::default();
        let now = Instant::now();
        let old = cache.request("a", "String::", 8, now).1.unwrap();
        let new = cache.request("a", "String::", 7, now).1.unwrap();
        cache.finish("a", old, &Ok(json!([{"label":"wrong"}])), now, false);
        assert!(!cache.take_update("a", "String::", 7));
        cache.finish("a", new, &Ok(json!([{"label":"right"}])), now, false);
        assert!(!cache.take_update("a", "changed", 7));
        cache.invalidate_source("a", "changed");
        assert!(!cache.current("a", new));
    }

    #[test]
    fn cancellation_expiry_replacement_and_capacity_are_bounded() {
        let mut pending = Requests::default();
        let mut cache = Completions::default();
        let now = Instant::now();
        let (tx, _rx) = mpsc::channel();
        let cancelled = Arc::new(AtomicBool::new(false));
        assert!(
            pending
                .insert(
                    1,
                    Purpose::Call {
                        reply: tx,
                        cancelled: cancelled.clone()
                    }
                )
                .is_ok()
        );
        let old = cache.request("a", "old", 0, now).1.unwrap();
        assert!(
            pending
                .insert(
                    2,
                    Purpose::Completion {
                        uri: "a".into(),
                        generation: old
                    }
                )
                .is_ok()
        );
        cache.request("a", "new", 0, now);
        cancelled.store(true, Ordering::Release);
        assert_eq!(
            pending.reap(&cache, &HashMap::new(), Instant::now()).len(),
            2
        );
        for id in 0..MAX_PENDING {
            assert!(
                pending
                    .insert(
                        id as i64,
                        Purpose::Semantic {
                            uri: id.to_string(),
                            version: 1
                        }
                    )
                    .is_ok()
            );
        }
        assert!(
            pending
                .insert(
                    100,
                    Purpose::Diagnostics {
                        uri: "full".into(),
                        version: 1
                    }
                )
                .is_err()
        );
        assert_eq!(
            pending
                .reap(
                    &cache,
                    &(0..MAX_PENDING).map(|id| (id.to_string(), 1)).collect(),
                    Instant::now() + REQUEST_LIFETIME
                )
                .len(),
            MAX_PENDING
        );
        for id in 0..100 {
            cache.request(&id.to_string(), "text", 0, now);
        }
        assert_eq!(cache.entries.len(), MAX_CONTEXTS);
    }

    #[test]
    fn empty_and_error_replies_retry_without_losing_error_details() {
        let now = Instant::now();
        let mut cache = Completions::default();
        let generation = cache.request("a", "text", 0, now).1.unwrap();
        let error =
            response(&json!({"error":{"code":-32802,"message":"server cancelled the request"}}));
        let details = error.as_ref().unwrap_err();
        assert_eq!(details.code, -32802);
        assert_eq!(details.message, "server cancelled the request");
        assert!(details.is_retryable());
        cache.finish("a", generation, &error, now, false);
        assert_eq!(cache.request("a", "text", 0, now).1, None);
        assert_eq!(
            cache.request("a", "text", 0, now + RETRY_DELAY).1,
            Some(generation)
        );
        cache.clear();
        assert!(!cache.take_update("a", "text", 0));
    }
}
