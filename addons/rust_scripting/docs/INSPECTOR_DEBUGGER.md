# Dynamic Inspector and debugger contracts — 0.1.7-rc.4

This candidate extends the Rust scripting contract on Godot 4.7.2. It does not provide native library hot replacement or arbitrary native Rust expression evaluation. Marked Rust adapters and ordinary Rust Cargo libraries keep the distinction in [Rust file types](RUST_FILE_TYPES.md).

## Inspector properties

`RustObjectScript` / `RustNodeScript` now has these optional hooks:

| Hook | Contract |
| --- | --- |
| `exported_properties()` | Ordered static fields and default Variants; `rust_script_properties!` generates these and typed getters/setters. |
| `property_info(name)` | Static field type, hint, hint string, class and usage. |
| `dynamic_properties()` | Owned `Vec<PropertyInfo>` with runtime names. Metadata with the same name replaces the static description; other fields append in order. Implement getters/setters for these names. |
| `property_list_revision()` | A monotonically changing schema revision. The dispatcher compares it before and after setters, including queued setters, and refreshes after releasing the behavior. Ordinary frame callbacks do not poll this hook. |
| `property_revert(name)` | `Some(default)` enables Godot's native revert API; `Some(Variant::nil())` is a valid nil default. `None` means no revert. Default implementation uses static exported defaults. |
| `validate_property(info)` | Modify native inherited metadata and return true. This maps to Godot's `_validate_property`; it is not a second validation pass over dynamic script fields. |

When a callback changes the schema, call `crate::bridge::notify_properties_changed(owner)`. It marks metadata dirty and publishes `property_list_changed` after the exclusive behavior lease ends. This also works with experimental batching. Calling the native `owner.notify_property_list_changed()` while leased exposes the previous cached list to nested readers; use the bridge helper to publish the new schema safely.

A setter only needs to bump its schema revision. A callback needs the explicit notification; incrementing the revision alone does not cause per-frame polling. Changing a value without changing its schema does not require a list notification.

```rust
use godot::register::info::PropertyInfo;
// Inside impl RustObjectScript for Script:
fn dynamic_properties(&self) -> Vec<PropertyInfo> {
    (0..self.count)
        .map(|index| PropertyInfo::new_export::<i64>(&format!("entry_{index}")))
        .collect()
}
fn property_list_revision(&self) -> u64 { self.schema_revision }
fn property_revert(&self, name: &str) -> Option<Variant> {
    name.strip_prefix("entry_")
        .and_then(|index| index.parse::<usize>().ok())
        .filter(|index| *index < self.count)
        .map(|_| 0_i64.to_variant())
}
```

This fragment assumes `count: usize`, `schema_revision: u64` and matching `get_property` / `set_property` implementations. The complete executable fixture is [inspector_contract_sources.py](../tests/inspector_contract_sources.py). It includes range hints, a read-only computed field, native-property validation and editor tool execution.

Metadata refresh replaces the property list and revert cache together. A metadata provider panic keeps the previous cache; fix the provider and request refresh again. Reentrant notifications coalesce through a weak generation-bound deferred callback. Metadata refresh does not replace the behavior or invalidate its owner/task generation. A source-revision replacement still follows the separate state-restoration contract.

In script inheritance, the most-derived declaration owns a field's getter, setter, metadata and revert value. A rejected child setter does not silently write the parent's same-named field. Base-to-child order determines the combined list. Setters/getters remain responsible for validating values and keeping declared names/types consistent.

## Storage, scenes and Resources

`PropertyUsageFlags::STORAGE` controls persistence; `EDITOR` controls visibility. A computed field can be visible without being stored. Stored dynamic values use the same ordered list as Inspector metadata. Put schema-controlling fields before fields that depend on them, so loading restores the schema before its values. For more complicated schemas, implement an explicit restoration policy.

Default `save_state()` now includes stored dynamic fields. Custom private-state snapshots still require overriding `save_state` / `restore_state`. Godot scene/Resource serialization and a native behavior revision snapshot are different operations. Use `is_editor_tool()` for editor-executed behavior; non-tool adapters remain inert in the editor.

Validation covers `PackedScene` → `.tscn` → instantiated node, `.tres` and `.res` Resource round trips with cache bypass, and nested Resource references in both Rust→GDScript and GDScript→Rust directions. Typed GDScript arrays preserve their element type. It also exercises the actual `EditorInspector`, dynamic controls and `EditorUndoRedoManager` undo/redo in a headless editor. This is not a claim that every Inspector widget, click path, container type or cyclic Resource graph has been tested.

See Godot's [Object property API](https://docs.godotengine.org/en/4.7/classes/class_object.html), [PropertyUsageFlags](https://docs.godotengine.org/en/4.7/classes/class_%40globalscope.html#enum-globalscope-propertyusageflags) and [ResourceSaver](https://docs.godotengine.org/en/4.7/classes/class_resourcesaver.html).

## Debugger frames and snapshots

Run through the Godot editor debugger or `--debug`. Debug builds insert line checkpoints into supported synchronous script callbacks and inherent Rust methods. Automatic checkpoints contain no `self` borrow. Futures and closures keep independent captures; their bodies are not automatically instrumented. Release builds do not insert automatic line checkpoints.

Inherited dispatch supplies the source path of the layer actually running. Placeholder dispatch frames without a source line are omitted from the displayed stack. Native notifications and typed class callbacks have frames; typed callback arguments and exported/dynamic members are captured before execution.

