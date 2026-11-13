# Iteration, Cargo and native debugging

This add-on compiles Rust. Edited source becomes executable in a **new game process**; an editor using the native library needs a restart. Saving source or stepping in a debugger does not replace loaded native code.

## Project libraries

**Sync Libraries** discovers Cargo libraries inside the project, excluding the add-on, installation backups, symlink directories, `.gdignore`, `target`, `.godot`, `.codex`, `.git`, `build` and `dist`. Virtual workspace roots are not libraries; member libraries with `src/lib.rs` or `[lib]` are discovered. Marked adapters depend on these ordinary libraries. Pure Rust files remain unmarked.

The synchronizer parses TOML with Python 3.11+. It replaces only the auto-discovered dependency block, atomically. Existing aliases (`package`), multiline dependency tables, features, optional/default-feature settings, workspace inheritance and target/dev/build dependencies remain authoritative. An existing conditional dependency is **not** silently made unconditional. Such a crate may therefore be unavailable to adapters on another target; configure that deliberately in Cargo.

To exclude a discovered library from automatic inclusion:

```toml
[package.metadata.rust-scripting]
sync = false
```

This does not remove a user-written dependency. Auto-generated paths follow a moved manifest on the next sync. A stale user-owned path fails with an actionable diagnostic instead of being rewritten. Duplicate package names and malformed markers abort before writing. Removing a library referenced by a user-owned dependency is rejected until that dependency is explicitly removed. Upgrades preserve user Cargo text.

When a project has an enclosing Cargo workspace, sync gives the bridge its own empty `[workspace]`, unless it already has one or explicitly inherits workspace dependencies. Game libraries retain their workspace. If the bridge explicitly inherits workspace dependencies, register it as a member in that enclosing workspace yourself; its policy remains yours.

Sync and all builders share the project lock. Sync fails promptly if compilation/export owns that lock; retry afterward. It does not block the editor waiting for a long build.

## Build inputs, network and recovery

The editor/export builders compute a stable inventory of marked scripts, content digests and UID sidecars. Generated mirrors are written only when different. Staging, Cargo output and unrelated project assets are not bridge inputs. Pure libraries are tracked by Cargo through their modules/dependencies. Include, remove or change the marker and the inventory changes. Direct `cargo build` remains supported with conservative directory discovery; use `build_editor.py` for the restricted incremental path.

```sh
python3 addons/rust_scripting/rust/build_editor.py --godot /path/to/godot --activate
python3 addons/rust_scripting/rust/build_editor.py --godot /path/to/godot --network offline
python3 addons/rust_scripting/rust/build_editor.py --godot /path/to/godot --retain-builds 3
```

`--network auto` (default) tries cached dependencies first and retries online only for a missing Cargo cache. `offline` never enables network access and requires the complete cache; it cannot install absent dependencies. `online` uses Cargo's normal policy. Environment equivalents: `RUST_SCRIPTING_NETWORK` and `RUST_SCRIPTING_RETAIN_BUILDS`.

Retention accepts 2–32 archived builds (default 3), always preserving current/rollback history. Rejected candidates are removed; orphan archives from an interrupted validation are pruned on the next promotion. Failed probes do not overwrite rollback metadata. Candidates are validated in an isolated Godot process before promotion. Failed validation, compiler/linker errors or interrupted transactions preserve/recover the last working binary. Shared Cargo caches also have an artifact lock spanning compilation, validation and staging. Lock wait is bounded to ten minutes. Cancellation tests terminate the owned process group, rather than only a parent while its compiler keeps running.

A successful build means **compiled and validated/staged**, not loaded into the current editor. The dock compares loaded and staged hashes and offers restart. A new debugger session starts a new game; stop the previous session before rebuilding if you need to inspect the new code.

## Native debugger: Linux/GDB

Install GDB with Python/Rust support (`gdb` on PATH), or set `RUST_SCRIPTING_GDB` to its executable. No debugger binary is distributed. Python 3.11+ and `rustc` are also required. The pinned test backends are Debian GDB 16.3-1 locally and Ubuntu GDB 15.0.50.20240403-0ubuntu1 in CI. Rust's toolchain pretty-printers are loaded explicitly; arbitrary project GDB startup/auto-load scripts are disabled. Symbols come from the normal Cargo debug build. Qualification records the backend version; Windows/macOS use the LLDB backend below; platform support still requires the complete source-bound native campaign.

