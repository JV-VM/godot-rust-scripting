use std::cell::{Cell, RefCell};
use std::sync::atomic::{AtomicBool, Ordering};

use godot::builtin::{AnyDictionary, Array, VarDictionary};
use godot::classes::{EngineDebugger, ScriptLanguage};
use godot::prelude::*;

use crate::bridge::RustNodeScript;
use crate::language;

#[derive(Clone)]
pub struct Frame {
    pub path: String,
    pub method: String,
    pub line: i32,
    pub locals: Vec<(String, Variant)>,
    pub members: Vec<(String, Variant)>,
    pub(crate) owner: Option<crate::dispatch_state::OwnerStamp>,
}

thread_local! {
    static FRAMES: RefCell<Vec<Frame>> = const { RefCell::new(Vec::new()) };
    static FRAME_IDS:RefCell<Vec<u64>>=const {RefCell::new(Vec::new())};
    static NEXT_FRAME:Cell<u64>=const {Cell::new(0)};
    static UNWIND_STACK: RefCell<Vec<Frame>> = const {RefCell::new(Vec::new())};
    static LAST_FAILURE: RefCell<(String,Vec<Frame>)> = const {RefCell::new((String::new(),Vec::new()))};
}

static ACTIVE_FOR_FRAME: AtomicBool = AtomicBool::new(false);

/// Sample Godot's debugger state on script creation and once per language frame.
pub fn refresh_active() {
    ACTIVE_FOR_FRAME.store(EngineDebugger::singleton().is_active(), Ordering::Release);
}

pub fn is_active_for_frame() -> bool {
    ACTIVE_FOR_FRAME.load(Ordering::Acquire)
}

pub struct FrameGuard {
    id: Option<u64>,
    _main_thread: std::marker::PhantomData<std::rc::Rc<()>>,
}

impl FrameGuard {
    pub fn inactive() -> Self {
        Self {
            id: None,
            _main_thread: std::marker::PhantomData,
        }
    }
    pub fn enter(frame: Frame) -> Self {
        if !godot::init::is_main_thread() || !is_active_for_frame() {
            return Self::inactive();
        }
        let id = NEXT_FRAME.with(|next| {
            let id = next.get().wrapping_add(1);
            next.set(id);
            id
        });
        FRAME_IDS.with(|ids| ids.borrow_mut().push(id));
        FRAMES.with(|frames| {
            if frames.borrow().is_empty() {
                UNWIND_STACK.with(|old| old.borrow_mut().clear());
            }
            frames.borrow_mut().push(frame);
        });
        let mut debugger = EngineDebugger::singleton();
        let debugger_depth =
            debugger.is_active() && debugger.get_lines_left() > 0 && debugger.get_depth() >= 0;
        if debugger_depth {
            let depth = debugger.get_depth();
            debugger.set_depth(depth + 1);
        }
        Self {
            id: Some(id),
            _main_thread: std::marker::PhantomData,
        }
    }
}

impl Drop for FrameGuard {
    fn drop(&mut self) {
        let Some(id) = self.id else { return };
        let Some(position) =
            FRAME_IDS.with(|ids| ids.borrow().iter().position(|candidate| *candidate == id))
        else {
            return;
        };
        if std::thread::panicking() {
            FRAMES.with(|frames| {
                UNWIND_STACK.with(|saved| {
                    if frames.borrow().len() > saved.borrow().len() {
                        *saved.borrow_mut() = frames.borrow().iter().map(failure_frame).collect();
                    }
                })
            });
        }
        if is_active_for_frame() {
            let mut debugger = EngineDebugger::singleton();
            if debugger.get_lines_left() > 0 && debugger.get_depth() >= 0 {
                let depth = debugger.get_depth();
                debugger.set_depth(depth - 1);
            }
        }
        FRAMES.with(|frames| {
            frames.borrow_mut().remove(position);
        });
        FRAME_IDS.with(|ids| {
            ids.borrow_mut().remove(position);
        });
    }
}

pub fn has_breakpoint(path: &str, line: i32) -> bool {
    if line <= 0 {
        return false;
    }
    let debugger = EngineDebugger::singleton();
    debugger.is_active() && debugger.is_breakpoint(line, &StringName::from(path))
}

#[allow(dead_code)]
pub fn is_active() -> bool {
    EngineDebugger::singleton().is_active()
}

/// Called by `rust_breakpoint!()` at an explicit Rust source line.
#[allow(dead_code)] // Script modules opt in to this macro individually.
pub fn checkpoint(line: i32) {
    line_checkpoint(line);
}

#[allow(dead_code)] // Invoked by generated script mirrors when valid scripts are present.
pub fn checkpoint_state(line: i32, behavior: &dyn RustNodeScript, locals: Vec<(String, Variant)>) {
    if !godot::init::is_main_thread() {
        return;
    }
    if !is_active_for_frame() {
        return;
    }
    let snapshot = members(behavior);
    FRAMES.with(|frames| {
        if let Some(frame) = frames.borrow_mut().last_mut() {
            frame.locals = locals;
            frame.members = snapshot;
        }
    });
    line_checkpoint(line);
}