The debugger is a snapshot interface. Automatic checkpoints track location; they do not discover every Rust local or recapture members on every line. Capture current values explicitly at a safe borrow boundary:

```rust
let amount = 42_i64;
crate::rust_breakpoint!(self; amount);
// Set a Godot breakpoint on this or a following compiled statement.
```

The macro updates the current frame's members and named locals, then checks Godot's breakpoint/stepping state. It does not force an unconditional pause. Calling `rust_breakpoint!()` without arguments only updates the source line. Do not capture `self` while another field borrow remains active.

For a helper, keep a scope guard until it returns:

```rust
let _scope = crate::rust_debug_scope!("calculate"; amount);
// Use an explicit path when the helper belongs to another source file:
let _scope = crate::rust_debug_scope!("res://core/src/math.rs", "calculate"; amount);
```

Use either form as appropriate, not both for the same call. In an ordinary Cargo library, this macro is available only if that crate explicitly integrates the bridge; a pure library should normally remain independent and use a native Rust debugger. The explicit-path form supports bridge-aware modules. Functions not instrumented by the script mirror need explicit checkpoints as well. There is no automatic DWARF/LLDB/GDB integration or arbitrary Rust expression interpreter here. Godot's variable/expression interface sees captured Variants and names; it cannot inspect arbitrary native stack memory.

Frame guards restore stack/depth on normal return and unwind. Guards have identities so dropping one out of order does not pop another frame. Async poll boundaries discard scope frames before returning Pending; create a fresh scope after an await if you need a new helper snapshot. A scope guard does not represent a native stack preserved across suspension. Step-out decrements frames that were already active when stepping began, fixing a missed return-to-caller pause. The independent TCP probe uses Godot's real remote debugger protocol, installs breakpoints through it, and verifies inherited source/line, a captured local, next, step, out and continue. See [remote_debug_probe.py](../tests/remote_debug_probe.py) and Godot's [EngineDebugger API](https://docs.godotengine.org/en/4.7/classes/class_enginedebugger.html).

## Panics, tasks and shutdown

Caught main-thread panics retain error text and an owned last-failure stack. `debug::error()` and `debug::last_failure_stack()` expose that snapshot to Rust diagnostics; `debug::clear_error()` clears it. `ScriptLanguageExtension.debug_get_error` returns the retained error text. The current-stack hooks report only the current active stack, so later unrelated errors are not attributed to an old Rust failure. Last-failure non-scalar values are replaced by nil to avoid retaining engine objects or transient physics contexts, or invoking Object formatting during unwind. These are snapshots, not editable live references.

A panic restores behavior ownership and frame guards. It does not undo gameplay mutations already performed, engine API calls or side effects. Fallible domain operations still need their own transactional/error policy. The required panic strategy remains `unwind`.

Worker submission records a plain-data source origin when the debugger is active. A worker panic becomes `TaskError::WorkerPanicked`; `PoolTask::diagnostic()` contains its message and submission site. Reaping reports it once on the main thread, including for a dropped handle. Workers do not manipulate Godot debugger stacks or receive a `Gd` through this context. Worker CPU instructions cannot be stepped through this integration.

`AsyncScope` captures its submission origin, restores a frame while polling on the main thread, catches panics and preserves that context. Captured async locals still need explicit support; awaiting does not preserve an arbitrary native stack. Existing cancellation and owner-lifetime rules remain in [runtime safety](SAFETY_WORKERS_CALLBACKS.md).

## Reproduce the evidence

From the standalone repository:

```bash
export GODOT_BIN=/path/to/Godot-4.7.2
export CARGO_TARGET_DIR=/outside/project/cargo-cache
export RUST_EDITOR_INTEGRATION_DIR=/outside/project/new-evidence-directory
# Optional: include an exported Linux release run.
export GODOT_EXPORT_RELEASE_TEMPLATE=/path/to/4.7.2/linux_release.x86_64
python3 addons/rust_scripting/tests/editor_integration_smoke.py
```

The suite packages the add-on, copies it to an unrelated project with spaces in its path, builds it, imports it, runs per-node and batched Inspector/serialization probes, starts the real EditorInspector/undo probe, and runs local and TCP debugger probes. With the matching release template it exports and runs the serialization/recovery probe as a game. Evidence is local Linux x86_64; the CI definition includes the suite but remote CI/platform execution is not implied.

Native Rust changes still need a new game process or an editor build/restart. Batching remains experimental. See [export coverage](EXPORTING.md) and [release gates](ROADMAP.md).

## Native script instance identity

`_debug_get_stack_level_instance` returns the SDK factory's exact opaque engine instance, not its Rust userdata, an object ID or a cast `Gd`. A frame captures a plain owned owner/instance/revision stamp. On a main-thread query it resolves through weak state, validates generation and object liveness, and rejects queued deletion. Detach clears the pointer before unbinding; a replacement instance on the same owner has a new serial. Refresh invalidates previously captured origins even when the C++ instance stays the same. Worker origins remain `Send + Sync` plain data; they cannot resolve engine pointers from worker threads. Panic snapshots retain no native instance.

Run the independent native test with `python3 addons/rust_scripting/tests/debug_instance_smoke.py --output /outside/project/debug-instance`. `GODOT_BIN` must point to the pinned executable. It covers invalid levels, live/detached/replaced/refreshed/freed/queued identities, then drives the real TCP debugger and requires its native `self` variable. This adds no pointer lookup to ordinary callbacks while the debugger is inactive.