1. Build Rust and configure the project's main scene.
2. Open **Rust → Native Debugger → Session**.
3. Add a breakpoint using `res://...` and a one-based line, or **Breakpoint at caret** for the current Rust editor tab. Original adapter paths map to compiled mirrors; pure crate files use their original source directly.
4. Click **Run**. Use **Pause**, **Continue**, **Over**, **Into**, **Out** **Panic** (Rust unwind breakpoint) and **Modules**.
5. Choose a thread/frame to inspect its actual native stack and locals. Enter a read-only watch such as `actor.health`, `actor.mode` or `values[0]`; structs/enums/containers can expose children through GDB's Rust pretty-printers. Expand a nested field by watching its path.
6. **Stop** closes the owned backend/game. Start a new session for a new binary/process.

The dock uses bounded authenticated loopback JSONL to an owned Python GDB/MI backend. Requests, records, displayed output, variables and frames are bounded. Handles are scoped to the current stop; stale replies/handles are rejected. Editor polling is nonblocking; native commands run outside the editor process. Disconnect/timeout closes the backend and its game. It cannot attach to an arbitrary PID or debug the current editor.

Watches accept names, fields and constant indices. Function calls, assignments and arbitrary expressions are rejected; GDB inferior function calls are disabled too. This is memory/value inspection, not arbitrary code evaluation. Existing explicit snapshot debugging remains available as fallback.

Native stacks show the executing callback/helper/worker. A suspended Rust future has no continuous native call stack spanning its previous poll; inspect its stored state or the next poll instead. Optimized/inlined code may omit variables, merge lines or move breakpoints. Missing/stripped symbols cannot produce source locals. Debug symbols/source must match the loaded binary; editing a file does not update that binary. Source-only reload is not native hot reload.

