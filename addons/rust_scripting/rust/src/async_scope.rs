//! Main-thread futures owned by a Rust script. Dropping the scope cancels its work.
//! Capture owned data or InstanceId, not a strong reference back to the owner.
use godot::prelude::*;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::future::Future;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::pin::Pin;
use std::rc::Rc;
use std::task::{Context, Poll, Waker};

thread_local! {
    static ACTIVE: Cell<bool> = const { Cell::new(false) };
    static NEXT: Cell<u64> = const { Cell::new(0) };
    static HANDLES: RefCell<HashMap<u64, godot::task::TaskHandle>> = RefCell::new(HashMap::new());
}

#[derive(Debug, PartialEq, Eq)]
pub enum AsyncError {
    WrongThread,
    ShuttingDown,
}

#[derive(Default)]
struct Token {
    alive: Cell<bool>,
    waker: RefCell<Option<Waker>>,
}

impl Token {
    fn cancel(&self) {
        self.alive.set(false);
        // Wake through godot-rust's executor. Never cancel a TaskHandle while
        // its own future is polling (e.g. when a future frees its owner).
        let waker = self.waker.borrow_mut().take();
        if ACTIVE.with(Cell::get) {
            if let Some(waker) = waker {
                waker.wake();
            }
        }
    }
}

/// Store this in Script; use spawn() for futures awaiting Godot signals/timers.
#[derive(Default)]
pub struct AsyncScope {
    tokens: Vec<Rc<Token>>,
}

impl AsyncScope {
    /// Starts on the next deferred poll, after the script callback returns.
    pub fn spawn(&mut self, future: impl Future<Output = ()> + 'static) -> Result<(), AsyncError> {
        if !godot::init::is_main_thread() {
            return Err(AsyncError::WrongThread);
        }
        if !ACTIVE.with(Cell::get) {
            return Err(AsyncError::ShuttingDown);
        }
        self.reap();
        HANDLES.with(|slot| slot.borrow_mut().retain(|_, handle| handle.is_pending()));
        let token = Rc::new(Token::default());
        token.alive.set(true);
        let task = ScopedFuture {
            token: token.clone(),
            future: Box::pin(future),
            first_poll: true,
            origin: crate::debug::Origin::capture(),
        };
        let handle = godot::task::spawn(task);
        let id = NEXT.with(|next| {
            let id = next.get().wrapping_add(1);
            next.set(id);
            id
        });
        HANDLES.with(|slot| slot.borrow_mut().insert(id, handle));
        self.tokens.push(token);
        Ok(())
    }

    pub fn cancel_all(&mut self) {
        for token in self.tokens.drain(..) {
            token.cancel();
        }
    }

    /// Remove finished tokens; returns the number still pending.
    pub fn reap(&mut self) -> usize {
        self.tokens.retain(|token| token.alive.get());
        self.tokens.len()
    }
}

impl Drop for AsyncScope {
    fn drop(&mut self) {
        self.cancel_all();
    }
}

struct ScopedFuture {
    token: Rc<Token>,
    future: Pin<Box<dyn Future<Output = ()>>>,
    first_poll: bool,
    origin: Option<crate::debug::Origin>,
}