/// Called at each compiled source statement in debug builds.
pub fn line_checkpoint(line: i32) {
    if !godot::init::is_main_thread() {
        return;
    }
    if !is_active_for_frame() {
        return;
    }
    let path = FRAMES.with(|frames| {
        let mut frames = frames.borrow_mut();
        let frame = frames.last_mut()?;
        frame.line = line;
        Some(frame.path.clone())
    });
    let Some(path) = path else { return };
    let mut debugger = EngineDebugger::singleton();
    let mut should_break = false;
    if debugger.get_lines_left() > 0 {
        if debugger.get_depth() <= 0 {
            let lines_left = debugger.get_lines_left();
            debugger.set_lines_left(lines_left - 1);
        }
        should_break = debugger.get_lines_left() <= 0;
    }
    if debugger.is_breakpoint(line, &StringName::from(path.as_str())) {
        should_break = true;
    }
    if should_break {
        break_now();
    }
    debugger.line_poll();
}

pub fn break_now() {
    if !godot::init::is_main_thread() {
        return;
    }
    if let Some(language) = language() {
        let language = language.upcast::<ScriptLanguage>();
        EngineDebugger::singleton().script_debug(&language);
    }
}

pub fn level_count() -> i32 {
    frames().len() as i32
}

pub fn frame(level: i32) -> Option<Frame> {
    if level < 0 {
        return None;
    }
    frames().into_iter().rev().nth(level as usize)
}

pub(crate) fn instance(level: i32) -> godot::meta::conv::RawPtr<*mut std::ffi::c_void> {
    // Do not inspect thread-local frames from another engine thread.
    if godot::init::is_main_thread() {
        if let Some(instance) = frame(level)
            .and_then(|f| f.owner)
            .and_then(crate::ownership::instance_for_stamp)
        {
            return instance;
        }
    }
    unsafe { godot::meta::conv::RawPtr::null() }
}

pub fn values(level: i32, members: bool) -> AnyDictionary {
    let mut result = VarDictionary::new();
    if let Some(frame) = frame(level) {
        let items = if members { frame.members } else { frame.locals };
        let mut names = PackedStringArray::new();
        let mut values = Array::<Variant>::new();
        for (name, value) in items {
            names.push(name.as_str());
            values.push(&value);
        }
        result.set(if members { "members" } else { "locals" }, &names);
        result.set("values", &values);
    }
    result.upcast_any_dictionary()
}

pub fn expression(level: i32, name: &str) -> Option<GString> {
    let frame = frame(level)?;
    frame
        .locals
        .into_iter()
        .chain(frame.members)
        .find_map(|(key, value)| (key == name).then(|| value.stringify()))
}

pub fn stack_info() -> Array<AnyDictionary> {
    let mut result = Array::new();
    {
        for frame in frames().iter().rev() {
            let mut info = VarDictionary::new();
            info.set("file", frame.path.as_str());
            info.set("func", frame.method.as_str());
            info.set("line", frame.line);
            result.push(info.upcast_any_dictionary());
        }
    }
    result
}

/// Metadata snapshots contain no borrow of the running behavior.
pub fn members(behavior: &dyn RustNodeScript) -> Vec<(String, Variant)> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        crate::properties::values(behavior, &crate::properties::list(behavior), false)
            .into_iter()
            .map(|(name, value)| (name.to_string(), value))
            .collect()
    }))
    .unwrap_or_default()
}

