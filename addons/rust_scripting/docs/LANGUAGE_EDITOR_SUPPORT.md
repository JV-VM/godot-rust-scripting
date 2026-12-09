# Rust scripts in Godot

This add-on registers a Godot 4.7 `ScriptLanguageExtension` named **Rust**. It creates `.rs` files through **Attach Script**, loads and saves them as `RustScript` resources, and runs compiled callbacks on nodes. Install it as described in the [add-on README](../README.md) before using this guide.

Only `.rs` files with the exact `// godot-rust-script` first line are Godot scripts. Ordinary unmarked Rust files remain Cargo source and are not attachable. See [Rust file types](RUST_FILE_TYPES.md) for the full distinction.

## Editor representation and node execution

The Rust name in **Attach Script**, file icons, source editor, templates, highlighting, rust-analyzer, and build dock describe and edit Rust files. They do not execute a node's `_process` callback. The current add-on has these distinct responsibilities:

| Responsibility | Implementation | Per-node callback cost? |
| --- | --- | --- |
| Editor controls and file presentation | [`plugin.gd`](../plugin.gd) plus editor-facing methods of [`RustScriptLanguage`](../rust/src/lib.rs) | No |
| Attachable script resource | [`RustScript`](../rust/src/script.rs), a `ScriptExtension` that stores source, reports methods, and creates instances for marked files | Instance creation, but not on every frame |
| Behavior on an attached node | `RustScriptInstance::call` in [`script.rs`](../rust/src/script.rs) for one-time lifecycle and custom calls; [`runtime.rs`](../rust/src/runtime.rs) for optional batched frame and physics callbacks | Per-node dispatch by default; batching is opt-in |
| Ordinary Rust modules and project crates | Cargo module trees and library dependencies | No Godot script dispatch unless an adapter calls them |

