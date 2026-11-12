//! CPU work on Godot's WorkerThreadPool, with results collected on the main thread.
//!
//! Worker closures must use owned Rust data. Do not touch the active scene tree,
//! a `Gd` object, or a script instance from a worker closure.

use std::collections::HashMap;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock, mpsc};

use godot::builtin::{Callable, Variant};
use godot::classes::WorkerThreadPool;
use godot::global::Error;
use godot::init::is_main_thread;
use godot::obj::Singleton;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskError {
    WrongThread,
    ShuttingDown,
    PoolRejected,
    WorkerPanicked,
    ResultLost,
    AlreadyTaken,
    Cancelled,
    InvalidOwner,
    OwnerGone,
}

struct State {
    cancelled: Arc<AtomicBool>,
    reaped: AtomicBool,
    failed: AtomicBool,
    origin: Option<crate::debug::Origin>,
    diagnostic: Mutex<Option<String>>,
}

impl State {
    fn new() -> Self {
        Self {
            cancelled: Arc::new(AtomicBool::new(false)),
            reaped: AtomicBool::new(false),
            failed: AtomicBool::new(false),
            origin: crate::debug::Origin::capture(),
            diagnostic: Mutex::new(None),
        }
    }
}

static ACTIVE: OnceLock<Mutex<HashMap<i64, Arc<State>>>> = OnceLock::new();
static SHUTTING_DOWN: AtomicBool = AtomicBool::new(false);

fn active() -> &'static Mutex<HashMap<i64, Arc<State>>> {
    ACTIVE.get_or_init(|| Mutex::new(HashMap::new()))
}

pub(crate) fn start() {
    SHUTTING_DOWN.store(false, Ordering::Release);
}

/// Cooperative cancellation; a running Rust closure must check this itself.
#[derive(Clone)]
pub struct CancellationToken(Arc<AtomicBool>);
impl CancellationToken {
    pub fn is_cancelled(&self) -> bool {
        self.0.load(Ordering::Acquire)
    }
}

/// A single Godot worker-pool task. Poll from a Rust script callback.
#[must_use]
pub struct PoolTask<T> {
    id: i64,
    state: Arc<State>,
    result: Option<mpsc::Receiver<Result<T, TaskError>>>,
}

impl<T> PoolTask<T> {
    /// Worker panic text and submission site, retained as plain Rust data.
    pub fn diagnostic(&self) -> Option<String> {
        self.state
            .diagnostic
            .lock()
            .ok()
            .and_then(|message| message.clone())
    }

    /// Nonblocking. Queued jobs skip their closure; running jobs cooperate through a token.
    pub fn cancel(&self) {
        self.state.cancelled.store(true, Ordering::Release);
    }
    pub fn cancellation_token(&self) -> CancellationToken {
        CancellationToken(self.state.cancelled.clone())
    }

    /// Returns `None` while running, then consumes and returns the result.
    /// Must be called from Godot's main thread.
    pub fn try_take(&mut self) -> Result<Option<T>, TaskError> {
        if !is_main_thread() {
            return Err(TaskError::WrongThread);
        }
        if self.result.is_none() {
            return Err(TaskError::AlreadyTaken);
        }
        if self.state.cancelled.load(Ordering::Acquire) {
            self.result.take();
            return Err(TaskError::Cancelled);
        }
        if !self.state.reaped.load(Ordering::Acquire) {
            match reap_one(self.id) {
                Ok(false) => return Ok(None),
                Ok(true) => {}
                Err(error) => {
                    self.result.take();
                    return Err(error);
                }
            }
        }
        if self.state.failed.load(Ordering::Acquire) {
            self.result.take();
            return Err(TaskError::PoolRejected);
        }
        let receiver = self.result.take().expect("checked above");
        match receiver.try_recv() {
            Ok(Ok(value)) => Ok(Some(value)),
            Ok(Err(error)) => Err(error),
            Err(_) => Err(TaskError::ResultLost),
        }
    }
}

impl<T> Drop for PoolTask<T> {
    fn drop(&mut self) {
        self.state.cancelled.store(true, Ordering::Release);
        // The registry/reaper owns joining. Node destruction must never wait
        // for a worker that may still need a main-thread application step.
    }
}

/// Schedule one pure Rust computation on Godot's WorkerThreadPool.
/// Each job owns a separate callable, so concurrent jobs never invoke the
/// same `FnMut` callable at once.
pub fn spawn<T, F>(work: F) -> Result<PoolTask<T>, TaskError>
where
    T: Send + 'static,
    F: FnOnce() -> T + Send + 'static,
{
    spawn_cancellable(move |_| work())
}

