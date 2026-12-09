# Rust Scripting for Godot

A development Rust script language add-on for Godot 4.7. Qualification is defined per OS/architecture by explicit source-bound test gates; it does not imply full GDScript parity or support for every platform. Attach `.rs` files to nodes, edit them in Godot, build them with Cargo, and run their compiled callbacks through a GDExtension. The editor plugin supplies a Rust dock, diagnostics, formatting, syntax highlighting, and rust-analyzer actions.

**Current source: 0.1.12-dev.41** (documentation update of dev.40). The dev.40 candidate passed the complete Linux x86_64 qualification and the native Windows x86_64 campaign, with every mandatory script contract individually proven on both (810/810 and 811/811). It is not a stable release: stable promotion still requires independent human acceptance, and every new source archive needs its own qualification. Some engine-side limits are declared rather than implemented; see the [contract matrix](docs/SCRIPT_CONTRACT_MATRIX.md).

**New to the add-on? Start with the [game development guide](docs/GAME_DEVELOPMENT_GUIDE.md)**: writing Godot-facing Rust scripts and pure Rust crates, with tested examples and the basic and advanced utilities.

The release has two source-only archives. Use `-install.zip` for the Python installer; it contains `install_rust_scripting.py` and `addons/rust_scripting/`. Use `-godot.zip` for Godot's AssetLib install dialog; it contains only `addons/rust_scripting/` and adds no file at the project root. The Python installer builds and stages the native library before the editor opens, leaving the GDExtension descriptor inactive until the editor plugin starts. With the Godot ZIP, enabling the plugin starts the first build and restarts the editor when the library is ready. Neither archive contains native binaries.

## Requirements

The archives contain only source. The installer copies the add-on and compiles it on your machine; it does **not** install Godot, Rust or a linker. Install these first:

| Requirement | Needed for | Notes |
| --- | --- | --- |
| Godot 4.7 desktop editor | Everything | Godot 4.7.2 official builds are the qualified environment |
| Rust **1.94 or newer** through [rustup](https://rustup.rs/) (`cargo`, `rustc`) | Building | Qualified with Rust 1.99.1 and godot-rust 0.5.5 |
| A native C linker | Building | Linux: `gcc` or `clang` (for example `build-essential`). Windows: **Visual Studio Build Tools** with the **Desktop development with C++** workload (MSVC `link.exe`). macOS: Xcode Command Line Tools (`xcode-select --install`) |
| Python **3.11 or newer** | Installer and build helpers | On Windows install the **Python launcher** (`py`), which the editor uses for the installer, the formatter and the debugger |
| `rust-analyzer` and `rust-src` | Completion, hover, navigation, rename | `rustup component add rust-analyzer rust-src` |
| `rustfmt` | Formatting (optional) | `rustup component add rustfmt` |
| Native debugger (optional) | Rust stacks and locals in the debugger dock | Linux: GDB. Windows/macOS: CodeLLDB; see [iteration and debugging](docs/ITERATION_AND_DEBUGGING.md) |
| Internet access on the first build | Downloading crates (godot-rust and others) from crates.io | Later builds use Cargo's cache and can work offline |

The build commands try Cargo's local crate cache first. If a dependency is missing, they retry through the network. A first install with an empty cache therefore needs access to crates.io; a warm cache can build when DNS is unavailable. The Godot Asset Store connection is separate from Cargo.

Exports to other platforms need their own Rust targets and SDKs (for example the Android NDK); see [exporting](docs/EXPORTING.md).

## Install

1. Close the Godot editor for the destination project, extract the `-install.zip` archive outside that project, and run its installer:

   ```bash
   python3 install_rust_scripting.py /path/to/your/godot-project --godot /path/to/godot
   ```

   On Windows, use `py install_rust_scripting.py C:\path\to\your\godot-project --godot C:\path\to\Godot.exe`. The installer requires `project.godot`, builds and validates the native library in a pending directory, then installs it. Fresh installation leaves the descriptor inactive until the plugin is enabled. If a fresh build fails, fix the diagnostic and rerun the extracted installer; no partial add-on is installed. For existing installations use `--upgrade` and follow [upgrading](docs/UPGRADING.md), including its legacy-baseline/conflict checks. Cargo dependencies and unmanaged user files are preserved. CLI builds use Python 3.11+ standard-library TOML/hash support and require the editor executable for validation.
2. Open the project in Godot. In **Project → Project Settings → Plugins**, enable **Rust Scripting**.
3. Select a node, choose **Attach Script**, select **Rust**, and save a `.rs` script. Use **Build Rust** for script changes. **Build Editor** runs `rust/build_editor.py` to rebuild and stage the editor language library; use the dock's restart button when prompted.

For a fresh installation, you can also import the `-godot.zip` archive through Godot's AssetLib install dialog or extract `addons/rust_scripting/` into a project's `addons/` folder. Then enable **Rust Scripting** in **Project Settings → Plugins**. The Godot ZIP does not install `install_rust_scripting.py` at the project root, so a leftover copy there cannot cause an AssetLib conflict. The source-only package keeps the GDExtension descriptor as a template during import. On enable, the plugin builds and stages the native library, installs the descriptor, and restarts the editor to register the Rust language. If Cargo fails, the Rust dock shows the diagnostic; fix it and press **Build Editor** to retry the editor integration build.

After the restart, select a node and open **Attach Script**. Choose **Rust** as the language; **Node: Godot Node Adapter** is the attachable template. The plugin refreshes the Attach Script language list in a new project and enables **Use Template** when Rust is selected, so the adapter is visible even if that editor preference was previously off. Godot saves this preference in Editor Settings. A newly created Rust script attaches immediately in the editor and receives its compiled behavior after the first Cargo build. If the Rust dock says the library is staged but the language is not loaded, use its restart button.

For a rebuild of an already installed add-on, run `python3 addons/rust_scripting/install_rust_scripting.py . --godot /path/to/godot` from the project root. The installer detects that it is running inside the installed folder and invokes the same build helper without copying over project files.

To replace an older add-on version, follow the [manual upgrade guide](docs/UPGRADING.md). Importing a newer ZIP over an existing add-on can skip conflicting files. For build, network, or missing-language errors, see [troubleshooting](docs/TROUBLESHOOTING.md).

Open a `.rs` file in the Script Editor for completion, signatures, navigation, and diagnostics. Suggestions appear while typing after `.` and `::`; press **Ctrl+Space** for manual completion. Put ordinary Rust modules in a Cargo crate's module tree for crate-aware results. Build marked Godot scripts once to generate their Cargo mirrors and enable crate-aware results there.

Start with the [game development guide](docs/GAME_DEVELOPMENT_GUIDE.md), then see the [project setup and Rust file types](docs/RUST_FILE_TYPES.md). For a complete walkthrough of the plugin, its editor tools, callbacks, properties, methods, signals, libraries, worker tasks, debugging, batching, exports, and limits, read the [complete Rust in Godot guide](docs/LANGUAGE_EDITOR_SUPPORT.md).

See [dynamic Inspector, serialization and debugger contracts](docs/INSPECTOR_DEBUGGER.md) for runtime-shaped fields, native revert, source frames, snapshots and task diagnostics.

### Runtime callback batching

In a game process, marked Rust scripts remain attached to their original nodes and keep separate Rust state. Per-node dispatch is the default. To opt into batching, set `rust_scripting/batch_callbacks` to `true` in Project Settings before running the scene. The first active Rust script then creates one native `RustBatchRuntime` below the scene root. Godot still calls each script's `_ready` once. For each frame callback, Godot enters the node's `ScriptInstance`, which returns without running the Rust behavior while batching is active; the manager runs that behavior in schedule order. This preserves the node's `set_process(false)` and `set_physics_process(false)` controls. The manager caches a schedule sorted by Godot process priority and scene-tree order, rebuilding it when the tree changes. It checks each node's pause mode before calling its behavior. Ordinary Rust modules and editor tool scripts are unaffected.

The mode is selected when each script instance is created. `set_process(false)` and `set_physics_process(false)` stop the corresponding Rust behavior in either mode; setting them to `true` resumes it. Changing a participating node's process priority or thread group at runtime requires `get_tree().root.get_node("RustBatchRuntime").refresh_schedule()`. Sub-thread groups are excluded from batching, but script-instance access off the main thread is rejected; use owned-data Godot workers for parallel computation. A single Rust batch cannot interleave its participants exactly with GDScript callbacks on other nodes. The current empty-workload benchmark favors per-node dispatch, so batching is an experimental opt-in. See [language and editor support](docs/LANGUAGE_EDITOR_SUPPORT.md#batched-runtime-scheduling) and [performance measurements](docs/PERFORMANCE.md#batched-rust-callbacks-2026-10-25).

To call a custom project library from a marked script, press **Sync Libraries** in the Rust dock. It finds project Cargo library crates and adds missing path dependencies to the project copy of `rust/Cargo.toml`. Repeating the action keeps existing manual dependencies and avoids duplicate entries. See [Connect the add-on to a custom library](docs/RUST_FILE_TYPES.md#connect-the-add-on-to-a-custom-library) for the exact path, verification commands, and release behavior.

After the editor plugin activates the staged library and restarts Godot, the `.gdextension` file loads the Rust language before the GDScript editor plugin starts. Both install paths leave the descriptor absent for the initial project scan. Godot's [plugin installation guide](https://docs.godotengine.org/en/4.7/tutorials/plugins/editor/installing_plugins.html) covers the editor's plugin switch.

See [asynchronous editor actions](docs/EDITOR_ACTIONS.md) for guarded multi-file edits, preview, undo/redo, cancellation, formatter and the real UI qualification scenarios. See [file transactions](docs/WORKSPACE_TRANSACTIONS.md) for cancellable preparation, guarded commit, native-profile operations and recovery. The [complete script contract matrix](docs/SCRIPT_CONTRACT_MATRIX.md) records remaining gaps rather than inferring parity from method presence.

## What is included

| Part | Purpose |
| --- | --- |
| `plugin.gd`, `plugin.cfg`, `library_sync.gd`, `pure_library.gd`, `pure_module_menu.gd`, `rust_highlighter.gd` | Editor dock, library creation and sync, FileSystem creation option, Cargo diagnostics, language tools, highlighter |
| `rust_scripting.gdextension.template`, `rust/src/` | GDExtension descriptor template and native `ScriptLanguageExtension`, `ScriptExtension`, resource loader, callbacks |
| `rust/build_editor.py` | Build and stage the native library for the local editor |
| `install_rust_scripting.py` | Copy and build the source-only add-on before Godot loads it |
| `templates/` | Separate attached Godot script and ordinary Rust module templates |
| `docs/LANGUAGE_EDITOR_SUPPORT.md` | Script contract, editor actions, debugging, exports, threading |
| `docs/RUST_FILE_TYPES.md` | Exact marker and ordinary Rust file specification |
| `docs/REFERENCES.md` | Godot, godot-rust, Cargo, and rust-analyzer reference links |
| `docs/ROADMAP.md`, `docs/RELIABILITY_PLAN.md` | Current limits and P0–P5 release gates |
| `docs/OPTIMIZATION.md` | Implemented editor optimizations and the next measured tasks |
| `docs/PERFORMANCE.md` | Reproducible editor, Cargo, and staging benchmark results |
| `docs/UPGRADING.md`, `docs/TROUBLESHOOTING.md` | Existing-project upgrades and recovery from common installation failures |
| `CHANGELOG.md` | Versioned release notes |

See [Rust file types and pure crate setup](docs/RUST_FILE_TYPES.md) for the marker, ordinary-file boundary, and Cargo setup; [Language and editor support](docs/LANGUAGE_EDITOR_SUPPORT.md) for code examples; and [References](docs/REFERENCES.md) for upstream APIs. The [worker example](examples/worker.rs.example) can be copied to your project's `Scripts/worker.rs` and attached to a node.

Create an attachable script with a node's **Attach Script → Rust → Godot Node Adapter**. Use **Rust dock → New Library** to create a separate Cargo library with `Cargo.toml`, `src/lib.rs`, and a hidden `target` directory; the add-on connects it and queues a build. Use **Rust dock → Libraries** to select a project library, add or remove its direct Cargo dependencies, or remove the library from the project. Removed libraries are archived in a sibling folder beside the project for recovery. Create an ordinary Rust file from a FileSystem folder's **Create... → Pure Rust Module...** menu, **Project → Tools → New Pure Rust Module...**, or **Rust dock → Tools → New Pure Module...**. The plugin makes ordinary `.rs` files visible and editable as text in Godot's FileSystem and Script Editor. In the FileSystem, pure Rust files use the turquoise **R** icon and marked Godot scripts use the purple **G** icon. Nodes in the Scene tree keep their native type icons when a Rust script is attached. An ordinary module must be declared in a Cargo module tree before it participates in a build.

## Scope and limits

This preview supports node adapters and object scripts based on `RefCounted` and `Resource`; the Rust dock’s Tools menu creates their templates. Rust source is compiled into one project-specific native library, so changes to machine code require a new game process or editor restart. The add-on does not claim GDScript feature parity. Its library mappings cover Linux, Windows, and macOS x86_64/arm64; Linux x86_64 is the platform exercised most thoroughly. Windows x86_64 and macOS ARM64 have native hosted-VM campaigns; support requires that candidate’s complete report. Android ARM64 was physically validated on a Poco C65 for 0.1.10-rc.2; that evidence cannot approve a newer source archive. Other mapped architectures and iOS remain unqualified; Web is not configured. See [export targets and validation](docs/EXPORTING.md). The pinned headless documentation barrier and repeated bootstrap campaign address the prior first-scan abort; each new candidate still requires its own repeated startup evidence. See the [P0–P5 reliability plan](docs/RELIABILITY_PLAN.md) for the distinction between implemented behavior and production readiness.

## Development and releases

Run `cargo test --manifest-path addons/rust_scripting/rust/Cargo.toml --lib` from a Godot project containing this add-on. Generate a release with `python3 addons/rust_scripting/tools/package_rust_plugin.py` from this project or `python3 tools/package_rust_plugin.py` from a standalone release repository. The script writes both ZIPs and the GitHub repository layout to the sibling `godot-rust-scripting-distribution/` directory, outside the Godot project. Set `GODOT_RUST_SCRIPTING_DIST_DIR` to another external directory if needed. See the [changelog](CHANGELOG.md) for the version history.

For a disposable Linux first-install and editor-startup check, set `GODOT_BIN` to the pinned Godot 4.7.2 editor and run `python3 addons/rust_scripting/tests/clean_install_smoke.py`. It also checks Rust and Cargo versions. The [reliability plan](docs/RELIABILITY_PLAN.md) lists remaining release gates.

Licensed under [MIT](LICENSE). This add-on depends on the separate [`godot` Rust crate](https://docs.rs/godot/0.5.5/godot/), which has its own license and release cycle.

Build Editor prints the selected Cargo and Rustc paths and versions in the Rust dock. This add-on requires Rust **1.94 or later**. Steam builds prioritize `~/.cargo/bin` before `/run/host/usr/bin` so the Rustup toolchain is used when installed. See [export validation and commands](docs/EXPORTING.md).

For parameterized objects, explicit static dispatch, reentrancy rules and the separate-process multiplayer regression, read [portable plugin contracts](docs/PORTABLE_PLUGIN.md). The generated standalone repository contains the regression suite and a Linux CI workflow. Project-specific Cargo dependency blocks and build artifacts are removed from distributions.

Transactional installation, validation and recovery are documented in [installation safety](docs/INSTALLATION_SAFETY.md) and [upgrading](docs/UPGRADING.md). CLI builds require GODOT_BIN or --godot; editor buttons pass the current executable.

See [runtime safety, Godot workers and class callbacks](docs/SAFETY_WORKERS_CALLBACKS.md) for the 0.1.7-rc.3 API, examples and verified boundaries. Callback/worker panic containment requires panic=unwind; panic=abort builds are rejected.

## Linux release qualification

Run [the Linux qualification gate](docs/LINUX_QUALIFICATION.md) before promoting a candidate. It exercises repeated runtime lifecycle/worker failures, a 4,096-module editor workload in headless and rendered X11 modes, both ZIP installers, a previous-version upgrade and interrupted-build recovery. Evidence from different source archives cannot be combined into an approval. A passing `qualification.json` covers only its declared Linux x86_64/Godot 4.7.2 profile. Batching remains experimental and native changes still require a new game process or editor restart.

## Typed authoring and native infrastructure

New templates use the [typed authoring API](docs/AUTHORING_API.md); existing RustObjectScript/RustNodeScript traits remain compatible. Declarations derive fields, method types/defaults, signals, constants and constructors. Native signal connections can generate Rust handlers, compiled by the next build. Native virtual declarations validate the pinned class/signature; actual event coverage is enumerated rather than assumed for every class.

[Persistence and loading](docs/PERSISTENCE_AND_LOADING.md) documents constructors/restoration, inert Inspector storage, text/binary round trips, shared Resources, UIDs/file moves, bounded WorkerThreadPool source requests and the main-thread boundary. Cyclic Resource serialization, native MethodInfo defaults, automatic static syntax, binary-only embedded-source discovery and arbitrary threaded behavior materialization remain explicit parity gaps. The expanded Linux gate requires the new contracts in addition to all previous regressions.

## Cargo, debugging and measurements

See [iteration and native debugging](docs/ITERATION_AND_DEBUGGING.md) for workspace/alias policies, offline builds, retention, the Linux GDB and Windows/macOS LLDB debugger dock, optional standalone debugger SDK and reproducible workloads. Native updates still need a new process/restart; batching remains experimental.

## Platform qualification and release acceptance

Use [F09–F10 release acceptance](docs/RELEASE_ACCEPTANCE.md) for native desktop/device campaigns, guarded GUI/CLI export, independent review and fail-closed promotion. Rust → Tools → Export Rust bundle publishes one ZIP only after successful builds; native Project → Export cancellation remains an explicit engine boundary. The native desktop workflow consumes one canonical ZIP on Windows/macOS VMs and checks installation, rendered editor, live staging, new processes, native debugger, upgrades/rollback and debug/release exports. The release’s exact source/ZIP-bound reports decide approval. Earlier smoke/device evidence and implementation presence do not approve a modified candidate or a stable release.

Development additions and precise limits are described in [language contracts, embedded sources and native export](docs/CONTRACT_COMPLETION.md). These changes require their own candidate qualification; published rc.2 evidence does not approve them.

Current delivery focuses on [remaining script contracts and individual proofs](docs/CONTRACT_FOCUS.md). Export and physical Android implementation are complete for qualified baseline 9cb3ebb; iOS is outside the delivery scope.

An optional, separately identified [modified-engine development profile](docs/CUSTOM_ENGINE_PROFILE.md) enables native defaults and static syntax. It is not a qualified replacement for the official profile; custom-profile exports are blocked pending matching templates.

The [next integration blocks](docs/NEXT_CONTRACT_STEPS.md) describe native resource moves, buffer/thread ownership, scheduling/persistence and individual proof coverage. The additional contracts-v2 engine remains optional and experimental.

For the current authorized execution order and exact resumption point, start with the [blocks 1–3 handoff](docs/HANDOFF_1_3.md). It distinguishes completed file transactions from the new core/API/threading work.