impl Future for ScopedFuture {
    type Output = ();
    fn poll(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<()> {
        if !self.token.alive.get() {
            return Poll::Ready(());
        }
        *self.token.waker.borrow_mut() = Some(cx.waker().clone());
        if self.first_poll {
            self.first_poll = false;
            cx.waker().wake_by_ref();
            return Poll::Pending;
        }
        let _boundary = crate::debug::PollBoundary::enter();
        let _frame = self.origin.as_ref().map(|origin| origin.enter("future"));
        let result = catch_unwind(AssertUnwindSafe(|| self.future.as_mut().poll(cx)));
        let poll = match result {
            Ok(poll) => poll,
            Err(payload) => {
                godot_error!(
                    "Rust scoped future panicked: {}",
                    crate::debug::panic_text(payload.as_ref())
                );
                Poll::Ready(())
            }
        };
        if poll.is_ready() {
            self.token.alive.set(false);
            self.token.waker.borrow_mut().take();
        }
        poll
    }
}

pub(crate) fn start() {
    ACTIVE.with(|active| active.set(true));
}

pub(crate) fn shutdown() {
    ACTIVE.with(|active| active.set(false));
    // Drop the registry borrow before canceling: dropping a future may drop a
    // nested scope. Cancellation runs before language/extension teardown.
    let handles = HANDLES.with(|slot| std::mem::take(&mut *slot.borrow_mut()));
    for (_, handle) in handles {
        handle.cancel();
    }
}

/// An awaited signal either emits or terminates when its provider is freed.
#[derive(Debug, PartialEq, Eq)]
pub enum SignalWaitError {
    WrongThread,
    InvalidSignal,
    ProviderFreed,
    ConnectFailed,
}
struct SignalState {
    provider: InstanceId,
    finished: Cell<bool>,
    result: RefCell<Option<Result<godot::builtin::VarArray, SignalWaitError>>>,
    waker: RefCell<Option<Waker>>,
}
impl SignalState {
    fn complete(&self, result: Result<godot::builtin::VarArray, SignalWaitError>) {
        if self.finished.replace(true) {
            return;
        }
        *self.result.borrow_mut() = Some(result);
        let waker = self.waker.borrow_mut().take();
        if let Some(waker) = waker {
            waker.wake();
        }
    }
}
thread_local! {static SIGNAL_WAITS:RefCell<Vec<std::rc::Weak<SignalState>>>=const{RefCell::new(Vec::new())};}
/// Main-thread, weak-provider future. Drop disconnects without retaining a Node.
pub struct SignalWait {
    signal: godot::builtin::Signal,
    callable: godot::builtin::Callable,
    state: Rc<SignalState>,
}
impl Future for SignalWait {
    type Output = Result<godot::builtin::VarArray, SignalWaitError>;
    fn poll(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Self::Output> {
        if !self.state.finished.get()
            && Gd::<godot::classes::Object>::try_from_instance_id(self.state.provider).is_err()
        {
            self.state.complete(Err(SignalWaitError::ProviderFreed));
        }
        if let Some(result) = self.state.result.borrow_mut().take() {
            Poll::Ready(result)
        } else {
            *self.state.waker.borrow_mut() = Some(cx.waker().clone());
            Poll::Pending
        }
    }
}
impl Drop for SignalWait {
    fn drop(&mut self) {
        self.state.finished.set(true);
        self.state.waker.borrow_mut().take();
        if self.signal.object().is_some() && self.signal.is_connected(&self.callable) {
            self.signal.disconnect(&self.callable);
        }
    }
}
pub fn wait_signal(signal: godot::builtin::Signal) -> Result<SignalWait, SignalWaitError> {
    if !godot::init::is_main_thread() {
        return Err(SignalWaitError::WrongThread);
    }
    let provider = signal.object_id().ok_or(SignalWaitError::InvalidSignal)?;
    if signal.object().is_none() {
        return Err(SignalWaitError::InvalidSignal);
    }
    let state = Rc::new(SignalState {
        provider,
        finished: Cell::new(false),
        result: RefCell::new(None),
        waker: RefCell::new(None),
    });
    let receiver = state.clone();
    let callable =
        godot::builtin::Callable::from_fn("RustSignalWait", move |args: &[&Variant]| {
            receiver.complete(Ok(args.iter().map(|value| (*value).clone()).collect()));
            Variant::nil()
        });
    // Providers can emit from a Godot worker. Queue invocation on main before
    // touching Rc state or waking the main-thread future executor.
    if signal.connect_flags(
        &callable,
        godot::classes::object::ConnectFlags::ONE_SHOT
            | godot::classes::object::ConnectFlags::DEFERRED,
    ) != godot::global::Error::OK
    {
        return Err(SignalWaitError::ConnectFailed);
    }
    SIGNAL_WAITS.with(|waits| waits.borrow_mut().push(Rc::downgrade(&state)));
    Ok(SignalWait {
        signal,
        callable,
        state,
    })
}
pub(crate) fn frame() {
    // Never hold the registry borrow while waking; a wake may schedule more work.
    let waits = SIGNAL_WAITS.with(|slot| std::mem::take(&mut *slot.borrow_mut()));
    let mut retained = Vec::new();
    for weak in waits {
        if let Some(state) = weak.upgrade() {
            if !state.finished.get() {
                if Gd::<godot::classes::Object>::try_from_instance_id(state.provider).is_err() {
                    state.complete(Err(SignalWaitError::ProviderFreed));
                } else {
                    retained.push(Rc::downgrade(&state));
                }
            }
        }
    }
    SIGNAL_WAITS.with(|slot| slot.borrow_mut().extend(retained));
    HANDLES.with(|slot| slot.borrow_mut().retain(|_, handle| handle.is_pending()));
}