/// Schedule pure Rust work with cooperative cancellation, using Godot's pool.
pub fn spawn_cancellable<T, F>(work: F) -> Result<PoolTask<T>, TaskError>
where
    T: Send + 'static,
    F: FnOnce(CancellationToken) -> T + Send + 'static,
{
    if !is_main_thread() {
        return Err(TaskError::WrongThread);
    }
    if SHUTTING_DOWN.load(Ordering::Acquire) {
        return Err(TaskError::ShuttingDown);
    }

    let (sender, receiver) = mpsc::channel();
    let state = Arc::new(State::new());
    let worker_state = state.clone();
    let work = Mutex::new(Some(work));
    let callable = Callable::from_sync_fn("RustScriptWorker", move |_: &[&Variant]| {
        if worker_state.cancelled.load(Ordering::Acquire) {
            return Variant::nil();
        }
        let job = work.lock().ok().and_then(|mut slot| slot.take());
        if let Some(job) = job {
            let token = CancellationToken(worker_state.cancelled.clone());
            let result = catch_unwind(AssertUnwindSafe(|| job(token))).map_err(|error| {
                let message = crate::runtime::panic_text(error.as_ref());
                let site = worker_state
                    .origin
                    .as_ref()
                    .map(|origin| format!(" (submitted at {})", origin.label()))
                    .unwrap_or_default();
                *worker_state
                    .diagnostic
                    .lock()
                    .expect("worker diagnostic poisoned") =
                    Some(format!("Rust worker panicked{site}: {message}"));
                TaskError::WorkerPanicked
            });
            if !worker_state.cancelled.load(Ordering::Acquire) {
                let _ = sender.send(result);
            }
        }
        Variant::nil()
    });
    let id = WorkerThreadPool::singleton().add_task(&callable);
    if id < 0 {
        return Err(TaskError::PoolRejected);
    }
    active()
        .lock()
        .expect("task registry poisoned")
        .insert(id, state.clone());
    Ok(PoolTask {
        id,
        state,
        result: Some(receiver),
    })
}

/// A result bound to one attached Rust script generation. Never captures Gd in the worker.
#[must_use]
pub struct OwnerTask<T> {
    task: PoolTask<T>,
    owner: crate::ownership::OwnerToken,
    taken: bool,
}
impl<T> OwnerTask<T> {
    pub fn cancel(&self) {
        self.task.cancel();
    }
    /// Resolve on the main thread immediately before application. No owner is kept alive.
    pub fn try_take(
        &mut self,
    ) -> Result<Option<(godot::prelude::Gd<godot::classes::Object>, T)>, TaskError> {
        if !is_main_thread() {
            return Err(TaskError::WrongThread);
        }
        if self.taken {
            return Err(TaskError::AlreadyTaken);
        }
        let Some(owner) = self.owner.resolve() else {
            self.taken = true;
            self.task.cancel();
            self.task.result.take();
            return Err(TaskError::OwnerGone);
        };
        match self.task.try_take() {
            Ok(Some(value)) => {
                self.taken = true;
                Ok(Some((owner, value)))
            }
            Ok(None) => Ok(None),
            Err(error) => {
                self.taken = true;
                Err(error)
            }
        }
    }
}
/// Bind work to an attached Rust script; detach/destruction/revision replacement cancels it.
pub fn spawn_for<T, F>(
    owner: &godot::prelude::Gd<godot::classes::Object>,
    work: F,
) -> Result<OwnerTask<T>, TaskError>
where
    T: Send + 'static,
    F: FnOnce(CancellationToken) -> T + Send + 'static,
{
    if !is_main_thread() {
        return Err(TaskError::WrongThread);
    }
    let owner = crate::ownership::token(owner)
        .filter(|token| token.resolve().is_some())
        .ok_or(TaskError::InvalidOwner)?;
    let task = spawn_cancellable(work)?;
    owner.watch(&task.state.cancelled);
    Ok(OwnerTask {
        task,
        owner,
        taken: false,
    })
}
/// Diagnostic count of jobs not yet joined by Godot. Call on the main thread.
pub fn pending_count() -> Result<usize, TaskError> {
    if !is_main_thread() {
        return Err(TaskError::WrongThread);
    }
    Ok(active().lock().expect("task registry poisoned").len())
}

fn reap_one(id: i64) -> Result<bool, TaskError> {
    let Some(state) = active()
        .lock()
        .expect("task registry poisoned")
        .get(&id)
        .cloned()
    else {
        return Ok(true);
    };
    if state.reaped.load(Ordering::Acquire) {
        return Ok(true);
    }
    let pool = WorkerThreadPool::singleton();
    if !pool.is_task_completed(id) {
        return Ok(false);
    }
    drop(pool);
    wait_one(id).map(|_| true)
}

fn wait_one(id: i64) -> Result<(), TaskError> {
    let Some(state) = active()
        .lock()
        .expect("task registry poisoned")
        .get(&id)
        .cloned()
    else {
        return Ok(());
    };
    if state.reaped.load(Ordering::Acquire) {
        return Ok(());
    }
    let result = WorkerThreadPool::singleton().wait_for_task_completion(id);
    if result != Error::OK {
        state.failed.store(true, Ordering::Release);
    }
    if let Some(message) = state
        .diagnostic
        .lock()
        .ok()
        .and_then(|message| message.clone())
    {
        let _frame = state
            .origin
            .as_ref()
            .map(|origin| origin.enter("worker submission"));
        crate::debug::record_error(&message);
        godot::prelude::godot_error!("{}", message);
    }
    state.reaped.store(true, Ordering::Release);
    active().lock().expect("task registry poisoned").remove(&id);
    if result == Error::OK {
        Ok(())
    } else {
        Err(TaskError::PoolRejected)
    }
}

