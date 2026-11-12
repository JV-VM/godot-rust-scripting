# Godot scripts and ordinary Rust files

The add-on uses one exact first-line marker to decide whether a `.rs` file is an attachable Godot script:

```rust
// godot-rust-script
```

Whitespace around the marker on that line is allowed. A different comment, a longer marker prefix, or the marker on a later line does not register the file. The file extension alone does not make a Rust file attachable.

| File | Script Editor | Attached to a node | Built through |
| --- | --- | --- | --- |
| Marked `.rs` file | Rust editing and IntelliSense | Yes | Generated add-on bridge and GDExtension |
| Unmarked `.rs` file | Rust editing and IntelliSense | No | Normal Cargo modules or dependencies, if referenced |

Both categories are compiled Rust when they participate in the build. A marked file is the Godot-facing adapter; an unmarked file can hold reusable logic and does not need the `RustNodeScript` trait.

Both categories use rust-analyzer completion, signatures, navigation, and diagnostics in Godot's Script Editor when rust-analyzer is installed. Ordinary files remain non-attachable even when their Rust syntax and editor diagnostics are valid. A new marked script receives standalone Rust suggestions until the generated Cargo mirror is built; build the add-on for crate-aware suggestions.

## Create a file in Godot

- **Godot-readable script:** select a node, choose **Attach Script**, select **Rust**, and choose **Godot Node Adapter** in the template menu. Godot fills in the node's base type and creates a marked `.rs` file from [`templates/godot_node.rs.template`](../templates/godot_node.rs.template).
- **Ordinary Rust module:** right-click a folder in the **FileSystem** dock, choose **Create... → Pure Rust Module...**, and save a new `.rs` file. You can also use **Project → Tools → New Pure Rust Module...** or the **New Pure Module** button in the Rust dock. The add-on copies [`templates/pure_module.rs.template`](../templates/pure_module.rs.template) without the marker. Existing files are never overwritten.
- **Pure Rust library:** press **Rust dock → New Library** (or **Project → Tools → New Pure Rust Library...**), enter a crate name and existing parent folder, and create a complete Cargo library. The add-on connects it to the bridge and queues a build. Existing folders are never overwritten.

Use **Rust dock → Libraries** to select a custom library and manage its direct Cargo dependencies. Enter `crate@version` for a registry package or `res://path/to/crate` for a local path dependency. Choose Normal, Dev, or Build and optionally enter feature names. Select an existing dependency to remove it. The add-on runs Cargo's manifest commands, refreshes rust-analyzer, and queues a build after each successful change.

**Remove Selected Library** disconnects the chosen crate and moves its folder to a sibling `<project>-rust-library-archive/` directory outside the Godot project. The confirmation dialog shows the selected path. Manual path dependencies are removed when they are inside the marked project dependency section; a link outside that section stops the removal so it can be edited by hand. Other libraries that depend on the removed crate may need their own dependencies updated.

The **Attach Script** template list creates resources for the selected node. Use the FileSystem creation menu for a Rust file that should remain unattached.

The pure module creation action does not attach the file to a node or add it to a Cargo module tree automatically. Declare it with `mod` or add its crate as a Cargo dependency when you are ready to compile it.

When the editor plugin is enabled, it adds `rs` to Godot's **Editor Settings → Docks → FileSystem → TextFile Extensions**. Ordinary `.rs` files appear as `TextFile` in the FileSystem dock and open in the built-in Script Editor. Godot routes every `.rs` extension registered by the Rust language through its script loader, so the add-on provides an inert `RustScript` wrapper for editing unmarked files in the editor. That wrapper cannot instantiate on a node and is unavailable as a script resource in a running game. The setting is saved in your Godot editor settings, so it also applies to other projects opened by that editor installation.

## Marked file

```rust
// godot-rust-script
// godot-rust-base: Node3D
use crate::bridge::RustNodeScript;
use godot::classes::Object;
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

impl RustNodeScript for Script {
	fn ready(&mut self, _owner: &mut Gd<Object>) {
		godot_print!("Rust adapter ready");
	}
}
```

The add-on scans marked project files, generates mirrors under `addons/rust_scripting/rust/src/bridge/scripts/`, and compiles them into the native library. Edit the original file only. The resource loader reports a `.rs` file as a node script only when the marker is present.

## Ordinary Rust file

```rust
pub fn normalized_speed(input: f32, maximum: f32) -> f32 {
	input.clamp(-1.0, 1.0) * maximum
}
```

This file has no marker, so Godot cannot attach it to a node and the add-on does not generate a script mirror for it. Cargo compiles it only when another Rust module declares it or a crate depending on it is listed in `addons/rust_scripting/rust/Cargo.toml`. For a separate crate at the Godot project root, a path dependency can use `path = "../../../your_crate"`; that path is relative to the add-on's Cargo manifest. **New Library** creates and connects a crate automatically; **New Pure Module** creates only a source file.