Protocol implementation uses [GDB/MI](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI.html), including [variable objects](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Variable-Objects.html). Cargo directory-watch behavior is described in the [Cargo build script reference](https://doc.rust-lang.org/cargo/reference/build-scripts.html#change-detection).

## Reproducing qualification and measurements

Run outside game projects, with `GODOT_BIN`, `CARGO_TARGET_DIR`, `CARGO_BUILD_JOBS=2` and, for release measurements, `GODOT_EXPORT_RELEASE_TEMPLATE` configured:

```sh
python3 addons/rust_scripting/tests/test_cargo_sync.py
python3 addons/rust_scripting/tests/test_build_ownership.py
python3 addons/rust_scripting/tests/test_native_debugger.py
python3 addons/rust_scripting/tests/iteration_smoke.py --output /external/evidence/iteration
python3 addons/rust_scripting/tests/workload_campaign.py --output /external/evidence/workloads --repetitions 3
python3 addons/rust_scripting/tests/runtime_campaign.py --output /external/evidence/runtime --seed 6060801
```

Output folders must be new. `iteration_smoke` distinguishes a first extension build with a shared dependency cache, incremental builds and no-change builds; its first measurement is not a completely empty Cargo cache. It checks native breakpoints in an adapter and an independent pure crate, stepping, structs/enums/containers, scopes/modules, worker threads, panic source, stale handles, new sessions and the real dock protocol. Transaction tests inject write failures/ENOSPC and process death. Runtime campaigns retain seeds and per-iteration destruction choices for replay; the same seed is used across profiles/modes.

The workload campaign measures 32/256 instances across calculation, synthetic AI/HFSM, node API, signals, Resources, allocations, Variant conversion and dispatch, plus Godot WorkerThreadPool jobs with equivalent pure computations. Rust/GDScript and individual/batch results must agree before timing is accepted. The probe waits for completed end markers, freezes processing before reading results, and requires exactly 144 callbacks per instance (16 warmup + 128 measured). Alternating startup phases exercise entry before/after a frame signal, preventing an off-by-one signal-count race. Debug and exported release run separately, alternating mode order. Reports record CPU/platform, repetitions and mean/median/p95/p99. Samples measure CPU time between process markers, excluding rendering/VSync; **they are not whole-game frame time or FPS**. Worker timings include queueing and main-thread polling.

The fixture's 100ms CPU p99 ceiling catches catastrophic regressions; it is not an aspirational frame budget. Compare workloads on the same CPU/toolchain/profile and review relative changes. Local and CI CPUs provide distinct measurements, not a promise for every device. Existing ordering/pause/priority/thread-group/mutation regressions remain mandatory. Batching remains experimental because independent numerical equivalence does not establish universal mixed-language/tree-order equivalence. No universal 0.5µs callback or FPS guarantee is made.

Sanitizer coverage must be identified by name and actual execution. Seeded campaigns and Rust ownership tests are not substitutes for ASan/TSan/Miri; this release does not claim sanitizer certification for the GDExtension/engine boundary. See [native integration plan](NATIVE_INTEGRATION_PLAN.md), [performance](PERFORMANCE.md), [reliability](RELIABILITY_PLAN.md) and [export limits](EXPORTING.md).

## Windows/macOS: standalone LLDB DAP

The same Native Debugger dock selects GDB on Linux and LLDB DAP on Windows/macOS. Install Python 3.11+ (`py` on Windows), a matching Rust debug build and a standalone `lldb-dap` executable on PATH, or set `RUST_SCRIPTING_LLDB` to the adapter. To use the exact backend selected for validation:

```sh
python addons/rust_scripting/tools/fetch_native_debugger.py --output /absolute/path/to/debugger-sdk
```

Set `RUST_SCRIPTING_LLDB` to the printed adapter executable before launching Godot. The helper downloads SHA-256-pinned CodeLLDB 1.12.3 for Windows x86_64, macOS ARM64 or Linux x86_64; VS Code is not required. It is an optional external tool, not embedded in the plugin ZIP. Keep the SDK's license notices with the downloaded files. See the [CodeLLDB release and license](https://github.com/vadimcn/codelldb/releases/tag/v1.12.3), [manual](https://github.com/vadimcn/codelldb/blob/v1.12.3/MANUAL.md) and [LLDB DAP documentation](https://lldb.llvm.org/use/lldbdap.html).

`RUST_SCRIPTING_DEBUGGER_BACKEND=lldb` selects DAP explicitly on Linux for testing; `gdb` selects MI, and `auto` is the default. The DAP backend launches only its own game, exposes bounded structural reads of locals/fields/constant indices, rejects function evaluation and arbitrary attach, invalidates handles at every stop, and closes its launched game on disconnect. CodeLLDB uses an authenticated adapter-to-client TCP channel separate from process stdout/stderr; a debuggee inheriting Windows console handles cannot corrupt DAP framing. MSVC PDBs accompany each archived DLL generation; LLDB uses its integrity-checked symbol directory, including after rollback, instead of assuming debug info is embedded in the DLL. Windows uses an owned kill-on-close Job Object. Variables omitted by optimizations and suspended future call stacks cannot be reconstructed. LLDB stack inspection loads eight frames per page (up to 64); the dock’s arrow buttons request another page and preserve absolute frame IDs for locals/watches. Automatic disassembly of stripped engine internals is disabled. Other adapters/versions are not automatically qualified by supporting DAP.

The native desktop workflow builds one canonical source ZIP, verifies native packaging produces the same bytes, and makes both hosted VMs consume that exact hash. Each campaign exercises the rendered editor, live staging plus a new game process, native rollback, previous-release upgrade with custom Cargo dependencies and injected failure, real debugger/dock, and successful/failed guarded exports. These are native Windows/macOS virtual machines; cross-compilation alone never passes the gate. Raw logs and JSON identify the source commit, source ZIP, SDK hashes and runner image.

Validation uses `CARGO_INCREMENTAL=0` to avoid large incremental caches. Installed SDKs, rollback generations and published evidence are retained independently of regenerable compiler/download caches. No test or distribution is written into a consumer game project.
