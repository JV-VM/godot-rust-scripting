//! Opt-in SceneTree thread-group callbacks with independently synchronized state.
//! Commands carry owned scalar data and an exact script-generation stamp. Engine
//! objects, Variants and main-thread Rc state never cross this queue.
use crate::dispatch_state::{OwnerStamp, State};
use godot::classes::{INode, Node, Object, node::ProcessMode};
use godot::prelude::*;
use std::collections::VecDeque;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{
    Arc, Mutex, OnceLock, Weak,
    atomic::{AtomicBool, AtomicI64, Ordering},
};

pub trait ParallelScript: Send + Sync + 'static {
    fn process(&self, context: &Context, delta: f64);
    fn physics_process(&self, context: &Context, delta: f64);
    fn notification(&self, _context: &Context, _what: i32, _reversed: bool) {}
}

#[derive(Clone, Debug)]
pub enum Scalar {
    Bool(bool),
    Int(i64),
    Float(f64),
    String(String),
    Vector2(Vector2),
    Vector3(Vector3),
}
impl Scalar {
    fn variant(self) -> Variant {
        match self {
            Self::Bool(v) => v.to_variant(),
            Self::Int(v) => v.to_variant(),
            Self::Float(v) => v.to_variant(),
            Self::String(v) => v.to_variant(),
            Self::Vector2(v) => v.to_variant(),
            Self::Vector3(v) => v.to_variant(),
        }
    }
}

#[derive(Clone)]
pub struct Context {
    stamp: OwnerStamp,
    cancelled: Arc<AtomicBool>,
}
impl Context {
    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::Acquire)
    }
    pub fn owner_id(&self) -> i64 {
        self.stamp.owner.to_i64()
    }
    /// Application happens on main after generation/queue_free validation.
    /// False means cancelled/shutting down/full; no command was accepted.
    pub fn post_meta(&self, name: String, value: Scalar) -> bool {
        if !identifier(&name) || matches!(&value,Scalar::String(v) if v.len()>65536) {
            return false;
        }
        self.enqueue(Operation::Meta(name, value))
    }
    /// Invoke a native/authored owner method at the next main-thread frame
    /// boundary. No object/Variant is captured; return values are discarded.
    pub fn post_call(&self, method: String, arguments: Vec<Scalar>) -> bool {
        if !identifier(&method)
            || arguments.len() > 64
            || arguments
                .iter()
                .map(|value| match value {
                    Scalar::String(value) => value.len(),
                    _ => 0,
                })
                .sum::<usize>()
                > 65536
        {
            return false;
        }
        self.enqueue(Operation::Call(method, arguments))
    }
    fn enqueue(&self, operation: Operation) -> bool {
        if self.is_cancelled() || STOPPING.load(Ordering::Acquire) {
            return false;
        }
        let mut queue = commands().lock().unwrap_or_else(|e| e.into_inner());
        if queue.pending.len() + queue.in_flight >= 1024 {
            return false;
        }
        queue.pending.push_back(Command {
            stamp: self.stamp,
            cancelled: self.cancelled.clone(),
            operation,
        });
        true
    }
}

pub(crate) struct Binding {
    endpoint: Arc<dyn ParallelScript>,
    context: Context,
}
impl Binding {
    pub(crate) fn create(endpoint: Arc<dyn ParallelScript>, state: &State) -> Self {
        let cancelled = Arc::new(AtomicBool::new(false));
        state.watch(&cancelled);
        let mut tokens = tokens().lock().unwrap_or_else(|error| error.into_inner());
        tokens.retain(|value| value.strong_count() > 0);
        tokens.push(Arc::downgrade(&cancelled));
        Self {
            endpoint,
            context: Context {
                stamp: state.stamp().expect("bound owner"),
                cancelled,
            },
        }
    }
    pub(crate) fn matches(&self, state: &State) -> bool {
        state.stamp() == Some(self.context.stamp)
    }
    pub(crate) fn call(&self, physics: bool, delta: f64) {
        if self.context.is_cancelled() {
            return;
        }
        let result = catch_unwind(AssertUnwindSafe(|| {
            if physics {
                self.endpoint.physics_process(&self.context, delta)
            } else {
                self.endpoint.process(&self.context, delta)
            }
        }));
        if let Err(error) = result {
            self.context.cancelled.store(true, Ordering::Release);
            godot_error!(
                "Rust parallel callback panicked: {}",
                crate::runtime::panic_text(error.as_ref())
            );
        }
    }
    pub(crate) fn notify(&self, what: i32, reversed: bool) {
        if self.context.is_cancelled() {
            return;
        }
        if let Err(error) = catch_unwind(AssertUnwindSafe(|| {
            self.endpoint.notification(&self.context, what, reversed)
        })) {
            self.context.cancelled.store(true, Ordering::Release);
            godot_error!(
                "Rust parallel notification panicked: {}",
                crate::runtime::panic_text(error.as_ref())
            );
        }
    }
}
impl Drop for Binding {
    fn drop(&mut self) {
        self.context.cancelled.store(true, Ordering::Release);
    }
}

