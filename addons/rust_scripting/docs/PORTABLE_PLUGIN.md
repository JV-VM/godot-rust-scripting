# Portable Rust scripting contracts

This add-on belongs in any compatible Godot project; it does not require the originating game's scenes or Cargo libraries. The source-only packager strips marked project dependencies, generated bridges, caches and native build artifacts. The installer and each test create their own project-specific native library. Godot 4.7 and Rust 1.94+ are required; the current regression environment uses Godot 4.7.2, Rust/Cargo 1.99.1 and exact godot bindings 0.5.5.

## Parameterized objects

`Default` remains the Rust construction baseline. The explicit `Script.instantiate(arguments)` API creates a detached engine object, attaches the marked Rust script, validates/fills arguments and invokes `initialize` once. This factory phase is not automatically run for existing nodes receiving `set_script`, scene/resource deserialization, or editor placeholders. Those paths retain Default and ordinary Godot callbacks.

```rust
// godot-rust-script
// godot-rust-base: Resource
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript, ScriptMethod};
#[derive(Default)]
pub struct Script { value: i64 }
impl RustObjectScript for Script {
    crate::rust_script_properties!(value: i64);
    fn constructor(&self) -> ScriptMethod {
        ScriptMethod { name: "_init", arguments: &["value"] }
    }
    fn method_argument_types(&self, _name: &str) -> Vec<VariantType> {
        vec![VariantType::INT]
    }
    fn initialize(&mut self, _owner: &mut Gd<Object>, args: &[&Variant]) -> Result<(), GString> {
        self.value = args[0].to();
        if self.value < 0 { return Err("value must be nonnegative".into()); }
        Ok(())
    }
}
```

After building Rust and starting a new game process:

```gdscript
var script = load("res://data.rs")
var data = script.instantiate([42])
if data == null:
    push_error("Rust construction failed; inspect diagnostics")
else:
    print(data.get("value"))
```

`method_default_arguments("_init")` supplies trailing constructor defaults. Type and arity errors return nil before allocation; initialization failures discard the candidate, including manual-memory Nodes. A private one-shot entry prevents double initialization. In inheritance, ancestors initialize with their defaults before the child receives the provided arguments. A required ancestor argument without a default causes failure. Non-tool factories are blocked in the editor. Constructors should initialize Rust fields and native base properties; the object is not inside the scene tree yet.

## Explicit static calls

Declare `static_methods() -> Vec<ScriptMethod>` and `call_static(&self, name, args) -> Option<Variant>`. Argument types/defaults and return metadata use the same named hooks as instance methods. From Godot:

```gdscript
var result = script.invoke_static("multiply", [6, 3])
var signatures = script.get_static_method_list()
```

The hook runs on a temporary default behavior rather than a particular attached object's state. Keep Default and metadata hooks stable and free of game side effects. ScriptExtension has no generic static-call virtual, so this does not advertise automatic `SomeRustClass.multiply()` syntax or change `_has_static_method` to make an unsupported promise. Rust associated functions continue to work normally within Cargo code. Invalid/undeclared static calls return nil with diagnostics; inspect logs when nil is also a valid method result.

## Reentrancy and destruction

Rust callbacks borrow `&mut self`. Tree entry/exit, input and Object notifications that reenter that same behavior are queued and delivered when the outer callback returns. Both per-node and batch paths drain the same queue. Delivery and queue capacity are bounded at 128 events; overflow is diagnosed. A panic discards pending events, restores the behavior and reports the failure. Detaching the script clears its pending events.

These events observe the object at delivery time: an exit event deferred by a reentrant `remove_child` may see a Node that is already outside the tree. This is intentionally different from synchronous GDScript reentrancy. Rust method calls needing an immediate return are rejected during the active mutable borrow; use `try_call` to handle errors or `call_deferred` for later execution. Native Object/Node methods still fall through to Godot. Reentrant ready/frame/physics calls are rejected under the synchronous-call policy; they are not part of the queued tree entry/exit contract. Declared method names must remain stable for a compiled script revision.

Do not directly free or replace the script of its owner while a Rust callback is using it. Use `Node.queue_free()` or defer the operation until the call returns. In 0.1.7-rc.3, typed reentrant property writes are queued, and reads can opt into pre-callback snapshots with reentrant_property_snapshot. Without opt-in, reentrant Rust-property reads are rejected explicitly; signal payloads/deferred consumers remain alternatives. See [runtime safety contracts](SAFETY_WORKERS_CALLBACKS.md) for timing and serialization semantics. This policy avoids claiming arbitrary GDScript reentrancy or fixing the underlying engine/binding lifetime API.

Reference-counted objects are allowed to die when their count reaches zero. Tests check actual ObjectDB IDs after constructor failure; WeakRef alone can miss a zero-reference object incorrectly kept alive. AsyncScope remains tied to behavior lifetime and cancels on destruction; explicit cancellation on tree exit is optional. Existing scene-change and queued-deletion paths are exercised by the portable fixture.

## Multiplayer evidence

`rpc_config()` is passed to Godot and `methods()`/argument types supply script metadata. The portable regression launches a server and a client in separate Godot processes bound to loopback. It verifies typed payloads, remote sender identity, replies, a local authority call, rejected unauthorized calls and disconnection. Expected rejection errors are logged. This does not qualify Internet deployment, every transport mode/channel, scene replication, reconnect or RPC defaults for all Godot versions.

## Reproduce independently

```sh
GODOT_BIN=/path/to/godot \
CARGO_TARGET_DIR=/path/outside/project/cargo-cache \
RUST_PORTABLE_TEST_DIR=/path/outside/project/new-proof \
python3 addons/rust_scripting/tests/portable_smoke.py
```

Set `GODOT_EXPORT_RELEASE_TEMPLATE=/path/to/linux_release.x86_64` to also export and run the safety, factory and two-process network fixtures as a standalone release game. The export uses no manual `*.rs` include filter, exercising automatic source inclusion.

The proof directory must be new. The test packages the add-on, installs it into an unrelated project whose path includes spaces, builds it, and keeps safety/factory/server/client logs. Tests deliberately trigger errors to verify rejection, cleanup, restoration after a callback panic and the 128-event recursive delivery bound. No game-specific local dependency is included. `tests/contracts_smoke.py`, batching and clean-install regressions remain complementary gates.

The generated standalone repository contains `.github/workflows/validate.yml`, sourced from `ci/validate.yml`. Linux hosted validation has passed for the preceding candidate. The current [Linux qualification gate](LINUX_QUALIFICATION.md) adds repeated lifecycle/editor/archive campaigns and ties every result to the same source archive. Other platforms require their own runtime evidence. Publishing a release/tag is separate from passing this gate.
