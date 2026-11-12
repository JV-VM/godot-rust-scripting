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