fn frames() -> Vec<Frame> {
    let current = FRAMES.with(|frames| {
        frames
            .borrow()
            .iter()
            .filter(|frame| frame.line > 0)
            .cloned()
            .collect::<Vec<_>>()
    });
    current
}
pub fn error() -> GString {
    LAST_FAILURE.with(|failure| GString::from(&failure.borrow().0))
}
/// Clear retained error snapshots explicitly; ordinary frames always take precedence.
#[allow(dead_code)]
pub fn clear_error() {
    LAST_FAILURE.with(|failure| *failure.borrow_mut() = (String::new(), Vec::new()));
    UNWIND_STACK.with(|frames| frames.borrow_mut().clear());
}
pub(crate) fn panic_text(payload: &(dyn std::any::Any + Send)) -> String {
    let text = crate::runtime::panic_text(payload).to_owned();
    record_error(&text);
    text
}
// Avoid invoking arbitrary Object formatting or retaining engine references while unwinding.
fn failure_frame(frame: &Frame) -> Frame {
    fn values(values: &[(String, Variant)]) -> Vec<(String, Variant)> {
        values
            .iter()
            .map(|(name, value)| {
                let value = if matches!(
                    value.get_type(),
                    VariantType::NIL
                        | VariantType::BOOL
                        | VariantType::INT
                        | VariantType::FLOAT
                        | VariantType::STRING
                ) {
                    value.clone()
                } else {
                    Variant::nil()
                };
                (name.clone(), value)
            })
            .collect()
    }
    Frame {
        path: frame.path.clone(),
        method: frame.method.clone(),
        line: frame.line,
        locals: values(&frame.locals),
        members: values(&frame.members),
        owner: None, // Retained panic snapshots must not expose native instances.
    }
}
pub fn record_error(message: &str) {
    if !godot::init::is_main_thread() {
        return;
    }
    let mut frames = UNWIND_STACK.with(|saved| std::mem::take(&mut *saved.borrow_mut()));
    if frames.is_empty() {
        frames = FRAMES.with(|frames| frames.borrow().iter().map(failure_frame).collect());
    }
    frames.retain(|frame| frame.line > 0);
    LAST_FAILURE.with(|failure| *failure.borrow_mut() = (message.to_owned(), frames));
}
/// Submission location, plain Rust data: safe to pass to a worker, never a Gd.
#[derive(Clone, Debug)]
pub struct Origin {
    pub path: String,
    pub method: String,
    pub line: i32,
    owner: Option<crate::dispatch_state::OwnerStamp>,
}
impl Origin {
    pub fn capture() -> Option<Self> {
        if !godot::init::is_main_thread() || !is_active_for_frame() {
            return None;
        }
        FRAMES.with(|frames| {
            frames.borrow().last().map(|f| Self {
                path: f.path.clone(),
                method: f.method.clone(),
                line: f.line,
                owner: f.owner,
            })
        })
    }
    pub fn enter(&self, suffix: &str) -> FrameGuard {
        FrameGuard::enter(Frame {
            path: self.path.clone(),
            method: format!("{} [{suffix}]", self.method),
            line: self.line,
            locals: Vec::new(),
            members: Vec::new(),
            owner: self.owner,
        })
    }
    pub fn label(&self) -> String {
        format!("{}:{}::{}", self.path, self.line, self.method)
    }
}
/// Add a frame for a helper without borrowing self. Keep its guard in a local binding.
#[allow(dead_code)]
pub fn scope(method: &str, line: i32, locals: Vec<(String, Variant)>) -> FrameGuard {
    let Some(origin) = Origin::capture() else {
        return FrameGuard::inactive();
    };
    FrameGuard::enter(Frame {
        path: origin.path,
        method: method.into(),
        line,
        locals,
        members: Vec::new(),
        owner: origin.owner,
    })
}
pub(crate) fn layer(
    path: &str,
    method: &str,
    line: i32,
    behavior: &dyn RustNodeScript,
) -> FrameGuard {
    if !is_active_for_frame() {
        return FrameGuard::inactive();
    }
    let same = FRAMES.with(|frames| {
        frames.borrow().last().is_some_and(|f| {
            f.path == path && f.method.trim_start_matches('_') == method.trim_start_matches('_')
        })
    });
    if same {
        return FrameGuard::inactive();
    }
    let locals = FRAMES.with(|frames| {
        frames
            .borrow()
            .last()
            .map(|f| f.locals.clone())
            .unwrap_or_default()
    });
    FrameGuard::enter(Frame {
        path: path.into(),
        method: method.into(),
        line,
        locals,
        members: members(behavior),
        owner: Origin::capture().and_then(|origin| origin.owner),
    })
}

/// Owned snapshot of the latest caught failure, separate from the current stack.
#[allow(dead_code)]
pub fn last_failure_stack() -> Vec<Frame> {
    LAST_FAILURE.with(|failure| failure.borrow().1.clone())
}

#[allow(dead_code)]
pub fn scope_at(path: &str, method: &str, line: i32, locals: Vec<(String, Variant)>) -> FrameGuard {
    if !godot::init::is_main_thread() || !is_active_for_frame() {
        return FrameGuard::inactive();
    }
    FrameGuard::enter(Frame {
        path: path.into(),
        method: method.into(),
        line,
        locals,
        members: Vec::new(),
        owner: Origin::capture().and_then(|origin| origin.owner),
    })
}

/// A suspended future must never leave scope frames installed between polls.
pub(crate) struct PollBoundary(usize);
impl PollBoundary {
    pub(crate) fn enter() -> Self {
        Self(FRAMES.with(|frames| frames.borrow().len()))
    }
}
impl Drop for PollBoundary {
    fn drop(&mut self) {
        let removed = FRAMES.with(|frames| {
            let mut frames = frames.borrow_mut();
            let removed = frames.len().saturating_sub(self.0);
            frames.truncate(self.0);
            removed
        });
        FRAME_IDS.with(|ids| ids.borrow_mut().truncate(self.0));
        if removed == 0 || !is_active_for_frame() {
            return;
        }
        let mut debugger = EngineDebugger::singleton();
        if debugger.get_lines_left() > 0 && debugger.get_depth() >= 0 {
            let depth = debugger.get_depth();
            debugger.set_depth(depth - removed as i32);
        }
    }
}