### Set up a separate pure Rust crate

The add-on already has a Cargo package at `addons/rust_scripting/rust/`. Do not run `cargo init` at the Godot project root just to use the add-on. The **New Library** button creates a separately testable crate and links it automatically. To create one from the command line instead, run this from the Godot project root:

```bash
cargo new --lib --vcs none NAME_OF_LIB_HERE
```

Put ordinary Rust modules in `game_core/src/` and declare them in `game_core/src/lib.rs`, for example `pub mod state;` for `game_core/src/state.rs`. Existing unmarked files under `Scripts/` are editable in Godot but **do not compile merely because they exist there**. Move them into the crate's module tree or reference them explicitly from that tree. Files under `game_core/src/` remain visible and editable in Godot unless you hide the directory with `.gdignore`.

In your **project copy** of `addons/rust_scripting/rust/Cargo.toml`, add this dependency under `[dependencies]`:

```toml
game_core = { path = "../../../game_core" }
```

Put project-only dependencies between `# BEGIN PROJECT RUST LIBRARIES` and `# END PROJECT RUST LIBRARIES` when those markers are present. The release packager removes that section and the project Cargo lockfile from the distributable add-on, so the package remains installable in projects without your crates.

### Connect the add-on to a custom library

Cargo connects the two crates through a **path dependency**. It does not copy or merge their `Cargo.toml` files. Press **Sync Libraries** in the Rust dock after creating or removing project crates; the button scans for library crates with a `Cargo.toml` and a `src/lib.rs` or `[lib]` target. Binary-only packages and the add-on's own crates are excluded.

For example, a project library at `core/pure_rust_lib/` can declare `name = "pure_rust_lib"` in its `Cargo.toml`. Its public module tree starts in `core/pure_rust_lib/src/lib.rs`. The **project copy** of `addons/rust_scripting/rust/Cargo.toml` can then contain this line under `[dependencies]`:

```toml
# BEGIN PROJECT RUST LIBRARIES
pure_rust_lib = { path = "../../../core/pure_rust_lib" }
# END PROJECT RUST LIBRARIES
```

The relative path starts at `addons/rust_scripting/rust/` and must point to the directory containing the library's `Cargo.toml`. The dependency key is the crate name used by marked scripts, for example `pure_rust_lib::hfsm::example(1)`. Expose modules from the library's `src/lib.rs` with `pub mod` or `pub use`; an unmarked `.rs` file is compiled only when it belongs to that module tree. Keep the pure library's own external dependencies in **its** `Cargo.toml`.

The button writes new entries only inside a separate `# BEGIN AUTO-DISCOVERED RUST LIBRARIES` block within the marked project section. It skips a crate already listed manually, leaves manually maintained dependency lines unchanged, and removes only generated entries when their crates disappear. Repeating the sync with the same crates leaves `Cargo.toml` byte-for-byte unchanged. If two crates have the same package name or the markers are malformed, it reports an error and does not write the manifest. You can still add a path dependency by hand inside the project section.

After a changed sync, the add-on queues a Rust build and restarts rust-analyzer; a sync with no manifest changes leaves the analyzer running. Saved `.rs` files and `Cargo.toml` changes under the Godot project are watched by the editor and queue later builds. Cargo recompiles changed dependencies. A new game process loads staged code, while the editor itself must restart to load native changes.

From the Godot project root, verify the connection with:

```bash
cargo test --manifest-path core/pure_rust_lib/Cargo.toml
cargo tree --manifest-path addons/rust_scripting/rust/Cargo.toml -p godot_rust_scripting
python3 addons/rust_scripting/rust/build_editor.py
```

For this example, the Cargo tree must list `pure_rust_lib` below `godot_rust_scripting`. The release packager strips the marked project dependency section and project lockfile, so the public add-on remains installable without the example crate.

Cargo normally creates `game_core/target/` when testing that crate. Keep build outputs out of Godot's FileSystem, for example with an empty `.gdignore` inside `game_core/target/`. Do not put `.gdignore` at the `game_core/` root if you want to browse and edit its source in Godot. The add-on's script scanner already skips Cargo `target` directories.

Keep Godot node references in marked adapters when you want a pure Rust crate to remain independent. Pass plain values into the crate and apply returned values through the adapter. Native changes require a new game process; restart the editor to replace its loaded native library.

## Godot objects beyond Nodes

Marked scripts can also use `// godot-rust-base: RefCounted` or `Resource` and implement `RustObjectScript`. Create these through the Rust dock's Tools menu. Their properties and methods work without adding a scene node; frame/lifecycle callbacks require a Node-derived base. `RustNodeScript` remains a compatible trait name. See [object examples](LANGUAGE_EDITOR_SUPPORT.md#refcounted-and-resource-scripts). Unmarked modules still compile through Cargo and remain non-attachable.