`ScriptLanguageExtension` and `ScriptExtension` are engine APIs, so they also exist while a game runs; calling them “editor representation” does not turn an attached script into editor-only data. When Godot attaches a marked `.rs` script to a node, `RustScript` creates a `RustScriptInstance`. Godot calls its `_ready` and custom methods. In game processes the compiled `process` and `physics_process` behaviors use per-node dispatch by default; the batch runtime can be selected through a project setting. The [measured callback overhead](PERFORMANCE.md#scriptinstance-boundary-and-frame-budgets-2026-10-25) belongs to node execution, not to icons, highlighting, or rust-analyzer.

Keeping the `.rs` file attachable retains one `ScriptInstance` per object for exported properties, methods, state, and lifecycle. The batch runtime shares that same Rust behavior value and calls its frame methods directly. Godot still enters each node's `ScriptInstance` for enabled frame methods; that entry returns without dispatching the behavior while the manager owns it. This preserves normal `set_process(false)` and `set_physics_process(false)` behavior, but removes the prior claim that batching eliminates every per-node engine entry. The native manager is inserted automatically; scenes do not need to replace their node types.

## Batched runtime scheduling

When batching is enabled, the first marked Rust script that enters a running scene creates one native `RustBatchRuntime` under the scene root. `RustScriptInstance` stores its behavior in shared Rust state and registers a weak handle with the manager. The manager's `process` and `physics_process` each traverse a cached list of active script instances, invoking their compiled `RustNodeScript` methods directly. It sorts by `process_priority` or `process_physics_priority`, then by tree order; `SceneTree.tree_changed` invalidates the list. Adding, freeing, or temporarily removing a node is handled without holding that script instance alive. The manager uses `PROCESS_MODE_ALWAYS` and checks each participant's `can_process()` so pause modes still apply.

The setting `rust_scripting/batch_callbacks = true` opts into batching; an absent or false setting uses per-node behavior dispatch. Set it before running the scene. Sub-thread process groups are excluded from batching; script-instance access off the main thread is rejected. This exclusion does not establish support for running Rust script callbacks on scene subthreads. Use owned-data workers for parallel computation. After changing a node's process priority or thread group programmatically, call `get_tree().root.get_node("RustBatchRuntime").refresh_schedule()`. A participating node's processing flags remain user-controlled: `set_process(false)` or `set_physics_process(false)` stops that behavior, and `true` resumes it. Editor tool scripts retain the original path. A manually invoked `node.call("_process", delta)` on a batched participant follows the same no-op ScriptInstance path; use the per-node mode if manual callback invocation is required. Each node access inside a Rust behavior still calls the Godot API.

## Node, script, and engine ownership at runtime

“Node = data, script = flow, Godot = management” is a useful design guide, but it is not a strict division in Godot. A node also has native behavior, such as transform, physics, animation, and child management. A Rust script instance also owns per-node data in its `Script` struct. The engine owns the scene tree and decides when lifecycle callbacks run. [Godot's Node documentation](https://docs.godotengine.org/en/stable/classes/class_node.html) describes its processing rules, and [SceneTree](https://docs.godotengine.org/en/stable/classes/class_scenetree.html) manages the game loop.

| Piece | What it owns in this add-on | What it does |
| --- | --- | --- |
| Godot `Node` | Native node properties, hierarchy, transforms, physics or animation components | Supplies the actual scene object and its built-in methods |
| `RustScript` resource | `.rs` source, path, metadata, and a source revision | Represents the attachable script file; one resource can create separate instances for multiple objects |
| `RustScriptInstance` | One compiled `RustNodeScript` behavior and its Rust fields per attached object | Exposes script methods and properties to Godot and registers the frame behavior with the batch runtime |
| `SceneTree` and engine servers | Active scene, update order, node lifetime, rendering and physics systems | Schedule callbacks and apply requested changes through native APIs |

The runtime sequence is:

```text
Godot loads a scene and creates a native Node
  -> the Node receives a marked RustScript resource
  -> RustScript::instance_create_rawptr creates one RustScriptInstance for that Node
  -> Godot invokes RustScriptInstance::call for _ready and custom methods
  -> Godot invokes per-node RustNodeScript::process/physics_process by default
     (experimental opt-in batching instead uses RustBatchRuntime)
  -> the Rust behavior reads or changes the native Node through its owner: Gd<Object>
```

The engine calls [script methods through `ScriptInstance`](https://godot-rust.github.io/docs/gdext/master/godot/obj/script/trait.ScriptInstance.html), and Godot's [`Object.set_script()`](https://docs.godotengine.org/en/stable/classes/class_object.html#class-object-method-set-script) attaches and instantiates a script on an existing object. The callback receives the attached object as `Gd<Object>`; `bridge::owner_as<T>` can cast it to a known Godot node class when the behavior needs class-specific APIs. In this add-on, `rust_script_properties!` maps exported Inspector properties to fields on the per-node Rust `Script` value. Node properties such as a `Node3D` transform remain on the Godot object. A callback may read both kinds of state, compute a decision in ordinary Rust modules, and apply the result to the node. Attaching the same `.rs` resource to two nodes creates two independent Rust behavior values; it does not make them share one mutable `Script` struct.

Godot remains responsible for the scene tree and node ownership even when Rust calculates most of the behavior. The batch manager schedules the attached Rust behaviors within Godot's frame and physics callbacks; it does not replace the engine's physics or rendering systems. A pure Rust module has no direct scene-tree identity; an attached adapter must pass it data and apply its resulting decisions back to Godot.

The **Godot Node Adapter** template appears in the node's **Attach Script** dialog. Right-click a FileSystem folder and choose **Create... → Pure Rust Module...** to create an unmarked `.rs` file from the separate pure module template. **Rust dock → Tools → New Pure Module...** and **Project → Tools → New Pure Rust Module...** offer the same creation action.

The plugin registers `rs` as an editor text-file extension so ordinary Rust modules appear in the FileSystem dock. Godot routes `.rs` through its Script Editor as a language extension; the add-on supplies an inert editing wrapper for unmarked files so they can be opened and saved there. Only marked files are valid node scripts and can be attached to nodes.

Use **Sync Libraries** in the Rust dock to discover custom Cargo library crates under the project and add missing path dependencies to the add-on's Cargo manifest. The action preserves manual dependencies and updates only its generated entries; see [Connect the add-on to a custom library](RUST_FILE_TYPES.md#connect-the-add-on-to-a-custom-library).

Use **Rust dock → New Library** or **Project → Tools → New Pure Rust Library...** to create a new Cargo library inside an existing project folder. Enter a Rust crate name and parent folder; the add-on creates `Cargo.toml`, `src/lib.rs`, and `target/.gdignore`, connects the library to the bridge, and queues a build.

Use **Rust dock → Libraries** to choose a custom crate, add or remove its Cargo dependencies, or remove the crate from the active project. Library removal disconnects it from the bridge and archives its files beside the project so they can be recovered.

Both the FileSystem dock and Script Editor script list show separate icons for ordinary Rust modules and marked Godot Rust scripts. Scene tree nodes retain their native Godot class icons.

## Installation and first build

Close the Godot editor, extract the install ZIP outside the project, and run:

```bash
python3 install_rust_scripting.py /path/to/your/godot-project
```

On Windows, use `py install_rust_scripting.py C:\path\to\your\godot-project`. The installer copies the add-on, runs `rust/build_editor.py`, stages its output under `addons/rust_scripting/rust/staged/debug/`, and activates `rust_scripting.gdextension`. Build on the platform where you run Godot. A plain `cargo build` only updates the crate's `target/debug/`; the installer runs the staging helper as part of setup. To rebuild an installed add-on, run `python3 addons/rust_scripting/install_rust_scripting.py .` from the project root. Restart an already open editor after staging a new library.

For a fresh AssetLib installation, select the `-godot.zip` archive. It contains only `addons/rust_scripting/`, so an existing root-level `install_rust_scripting.py` does not conflict. For a direct copy, place `addons/rust_scripting/` inside the project. Enable **Rust Scripting** in **Project Settings → Plugins**. The release contains `rust_scripting.gdextension.template` rather than an active descriptor, so Godot does not try to load a missing library during import. On enable, the editor plugin runs the first Cargo build, stages its library, activates `rust_scripting.gdextension`, and restarts Godot to load the Rust language. Build errors appear in the Rust dock; after fixing one, press **Build Editor** to run `rust/build_editor.py` again. **Build Rust** compiles project scripts through the dock's regular Cargo diagnostics path. For an existing installation, follow the [upgrade guide](UPGRADING.md) before importing files.

**Build Editor** and **Build Rust** first try cached crates in Cargo offline mode, then retry with network access only if the cache lacks a dependency. If DNS is unavailable and the needed versions are cached, the build can still finish. If the cache is incomplete, restore access to crates.io or prefetch those dependencies on that machine. The Asset Store's `store.godotengine.org` connection error is separate from Cargo's `index.crates.io` error. See [troubleshooting](TROUBLESHOOTING.md) for recovery steps.

After that restart, **Attach Script → Language → Rust** offers **Node: Godot Node Adapter**. The plugin updates Godot's existing Attach Script dialogs if a new project created them before Rust registered, and selecting Rust enables **Use Template** when needed. Godot persists that option in Editor Settings. The editor can attach a valid new Rust script before its native behavior is compiled; the first build supplies that behavior. If the staged library exists but the Rust language did not load, the dock shows a restart action instead of claiming it is ready.

## Create and edit a script

1. Select a node, choose **Attach Script**, and select **Rust**.
2. Save the new `.rs` file. Keep the `// godot-rust-script` first line and the `Script` type generated by the template.
3. Implement `RustNodeScript` methods in the file. The example below shows a script with state.
4. Save in the Godot editor. The plugin builds in the background. Cargo errors and warnings appear as colored markers beside the affected lines in the Rust script editor; click one to open its entry in the **Rust** bottom dock. Double-click a dock entry to open its file at the reported line and column. Markers are hidden while the editor text differs from the source used for the build.
5. **Play** builds synchronously and stops the launch if compilation fails. A new game process loads the new library.
6. When the Rust dock says **Restart editor to load new Rust code**, use its button or **Project → Tools → Restart Editor for Rust**. The command builds once more before restarting. **Rust dock → Tools → Rollback Rust** restores the previous archived library; the same restart button then loads that version without rebuilding it.

Definition, hover/documentation, references, rename, quick fixes and formatting are asynchronous. Multi-file previews apply to guarded editor buffers with grouped undo/redo; Save All writes the changes. See [editor actions and edit integrity](EDITOR_ACTIONS.md) for cancellation, Unicode/CRLF, request limits, Cargo workspaces and measured UI tests.

Use **Rust dock → Tools → Format Rust** or **Project → Tools → Format Current Rust Script** to run `rustfmt` on the open editor buffer. The change stays in the script editor until you save it, so it can be undone before saving. `rustfmt` must be installed on the machine running the editor.

On Linux, Godot launched through Steam may run inside a container without `cc`. The Rust editor plugin detects that environment and uses the host GCC, libraries, and sysroot exposed under `/run/host` for Cargo builds.

The trait exposes `ready`, `process`, and `physics_process`. `owner` is the attached Godot object, available through godot-rust's `Gd<Object>` API. Each node instance gets its own Rust `Script` value, so Rust fields hold per-node state.

## CPU work on Godot worker threads

The Rust bridge exposes `crate::tasks::spawn` and `crate::tasks::parallel_map`. Both schedule CPU work through Godot's `WorkerThreadPool`. Start work from a script callback, then poll the returned handle from `process` or another main-thread callback. A task owns its input and returns an owned Rust value; keep `Gd` objects, script state, and the active scene tree out of worker closures. Apply the result to a node only after `try_take` returns it on the main thread.

```rust
// godot-rust-script
use godot::classes::Object;
use godot::prelude::*;
use crate::bridge::RustNodeScript;
use crate::tasks::{ParallelMap, parallel_map};

#[derive(Default)]
pub struct Script {
    pending: Option<ParallelMap<u64>>,
}

impl RustNodeScript for Script {
    fn ready(&mut self, _owner: &mut Gd<Object>) {
        match parallel_map(vec![1_u64, 2, 3, 4], 0, |n| n * n) {
            Ok(task) => self.pending = Some(task),
            Err(error) => { godot_error!("Task submission failed: {:?}", error); }
        }
    }

    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {
        let result = match self.pending.as_mut() {
            Some(task) => task.try_take(),
            None => return,
        };
        match result {
            Ok(Some(values)) => {
                godot_print!("Computed: {:?}", values);
                self.pending = None;
            }
            Ok(None) => {} // Still running.
            Err(error) => {
                godot_error!("Worker task failed: {:?}", error);
                self.pending = None;
            }
        }
    }
}
```

`workers = 0` chooses an automatic count, capped at 32 tasks and the number of inputs. Each task processes one chunk, and `parallel_map` returns results in input order. For a single computation, `spawn(|| result)` returns `PoolTask<T>` with the same `try_take` behavior. `try_take` must run on Godot's main thread; it returns `Ok(None)` while work continues and consumes the result when ready. Dropping a handle now requests cancellation without waiting on the main thread. Running work remains finite/cooperative, and the main-thread reaper joins completed jobs. Use spawn_cancellable for a cancellation token or spawn_for to bind result delivery to an attached Rust script generation. See [runtime safety, workers and class callbacks](SAFETY_WORKERS_CALLBACKS.md). The language bridge also waits for submitted Godot tasks during shutdown so a worker cannot execute code from an unloaded extension.

The [worker example source](../examples/worker.rs.example) compares a serial calculation with the same calculation on the pool. Copy it into your project's `Scripts/` directory as `worker.rs`, attach it to a Node, build Rust, and run the scene. Timing depends on workload, core count, and debug or release build; small tasks may be slower because scheduling and result delivery have a cost. The bridge uses `godot-rust`'s `experimental-threads` feature, so keep this API under review when upgrading that crate.

## Editor and debugger support

Non-tool script instances and placeholders are inert in the editor. Their
properties remain available for inspection, but their lifecycle callbacks and
declared custom methods do not execute there. `is_editor_tool()` explicitly opts
a real script instance into editor execution. These permissions are retained
when source metadata is refreshed and when a script attaches to an existing node.
The boundary does not intercept native Godot methods such as `get_script()`.

The Godot editor starts one persistent `rust-analyzer` process when you open either kind of `.rs` file. It discovers Cargo manifests in the project, syncs all open Rust editor buffers including unsaved text, and uses the server for project-aware completion, signatures, go-to-definition, and live diagnostics. Completion appears as you type, including after `.` and `::`; use **Ctrl+Space** to request suggestions manually. Pure Rust files in a Cargo module tree receive crate-aware suggestions. Marked Godot scripts use their generated Cargo mirrors after the first build; newly created scripts receive standalone Rust suggestions until then. The **Rust** dock has **Cargo**, **rust-analyzer**, and **References** tabs. Diagnostics from rust-analyzer appear in its tab and beside the current editor buffer; Cargo continues to report the result of an actual build. The local completion and `syn` syntax check remain available while the server starts or if it is missing. The Rust editor also applies syntax colors from your Godot editor theme.

Completion and signature help return local suggestions immediately while rust-analyzer works in the background. The editor refreshes the suggestions when a reply arrives for the same file, unsaved text, and caret. Moving the caret or editing the text supersedes the old request. During startup, the Rust dock distinguishes connection from workspace indexing and reports the last protocol error, if any. Large workspaces can still take time to index; the editor does not wait for indexing before accepting input.

Install `rust-analyzer` on the editor machine. The bridge checks `~/.cargo/bin/rust-analyzer` first and then `PATH`; its status appears at the bottom of the Rust dock. Initial indexing can take several seconds. **Rust dock → Tools** contains **Docs at Caret**, **Find References**, **Rename Symbol**, and **Quick Fix**; each acts on the caret. Rename and code actions show a preview before editing original `.rs` files; workspace edits involving generated crate files or other file types are rejected. Completion includes server detail text, and call hints show the active Rust signature when available.

In debug builds, the generated Cargo mirror inserts checkpoints before statements in Rust callbacks and `impl Script` methods. Godot breakpoints and step controls can pause at these Rust source lines. The debugger shows callback arguments and current exported property values; `crate::rust_breakpoint!(self; local_name)` captures named locals at an explicit checkpoint. The plain `crate::rust_breakpoint!()` form remains available. Arbitrary Rust locals are not automatically reflected, and optimized release builds omit the generated checkpoints. Godot's script profiler receives callback call counts and execution time.

Godot's script reload commands reread `.rs` text for cached resources. Existing script instances snapshot their state and accept a replacement behavior only if it restores successfully. This supports changes to the script resource and its inheritance chain inside the already loaded library. Native machine code still requires a new game process or editor restart. Each staged debug build is archived by hash under `addons/rust_scripting/rust/staged/debug/.versions/` so the Rust dock can restore the prior binary if a build misbehaves.

## Global classes and Rust inheritance

Add optional comments after the required marker to register a Rust script as a global class and declare which Godot node type it can attach to:

```rust
// godot-rust-script
// godot-rust-class: RustBridgeDemo
// godot-rust-base: Node3D
```

Godot then lists `RustBridgeDemo` among global script classes. The base must be an existing Godot class name; without a base comment, `Node` is used. New scripts created through **Attach Script** receive the selected node's base type in their template. These comments provide editor metadata; the Rust `Script` type and compiled implementation still supply the behavior. After changing the class or base comment, let the editor rescan the file.

To derive one attached Rust script from another, use a project path in the child header:

```rust
// godot-rust-script
// godot-rust-extends: res://Scripts/BaseActor.rs
```

Both files define their own `Script: Default + RustNodeScript`. The bridge runs ancestor callbacks first, then child callbacks. Child properties and callable methods take precedence when names overlap. Cycles, missing parents, and unsafe parent paths are validation errors. The oldest ancestor supplies the native Godot base type. Rust `///` comments on `Script`, fields, and methods feed Godot's class help; global class headers supply their names and inheritance metadata.

## Export properties and methods

For routine Inspector fields, declare the Rust fields once and use the bridge macro inside the trait implementation:

```rust
// godot-rust-script
// godot-rust-base: Node3D
use godot::classes::{Node3D, Object};
use godot::prelude::*;
use crate::bridge::{owner_as, RustNodeScript};

#[derive(Default)]
pub struct Script { speed: f64, count: i64 }

impl RustNodeScript for Script {
    crate::rust_script_properties!(speed: f64, count: i64);

    crate::rust_script_declarations! {
        methods { "double" => ["value"] }
        signals { "count_changed" => ["count"] }
    }

    fn ready(&mut self, owner: &mut Gd<Object>) {
        if let Some(mut node) = owner_as::<Node3D>(owner) {
            node.set_position(Vector3::new(0.0, 1.0, 0.0));
        }
    }

    fn call_method(&mut self, _owner: &mut Gd<Object>, name: &str, args: &[&Variant]) -> Option<Variant> {
        if name == "double" && args.len() == 1 {
            return args[0].try_to::<i64>().ok().map(|value| (value * 2).to_variant());
        }
        None
    }
}
```

The property macro reads default values from `Script::default()`, returns the current values, and accepts typed writes from Godot. `owner_as::<Node3D>` checks the node's actual class before providing typed access. The declarations macro lists method and signal names; callable methods still need `call_method` to define their behavior.

`ready`, `process`, and `physics_process` are the automatic callbacks. Godot schedules only callbacks implemented by this script or an inherited Rust script; a ready-only script does not receive empty `_process` calls. Their owner argument is `&mut Gd<Object>`; use `owner_as` inside the callback for a typed node. A helper such as `enter` belongs in `impl Script` and must be called from `ready` or another callback. The Rust editor flags missing `Script`, missing `RustNodeScript for Script`, and incorrect callback signatures before Cargo builds.

Semantic colors arrive asynchronously from rust-analyzer and fall back to the built-in Rust highlighter while analysis is pending. Restart the Godot editor after updating the GDExtension to load new commands.

The manual form remains available for custom property conversions:

Implement the optional trait methods to expose Rust state to Godot. This example adds an Inspector field and a callable method:

```rust
// godot-rust-script
use godot::classes::Object;
use godot::prelude::*;
use crate::bridge::{ExportedProperty, RustNodeScript, ScriptMethod, ScriptSignal};

#[derive(Default)]
pub struct Script {
    count: i64,
}

impl RustNodeScript for Script {
    fn exported_properties(&self) -> Vec<ExportedProperty> {
        vec![ExportedProperty {
            name: "count",
            default: 0_i64.to_variant(),
        }]
    }

    fn get_property(&self, name: &str) -> Option<Variant> {
        (name == "count").then(|| self.count.to_variant())
    }

    fn set_property(&mut self, name: &str, value: &Variant) -> bool {
        if name != "count" || value.get_type() != VariantType::INT {
            return false;
        }
        self.count = value.to::<i64>();
        true
    }

    fn methods(&self) -> Vec<ScriptMethod> {
        vec![ScriptMethod {
            name: "double",
            arguments: &["value"],
        }]
    }

    fn method_argument_types(&self, name: &str) -> Vec<VariantType> {
        if name == "double" { vec![VariantType::INT] } else { vec![] }
    }

    fn signals(&self) -> Vec<ScriptSignal> {
        vec![ScriptSignal { name: "count_changed", arguments: &["count"] }]
    }

    fn call_method(
        &mut self,
        _owner: &mut Gd<Object>,
        name: &str,
        args: &[&Variant],
    ) -> Option<Variant> {
        if name == "double" && args.len() == 1 {
            return args[0]
                .try_to::<i64>()
                .ok()
                .map(|value| (value * 2).to_variant());
        }
        None
    }
}
```

Godot reads the type of an exported property from its `default` value unless `property_type(name)` returns an explicit `VariantType`. Keep defaults consistent with `Script::default()` and handle the same name in `get_property` and `set_property`. `method_argument_types(name)` is optional; unlisted arguments remain generic Variants. Signals are exposed through `signals()` and can be emitted through the Godot owner object. Return `Some(Variant::nil())` for a callable method with no result; `None` means the method was not handled. Return `true` from `is_editor_tool()` only for code intended to run in the editor. Property, method, and signal definitions come from the compiled library, so restart the editor after changing them to refresh Godot's metadata.

## Export a game

See [export targets, commands and validation](EXPORTING.md). The export hook builds target-specific libraries for desktop, Android arm64/x86_64 and iOS arm64. Mobile integration is not yet a validated device-support claim. Web is not configured. Use the CLI wrapper to stop an automated export when Rust preparation fails.

## How compilation works

`addons/rust_scripting/rust/build.rs` finds marked `.rs` files outside the add-on directory and creates generated crate mirrors in `addons/rust_scripting/rust/src/bridge/scripts/`. Mirror filenames derive from the source path, so adding another script does not rename existing mirrors. Cargo compiles those mirrors, and rust-analyzer analyzes the same crate files. `addons/rust_scripting/rust/script_map.json` maps diagnostics and definitions back to the original Godot paths. Edit your project's attached `.rs` files; the files under the add-on's `src/bridge/scripts/` are generated. Incomplete syntax produces a buildable placeholder mirror so the language bridge stays loadable while typing; the Rust dock reports the syntax error, blocks **Play**, and Godot refuses to instantiate that script. Other Rust type errors still fail Cargo. A valid newly created script becomes runnable after a successful build and new game process.

`ScriptExtension.reload` validates source syntax, contract declarations, and the inheritance chain. The editor plugin owns the Cargo build and reads Cargo's JSON diagnostics. A source reload rereads cached resources but never tries to replace native code while Godot is using it.

Cargo writes to `addons/rust_scripting/rust/target/`; after a successful build, the editor copies the library to a temporary file beside `addons/rust_scripting/rust/staged/debug/` and replaces the staged file in one rename. The running editor keeps its loaded library, while a new game process loads the staged build. If staging fails, **Play** is blocked just as it is for a Cargo failure. In Godot 4.7.2, explicitly hot reloading this language extension crashed the editor in a headless integration test, so the add-on disables GDExtension hot reload. Restart the editor to update its own Rust instances. On Windows, an open editor may prevent replacing its loaded DLL; close it and run `py addons/rust_scripting/rust/build_editor.py` before reopening.

This bridge supports node adapters and RefCounted/Resource object scripts. Safe in-process native code replacement still needs a stable host with separately versioned behavior libraries. Cross-platform and mobile/web export work remains separate. See the [roadmap](ROADMAP.md) and [references](REFERENCES.md).

## RefCounted and Resource scripts

Use **Rust dock → Tools → New Rust Resource** or **New Rust RefCounted**. Both templates use the [typed authoring API](AUTHORING_API.md), which generates `RustObjectScript` and exposes a sample `value` property. `RustNodeScript` remains a compatible name for the same trait. Properties, methods and signals work on each attached object; `ready`, `process` and `physics_process` require a Node-derived base. Invalid base classes are rejected instead of falling back to Node.

```rust
// godot-rust-script
// godot-rust-base: Resource
use godot::prelude::*;
use crate::bridge::RustObjectScript;
#[derive(Default)]
pub struct Script { pub value: i64 }
impl RustObjectScript for Script {
    crate::rust_script_properties!(value: i64);
}
```

Build Rust, then create an object and attach the script:

```gdscript
var data = Resource.new()
data.set_script(load("res://data.rs"))
data.set("value", 17)
ResourceSaver.save(data, "user://data.tres")
```

Use `RefCounted.new()` for a non-resource object. No SceneTree node is required. The disposable object regression checks method dispatch, reference release and Resource save/load. Unmarked Rust modules retain their ordinary Cargo role. Native behavior changes still require a new game process or editor restart.

## Expanded script contracts

Alongside `ready`, `process` and `physics_process`, `RustObjectScript` accepts `enter_tree(owner)`, `exit_tree(owner)`, `input(owner, Gd<InputEvent>)`, `unhandled_input`, `unhandled_key_input` and `gui_input`. Node callbacks require a Node-derived base; `gui_input` is invoked by Godot on Controls. Ordinary Object/Resource notifications use `notification(owner, what: i32, reversed: bool)` through `ScriptInstance::on_notification` and work on non-node objects too.

Inherited scripts run entry callbacks ancestor-first and exit callbacks child-first. Notification layers follow the engine's `reversed` flag. Only implemented callbacks are advertised. Placeholders and non-tool editor instances remain inert. Panic recovery restores the extracted behavior. Reentrant lifecycle/input/notification events are queued with a bounded budget until the outer callback completes; synchronous Rust method calls are rejected while borrowed. Native Godot methods still fall through.

`property_info(name) -> Option<PropertyInfo>` overrides the full Godot Inspector descriptor, including class, hint/hint string, typed-array information and usage. Use `PropertyInfo::new_export::<T>(name)` for persisted Inspector properties or `new_var` for nonstored variables. Storage-state enumeration respects `PropertyUsageFlags::STORAGE`. `update_exports` emits the Script resource's changed signal; changed native definitions still require a new process/restart.

Additional hooks are `method_return_type`, `method_default_arguments` (trailing parameters), `signal_argument_types`, `constants` and `rpc_config`. RPC configuration is passed to Godot; this is not evidence of complete multiplayer validation. Existing property/declaration macros and trait names remain compatible.

Godot 4.7's `MethodInfo(GDExtensionMethodInfo)` interprets default-argument pointers as inline Variants. Passing nonempty native instance defaults crashes method-list inspection. The add-on keeps that native field empty, advertises defaults in the Script resource's dictionary metadata, and fills omitted arguments in its dispatch path. See the [engine constructor](https://github.com/godotengine/godot/blob/4.7-stable/core/object/method_info.h). Code that depends on `Object.get_method_list().default_args` must account for this limitation. Ordinary `call` with omitted defaults is tested.

## Futures owned by scripts

Store an `AsyncScope` field in the behavior. It uses godot-rust's main-thread executor; no separate runtime is required. Futures start after the callback returns, and dropping or canceling the scope prevents subsequent polling of user code. An already executing poll must finish; cancellation cannot interrupt synchronous code. Extension shutdown cancels remaining registered tasks before language teardown.

```rust
use crate::async_scope::AsyncScope;
// Add `scope: AsyncScope` to Script (AsyncScope implements Default).
// Inside ready:
let id = owner.instance_id();
let node = owner.clone().cast::<godot::classes::Node>();
let mut tree = node.get_tree();
let timer = tree.create_timer(0.2);
self.scope.spawn(async move {
    timer.signals().timeout().to_future().await;
    if let Ok(mut owner) = Gd::<Object>::try_from_instance_id(id) {
        owner.set_meta("finished", &true.to_variant());
    }
}).unwrap();
```

Capture owned data and instance IDs rather than a strong reference back to a RefCounted owner, which could create a reference cycle. Use Godot signal futures for frame/signal waits; use fallible signal futures when an emitter may disappear independently. Keep pure CPU jobs on WorkerThreadPool. Call `scope.cancel_all()` in `exit_tree` if cancellation should occur on tree removal; otherwise the scope follows the Rust behavior's lifetime. `reap()` removes finished scope tokens.

The debugger macro avoids injecting `self` into nested closures, async blocks and nested functions, since that would change their captures/lifetimes. New synchronous callbacks receive checkpoints. Nested async/closure internals need explicit checkpoints or a native debugger; automatic inspection of arbitrary Rust locals remains unsupported.

See [implementation stages and remaining work](IMPLEMENTATION_STEPS.md) for validation and unimplemented contracts.

AsyncScope follows behavior lifetime, not a Node's process-enabled or pause flags. Frame/signal waits follow Godot's emission rules; configure timer pause behavior explicitly when necessary. Reentrant events are delivered after the outer callback, with a 128-event limit; this differs from synchronous GDScript reentrancy. See the portable contract for destruction, property access and error semantics.

Parameterized creation and explicit static calls are documented in [portable plugin contracts](PORTABLE_PLUGIN.md).

The 0.1.7-rc.3 [runtime contracts](SAFETY_WORKERS_CALLBACKS.md) add typed native-class callbacks, opt-in property snapshots, queued reentrant setters and instance-bound worker results. Automatic debugger checkpoints preserve Rust field borrows by recording lines without borrowing self.

## Dynamic Inspector and debugger continuation (0.1.7-rc.4)

Read [the Inspector/debugger contract guide](INSPECTOR_DEBUGGER.md) for owned dynamic properties, schema notifications, native revert/validation, serialization, actual editor undo/redo, source-correct inherited frames, explicit local/helper snapshots, task panic origins and TCP stepping evidence. Automatic arbitrary Rust locals and safe native hot replacement remain outside this integration.

## Typed API and persistence updates

New adapters can declare methods, defaults, fields, signals, constants and constructors once through [typed Rust authoring](AUTHORING_API.md). Legacy manual traits/macros remain supported. The native Signals dock generates typed handlers for migrated adapters; recompilation supplies runtime dispatch. Editor-only function listings include their source lines for the native connection/override gutter.

[Persistence and loading](PERSISTENCE_AND_LOADING.md) specifies inert non-tool storage, native constructor/restoration order, UIDs, native FileSystem moves and asynchronous source I/O with main-thread handoff, plus the paired cyclic-Resource engine limitation. Do not infer full GDScript parity or native hot reload from these integrations.

## Language lifecycle services

The language records engine and named globals on the main thread; Rust adapters may query `crate::language_support::global_constant(name)` / `global_constants()`. Godot worker hooks register balanced value-only thread context. These hooks do not grant permission to move script instances or live scene objects to workers. Debug globals are bounded by the requested item limit. Public catalogs describe only the shipped Rust helpers/macros.

`crate::profiling::native_call("name", || operation())` records an explicitly instrumented native-call boundary only while profiling and save-native-calls are enabled. Arbitrary Godot API calls are not automatically intercepted. A raw debugger stack-instance pointer cannot be substituted with an Object ID or GDExtension userdata; that ABI hook remains blocked.

For built-in script storage, file-operation transactions and qualification evidence, see [contract completion](CONTRACT_COMPLETION.md).
