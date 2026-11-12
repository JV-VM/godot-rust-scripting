# Typed Rust script authoring

Marked file adapters can use typed declarations instead of maintaining separate method/type/dispatch lists. Ordinary Cargo modules stay unmarked and independent of Godot. Existing RustObjectScript/RustNodeScript implementations and declarative macros remain supported; use one authoring style per adapter.

```rust
// godot-rust-script
// godot-rust-base: Node3D
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export(range = "0,100,1", group = "Movement")]
    count: i64,
    #[export]
    target: Option<Gd<godot::classes::Node>>,
}

#[crate::rust_script(fields)]
impl Script {
    #[constructor]
    fn initialize(&mut self, #[default(7)] count: i64) -> Result<(), GString> {
        self.count = count;
        Ok(())
    }
    #[func]
    fn add(&mut self, value: i64, #[default(2)] times: i64) -> i64 {
        self.count += value * times;
        self.count
    }
    #[signal]
    fn changed(value: i64) {}
    #[constant]
    const LIMIT: i64 = 100;
    #[callback]
    fn ready(&mut self, owner: &mut Gd<godot::classes::Object>) {
        let _node = crate::bridge::owner_as::<godot::classes::Node3D>(owner);
    }
}
```

`fields` delegates Inspector metadata/storage to RustScriptProperties. `tool` opts into editor execution. Field export options are range, hint, hint_string, category, group and read_only. The default SDK export metadata is retained for nullable objects and typed containers; custom hints override it explicitly. read_only constrains the Inspector, while storage restoration still writes the field. Private/nonexported fields remain ordinary Rust data; override the legacy state hooks when they need migration.

`#[func]` instance methods generate dispatch and reflected types from their signature. Methods without self are statics, available through the documented Script resource `invoke_static` API. `#[owner] owner: &mut Gd<NativeClass>` injects a checked native owner and does not appear in the Godot argument list. Callbacks use the existing fast-path trait ABI, including `&mut Gd<Object>`; use owner_as in their body. Async, generic, consuming-self and unsafe exported methods are rejected; put those implementations in helpers or pure crates.

`#[default(expr)]` supplies trailing defaults with the Rust parameter's type. The plug-in fills them during dispatch and publishes them in Script dictionaries. **Native MethodInfo defaults remain disabled for the pinned Godot ABI limitation.** This is not native-default metadata parity. Too few/many arguments and failed conversions return corresponding Godot call-error categories. The bindings expose the category, not a full error argument-index/expected-type payload.

Signal declarations have an empty body, no self and no return value. The Signals dock can create a handler when a typed adapter is active. Godot appends a `#[crate::rust_handlers] impl Script` block. The build helper passes its signatures to the primary attribute without moving source lines; runtime dispatch calls the inherent Rust methods directly. Existing legacy handlers can still be connected, but automatic generation requires migrating that adapter to the typed API. Never edit the generated Cargo mirrors.

Saved native changes still require a new game process/editor restart. rust-analyzer sees inherent handler methods immediately; generated dispatch is refreshed by the next build. Conditional reflected declarations are rejected to avoid advertising methods compiled out by cfg; put feature/target logic in method bodies or pure libraries.

See the [integration plan](NATIVE_INTEGRATION_PLAN.md), [full contract matrix](SCRIPT_CONTRACT_MATRIX.md) and source-bound qualification evidence for coverage and remaining gaps. The authoring smoke test builds an unrelated adapter plus a Godot-free crate and verifies reflection, argument errors, defaults, signals/handlers, static calls, construction, typed owners, nil and container properties in Godot.

## Native callbacks and futures

Use `#[virtual_method] fn _get_tooltip(&mut self, point: Vector2) -> GString { ... }` for a Control virtual, or another Variant-representable native signature from the pinned catalog. Base class, arity and argument/return types are validated before instantiation. Object inputs allow a safe broader native class and outputs a narrower one. Raw-pointer hooks need a dedicated ABI and are rejected. Actual native event delivery remains a per-class qualification requirement.

Node lifecycle/frame/input, GUI input, notifications and property protocol have dedicated trait hooks; use `#[callback]` with their exact existing signatures. Non-Node classes can have identically named virtuals with different signatures: AnimationNode `_process` has four arguments and a float return, and uses generic dispatch rather than Node frame processing. There is no new scheduler or name lookup added to the individual Node callback path.

`async_scope::wait_signal(signal)` returns a main-thread future with weak provider identity. The connection is deferred/one-shot, so emission from a Godot worker also resolves with Variant arguments on main; provider destruction resolves with ProviderFreed. Dropping/cancelling the future disconnects and releases its waker. Keep it in an owner-bound AsyncScope to cancel on owner destruction. Pool computations remain owned Send data, never live scene references.

For custom dynamic property hooks, omit the `fields` delegation option and explicitly delegate the ScriptFields operations you want to combine with custom behavior. Do not declare duplicate trait methods alongside generated `fields` hooks. Metadata/Default/conversion providers must be pure even for non-tool scripts. Constructors support void or Result returns; native attachment/restoration and required-argument limitations are defined in [persistence/loading](PERSISTENCE_AND_LOADING.md).