/// Reap completed tasks, including tasks whose script instance was dropped.
pub(crate) fn reap_completed() {
    if !is_main_thread() {
        return;
    }
    let ids: Vec<_> = active()
        .lock()
        .expect("task registry poisoned")
        .keys()
        .copied()
        .collect();
    for id in ids {
        let _ = reap_one(id);
    }
}

/// Wait for all callbacks before the GDExtension can unload.
pub(crate) fn shutdown() {
    SHUTTING_DOWN.store(true, Ordering::Release);
    let jobs: Vec<_> = active()
        .lock()
        .expect("task registry poisoned")
        .iter()
        .map(|(&id, state)| (id, state.clone()))
        .collect();
    for (_, state) in &jobs {
        state.cancelled.store(true, Ordering::Release);
    }
    for (id, _) in jobs {
        let _ = wait_one(id);
    }
}

/// A bounded collection of independent Godot pool tasks. Results keep input order.
#[must_use]
pub struct ParallelMap<T> {
    tasks: Vec<PoolTask<Vec<(usize, T)>>>,
    values: Vec<(usize, T)>,
    total: usize,
    taken: bool,
    cancelled: bool,
}

impl<T> ParallelMap<T> {
    pub fn cancel(&mut self) {
        if !self.taken {
            for task in &self.tasks {
                task.cancel();
            }
            self.cancelled = true;
        }
    }

    pub fn try_take(&mut self) -> Result<Option<Vec<T>>, TaskError> {
        if !is_main_thread() {
            return Err(TaskError::WrongThread);
        }
        if self.taken {
            return Err(TaskError::AlreadyTaken);
        }
        if self.cancelled {
            self.taken = true;
            self.tasks.clear();
            self.values.clear();
            return Err(TaskError::Cancelled);
        }
        let mut index = 0;
        while index < self.tasks.len() {
            let result = self.tasks[index].try_take();
            let result = match result {
                Ok(result) => result,
                Err(error) => {
                    for task in &self.tasks {
                        task.cancel();
                    }
                    self.tasks.clear();
                    self.values.clear();
                    self.taken = true;
                    return Err(error);
                }
            };
            match result {
                Some(mut values) => {
                    self.values.append(&mut values);
                    let _ = self.tasks.swap_remove(index);
                }
                None => index += 1,
            }
        }
        if !self.tasks.is_empty() {
            return Ok(None);
        }
        if self.values.len() != self.total {
            return Err(TaskError::ResultLost);
        }
        self.values.sort_unstable_by_key(|(index, _)| *index);
        self.taken = true;
        Ok(Some(
            std::mem::take(&mut self.values)
                .into_iter()
                .map(|(_, value)| value)
                .collect(),
        ))
    }
}

impl<T> Drop for ParallelMap<T> {
    fn drop(&mut self) {
        for task in &self.tasks {
            task.state.cancelled.store(true, Ordering::Release);
        }
    }
}

/// Map owned Rust values across Godot worker threads.
/// `workers == 0` chooses an automatic count. Each worker receives one chunk,
/// keeping task submission overhead proportional to worker count.
pub fn parallel_map<T, U, F>(
    items: Vec<T>,
    workers: usize,
    map: F,
) -> Result<ParallelMap<U>, TaskError>
where
    T: Send + 'static,
    U: Send + 'static,
    F: Fn(T) -> U + Send + Sync + 'static,
{
    if !is_main_thread() {
        return Err(TaskError::WrongThread);
    }
    if SHUTTING_DOWN.load(Ordering::Acquire) {
        return Err(TaskError::ShuttingDown);
    }
    let total = items.len();
    if total == 0 {
        return Ok(ParallelMap {
            tasks: Vec::new(),
            values: Vec::new(),
            total,
            taken: false,
            cancelled: false,
        });
    }
    let automatic = std::thread::available_parallelism().map_or(1, |count| count.get());
    let requested = if workers == 0 { automatic } else { workers };
    let count = requested.clamp(1, total.min(32));
    let mut chunks: Vec<Vec<(usize, T)>> = (0..count).map(|_| Vec::new()).collect();
    for (index, value) in items.into_iter().enumerate() {
        chunks[index % count].push((index, value));
    }
    let map = Arc::new(map);
    let mut tasks = Vec::with_capacity(count);
    for chunk in chunks {
        let map = map.clone();
        tasks.push(spawn(move || {
            chunk
                .into_iter()
                .map(|(index, item)| (index, map(item)))
                .collect()
        })?);
    }
    Ok(ParallelMap {
        tasks,
        values: Vec::with_capacity(total),
        total,
        taken: false,
        cancelled: false,
    })
}