enum Operation {
    Meta(String, Scalar),
    Call(String, Vec<Scalar>),
}
struct Command {
    stamp: OwnerStamp,
    cancelled: Arc<AtomicBool>,
    operation: Operation,
}
#[derive(Default)]
struct Queue {
    pending: VecDeque<Command>,
    in_flight: usize,
}
fn identifier(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 1024
        && name
            .bytes()
            .enumerate()
            .all(|(i, c)| c == b'_' || c.is_ascii_alphabetic() || (i > 0 && c.is_ascii_digit()))
}
static COMMANDS: OnceLock<Mutex<Queue>> = OnceLock::new();
static TOKENS: OnceLock<Mutex<Vec<Weak<AtomicBool>>>> = OnceLock::new();
static STOPPING: AtomicBool = AtomicBool::new(false);
static MANAGER: AtomicI64 = AtomicI64::new(0);
fn commands() -> &'static Mutex<Queue> {
    COMMANDS.get_or_init(|| Mutex::new(Queue::default()))
}
fn tokens() -> &'static Mutex<Vec<Weak<AtomicBool>>> {
    TOKENS.get_or_init(|| Mutex::new(Vec::new()))
}

pub(crate) fn start() {
    STOPPING.store(false, Ordering::Release);
}
pub(crate) fn shutdown() {
    STOPPING.store(true, Ordering::Release);
    for token in tokens()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .drain(..)
        .filter_map(|v| v.upgrade())
    {
        token.store(true, Ordering::Release);
    }
    commands()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .pending
        .clear();
    MANAGER.store(0, Ordering::Release);
}

pub(crate) fn ensure_runtime(owner: &Gd<Object>) {
    if !godot::init::is_main_thread() {
        return;
    }
    if InstanceId::try_from_i64(MANAGER.load(Ordering::Acquire))
        .is_some_and(|id| Gd::<RustParallelRuntime>::try_from_instance_id(id).is_ok())
    {
        return;
    }
    let Ok(node) = owner.clone().try_cast::<Node>() else {
        return;
    };
    if !node.is_inside_tree() {
        return;
    }
    let mut manager = RustParallelRuntime::new_alloc();
    manager.set_name("RustParallelRuntime");
    manager.set_process_mode(ProcessMode::ALWAYS);
    MANAGER.store(manager.instance_id().to_i64(), Ordering::Release);
    node.get_tree().get_root().add_child(&manager);
}

fn drain() {
    if STOPPING.load(Ordering::Acquire) {
        return;
    }
    let batch: Vec<_> = {
        let mut queue = commands().lock().unwrap_or_else(|e| e.into_inner());
        let batch: Vec<_> = queue.pending.drain(..).collect();
        queue.in_flight += batch.len();
        batch
    };
    let count = batch.len();
    let mut retry = Vec::new();
    let mut busy = Vec::new();
    for command in batch {
        if command.cancelled.load(Ordering::Acquire) {
            continue;
        }
        if busy.contains(&command.stamp) {
            retry.push(command);
            continue;
        }
        match crate::ownership::owner_for_stamp(command.stamp) {
            crate::ownership::OwnerResolution::Busy => {
                busy.push(command.stamp);
                retry.push(command);
            }
            crate::ownership::OwnerResolution::Stale => {}
            crate::ownership::OwnerResolution::Ready(mut owner) => match command.operation {
                Operation::Meta(name, value) => owner.set_meta(&name, &value.variant()),
                Operation::Call(method, args) => {
                    let args: Vec<_> = args.into_iter().map(Scalar::variant).collect();
                    if let Err(error) = owner.try_call(&method, &args) {
                        godot_warn!("Parallel main handoff {} failed: {:?}", method, error);
                    }
                }
            },
        }
    }
    {
        let mut queue = commands().lock().unwrap_or_else(|e| e.into_inner());
        queue.in_flight -= count;
        for command in retry.into_iter().rev() {
            queue.pending.push_front(command);
        }
    }
    tokens()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .retain(|v| v.strong_count() > 0);
}

#[derive(GodotClass)]
#[class(base=Node,init)]
struct RustParallelRuntime {
    listener: Option<Callable>,
    base: Base<Node>,
}
#[godot_api]
impl INode for RustParallelRuntime {
    fn ready(&mut self) {
        // SceneTree emits these before dispatching each mode's thread groups;
        // previous groups have joined. Applying commands here avoids racing a
        // worker with an ordinary manager process callback at the same order.
        let mut tree = self.base().get_tree();
        let listener = Callable::from_fn("RustParallelMainHandoff", |_| {
            drain();
            Variant::nil()
        });
        tree.connect("process_frame", &listener);
        tree.connect("physics_frame", &listener);
        self.listener = Some(listener);
    }
    fn exit_tree(&mut self) {
        if let Some(listener) = self.listener.take() {
            let mut tree = self.base().get_tree();
            tree.disconnect("process_frame", &listener);
            tree.disconnect("physics_frame", &listener);
        }
        MANAGER.store(0, Ordering::Release);
        commands()
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .pending
            .clear();
    }
}
