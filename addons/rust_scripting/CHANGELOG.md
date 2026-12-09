# Changelog

This log describes changes to the installable Rust Scripting add-on. Release candidates require the Linux qualification gate; experimental features and unvalidated platforms remain separate; [the roadmap](docs/ROADMAP.md) distinguishes implementation from validated platform support.

## 0.1.12-dev.43 — rust-analyzer cancellation status

- Keep transient LSP cancellations out of the editor's last-error status. Retry active editor actions when rust-analyzer returns `ServerCancelled` (`-32802`).

## 0.1.12-dev.42 — lower memory use

- Validate the staged native candidate in place, avoiding a temporary copy of the debug library.
- Scan text scenes in chunks in the editor and build helper, and read and write resource graph UID headers separately from the graph payload.
- Start rust-analyzer on demand when there is Rust analysis work. An empty buffer list only updates an existing session.
- See the [500 MB memory measurements](docs/OPTIMIZATION.md#500-mb-memory-budget) for the exported Linux test project, editor, and clean build.

## 0.1.12-dev.41 — game development guide

- Add `docs/GAME_DEVELOPMENT_GUIDE.md` with tested examples in `examples/guide/` and `tests/guide_examples_smoke.py`.
- README: current status and per-OS prerequisites (Rust 1.94+, MSVC Build Tools on Windows, `py` launcher, rust-analyzer/rust-src, rustfmt).
- Documentation, examples and a test only; no runtime code changed from dev.40.

## 0.1.12-dev.40 — Windows C++ consumer linking

- The Windows C++ consumer probe compiles without GCC unwind tables so MSVC's linker accepts it.

## 0.1.12-dev.39 — C++ consumer extraction on Windows

- The C++ consumer probe extracts only the upstream headers it needs, within Windows' path limit.

## 0.1.12-dev.38 — UTF-8 formatting on Windows

- Format Rust buffers as UTF-8 on every host; non-ASCII source no longer breaks or garbles formatting on Windows.
- Find rustup's rustfmt through CARGO_HOME or the Windows user profile.

## 0.1.12-dev.37 — Windows C++ consumer and host-target cfg

- The C++ consumer contract probe builds with MinGW GCC on Windows, matching the official editor's ABI.
- The editor-actions probe checks the host OS's target cfg.

## 0.1.12-dev.36 — native copy retention on every host

- Qualification retires finished fixtures' .dll/.pdb/.dylib copies as well as .so, keeping Windows runs within the lab disk.

## 0.1.12-dev.35 — Windows local debugger probe

- The debug-instance probe sends one CLI debugger command per prompt, which Windows' single-read stdin requires.

## 0.1.12-dev.34 — Windows rename and probe fixes

- Rust renames on Windows no longer fail with "Server edit version is stale": document versions are matched by project path, not URI spelling.
- `qualify_contracts.py --only` rechecks selected probes. Remote-debug and navigation probes run on the Windows desktop.

## 0.1.12-dev.33 — scoped physics picking fixture

- The physics-manager probe alone answers pointer picking with a null direct space state; probes reusing its server source keep their own.

## 0.1.12-dev.32 — Windows-portable qualification probes

- Probes run on the Windows desktop: host export targets, LF fixtures, isolated editors keep the console launcher's GUI executable, host library suffixes and path separators, null direct space state for real pointer picking.
- `binary_sources.py` prints ASCII-escaped JSON so its output decodes under any Windows console code page.

## 0.1.12-dev.31 — native Windows contract books

- `tools/qualify_contracts.py` builds the per-contract proof book natively for the host profile; the policy names Windows probes for every mandatory contract. Rendered probes run on the Windows desktop.

## 0.1.12-dev.30 — per-worker Cargo caches

- Parallel qualification workers use separate Cargo target dirs; fixtures sharing one could reuse each other's build scripts and libraries.

## 0.1.12-dev.29 — parallel qualification workers

- `qualify_linux.py --jobs N` runs independent probes on isolated Godot workers; timing-sensitive campaigns still run alone.

## 0.1.12-dev.28 — diagnostic qualification modes

- `qualify_linux.py` gains diagnostic modes that never qualify: `--keep-going` lists every failure, `--preflight` runs the probes that most often failed late, and `--only` / `--changed-since` select steps. The official run stays fail-fast.
- The workspace control test waits, bounded, for a killed descendant to die instead of reading its state immediately.

## 0.1.12-dev.27 — frame-local native debugger scopes

- Native locals and watches read only frame-local DAP scopes. CodeLLDB's module-wide Static/Global scopes exceeded the DAP message bound on Windows.

## 0.1.12-dev.26 — release gate probe without mandatory gaps

- The release-gate probe proves a real candidate stays blocked through missing human acceptance, qualification and evidence, instead of assuming mandatory gaps remain.

## 0.1.12-dev.25 — physics server buffers and owner triage

- Add `RustPhysicsServer2D/3D` with typed `ServerQueries2D/3D` endpoints for `_body_test_motion`, `_body_collide_shape` and `_shape_collide`. Other server virtuals stay on the script; generated fallbacks report a missing required method.
- Declare owner-accepted limits: native default arguments and automatic static syntax on the official engine (still provided by the contracts-v1/v2 profiles), background behavior materialization and the TextServer glyph-buffer callbacks.
- Close the scope of cyclic resource persistence, thread-group dispatch and resource operation edits as implemented with documented limits.

## 0.1.12-dev.24 — safe profiler signature reads

- Add `profiling::recorded_signatures` for Rust callers and document that `copy_to` accepts only the engine's native `ProfilingInfo` array. The path-state probe passed a smaller binding-typed buffer and crashed the editor.

## 0.1.12-dev.23 — UTF-8 file operations on Windows

- Read and write every text file as UTF-8 instead of the Windows ANSI code page. Cargo manifests, scripts, workspace plans, journals and receipts with non-ASCII text no longer fail or decode incorrectly on Windows. A static test rejects new locale-dependent text I/O.
- Write qualification fixtures as UTF-8, fixing the Windows resource-graph probe.

## 0.1.12-dev.22 — declared contract limits

- Record `EditorVCSInterface._get_line_diff` and arbitrary reentrancy as owner-accepted limits with an explicit decision record. They stay in the inventory, are excluded from mandatory coverage and are listed by the release gate, which rejects a limit without a reason, date and decision owner.

## 0.1.12-dev.21 — cyclic graph dependency moves

- Rewrite `.rustgraph` dependencies in the contracts-v2 workspace transaction while preserving embedded UIDs and byte-exact undo.
- Restore dynamic Resource metadata when decoding cyclic graphs, including references back to the root.

## 0.1.12-dev.20 — platform-specific desktop qualification

- Record the Windows x86_64 desktop qualification as an individual contract tied to the candidate ZIP. Apply the macOS ARM64 qualification contract when macOS is announced.
- Require the native desktop workflow to pass before emitting its platform contract proof.

## 0.1.12-dev.19 — export publication on Windows

- Resolve the publication and rollback roots before checking whether an export path stays inside them. This allows Windows short paths and preserves protection against links that leave the output or staged payload.

## 0.1.12-dev.18 — editor placeholders and native C++ consumers

- Attach valid, uncompiled Rust source as a Godot editor placeholder until the editor starts with a compiled library.
- Verify networking, import support queries, mesh rename, physics, OpenXR modifier bytes, and script protocol callbacks through the official editor's public C++ API in a disposable project.

## 0.1.12-dev.17 — spatial audio and native static reflection

- Verify that the stock 3D audio player mutes and restores the captured audio in response to a Rust direct-space closest-point query.
- Verify native Script method visibility in the official engine and the contracts-v2 editor with its pinned build receipt.

## 0.1.12-dev.16 — native script editor and physics startup

- Open Rust definitions at their source line and preserve native file inheritance when the editor passes a quoted parent path.
- Dispatch the lifecycle initializer for typed Rust physics servers through the selected native provider.
- Exercise editor help, Inspector tooltips, signal handler creation, physics contact rendering, debugger inspection, materials, movie writer filters and the OpenXR modifier editor.

## 0.1.12-dev.15 — native script creation replay

- Record the native script creation dialog's successful completion before continuing through the editor checks.

## 0.1.12-dev.14 — native physics consumers and frame order

- Use stock shape and physics body nodes to verify solver-bias inputs and collision exception identity in 2D and 3D.
- Verify both Rust physics extensions receive sync, query flush, end-sync and step from the real engine tick, with matching step size and clean shutdown.

## 0.1.12-dev.13 — native version control, language tools and geometry

- Check Rust callbacks in the built-in version-control panel, script editor, scene importer, preview generator and geometry consumers.
- Attach validation errors to their source file and return warnings in the native editor format.
- Preserve the completed Rust frame for Godot's profiler and use the actual profiling array layout on the pinned official engine.
- Track paths of cached Rust source resources loaded by workers so the native debugger can reload them on the main thread.

## 0.1.12-dev.12 — native export platform, audio rate and debugger

- Exercise the Rust platform through the native Project Export dialog, including its preset features, validation, save filter and export arguments.
- Verify the sample rate by measuring the waveform resampled by the engine.
- Capture a Rust backtrace through the engine and evaluate a Rust frame expression through the native console debugger.

## 0.1.12-dev.11 — native editor, media and debugger contracts

- Exercise typed arguments, resources and engine objects in the native forwarding campaign.
- Verify debugger stack and scope data over the engine's remote debugging protocol.
- Exercise Rust import and export customizations in Godot, validate native video and animation delivery, and observe movie audio configuration.
- Replay guarded bundle publication and test how frozen evidence affects the stable release gate.

## 0.1.12-dev.10 — additional typed forwarding and editor cases

- Expand native forwarding coverage for networking extension objects, callable and typed-container arguments, and more physics, text and mesh metadata.
- Record the Rust source loader, language name and script constant-map contracts at their ordinary engine entry points.
- Verify grouped editor text edits, journal recovery, async LSP request handling and measured editor latency.

## 0.1.12-dev.9 — native forwarding contracts

- Exercise the reviewed native forwarding cases through public Godot calls in an isolated MainLoop and check the arguments and result for each virtual separately.
- Fix the native public-constant catalog to return the indexed name/value entries expected by Godot DocTools.
- Register independent proofs for the native language catalogs, MovieWriter lifecycle and existing authoring, editor, worker-handoff and debugger workflows.

## 0.1.12-dev.8 — editor graph and desktop profile probes

- Record additional script protocol and native audio factory/lifecycle proofs.
- Record the tested subset of SceneTree thread-group dispatch while keeping the full workflow partial.
- Exercise graph dependency rename, UID-preserving moves and native FileSystem duplication. Accept editor defaults for an empty container with one incoming reference when its type and content match.
- Run the native desktop qualification campaign against the pinned v2 editor and its matching templates, with separate evidence for v2 language and editor behavior.

## 0.1.12-dev.7 — reproducible native contract campaign

- Run the native contract probes from a single source archive. Collect Linux proofs according to the frozen probe policy.
- Observe eight additional ScriptExtension reflection entry points, including typed method and property metadata.
- Record rendered frames and callback-scoped stereo PCM through a dedicated MovieWriter factory.
- Persist graph UIDs atomically, preserve legacy graph readability and include the native graph loader in selected-resource exports.
- Build v2 Linux debug and release templates from the pinned engine sources and validate the chosen template before guarded export.

## 0.1.12-dev.6 — typed native endpoints and explicit graphs (development)

- Implement six 2D and six 3D query interfaces through native physics proxies, with callback-scoped exclusion contexts, bounded initialized buffers, correct real_t motion output and detach/revision/destructor-safe collider validation.
- Add native audio instances and per-instance runtime Resource factories with independent Send + Sync state, typed stereo frame access, silence on partial/panic and real AudioServer worker validation. Generic Variant pointers remain rejected.
- Add opt-in synchronized process/physics endpoints for real SceneTree thread groups, bounded scalar commands to main, generation cancellation and individual fallback when batching is enabled. Legacy script creation and unrestricted reentrancy remain main-thread/limited contracts.
- Add an explicit `.rustgraph` native saver/loader for mixed Rust/GDScript cyclic Resource/container identity with bounded validation, cleanup and atomic publication. Native `.tres`/`.res`, UID/editor/export workflows remain separate.
- Add native debugger/GDScript observations for owner, property type and returned script language. The placeholder ABI observation, eight native buffer interfaces and the remaining multithreading/editor contracts remain open. See [author APIs and limits](docs/NATIVE_ENDPOINTS.md). This increment does not promote platform or stable release support.

## 0.1.12-dev.5 — native core proofs and batch mutation fixes (development)

- Merge registrations made during batch iteration by owner identity, so `request_ready` plus reparenting cannot accumulate duplicate callbacks. Use a separate tree-change listener and binding-free schedule refresh to avoid recursively borrowing the running manager; disconnect the listener on exit.
- Add individual, engine-observed ScriptInstance ABI proofs using a checksummed disposable SDK copy with entry-only tracing. Include typed results/errors, property and signal reflection, notification direction, ownership, scene round trips, detach/replacement, refcounts and contained setter/reentrancy regressions.
- Reproduce opaque integer pointer delivery through native 2D/3D ray queries and individually test all 23 mandatory native buffer signature guards. These guards do not implement the buffer contracts. Thread-group dispatch, background behavior materialization and unrestricted reentrancy remain pending; batching stays opt-in/experimental.

## 0.1.12-dev.4 — cancellable workspace transactions (development)

- Prepare file operations in an owned Python worker without writing authored files; cancel from Tools, on shutdown or when the editor dies. Publish only after rechecking saved sources, UIDs, references, buffers and Project Settings under the build lock.
- Extend optional contracts-v2 operations to chained moves/permutations, safe closed-file deletions, autoload values and bounded GDScript/Rust-parent/shader reference adapters. Preserve UID/cache identities, exact-byte undo/redo and rollback. Stock-engine restrictions remain.
- Add real-editor cancellation/conflict/shutdown probes, abrupt process-exit recovery at each write boundary, dependency/buffer synchronization and source/archive/engine-bound evidence. This development increment does not qualify a stable release or expand platform/export support.

## 0.1.11-rc.2 — native desktop qualification candidate

- Make source archives reproducible across Windows/macOS/Linux checkouts: canonical POSIX receipt keys, LF vendor text including UID/ignore files, fixed ZIP host metadata and entry order. Preserve user Cargo files exactly.
- Activate immutable hash-named Windows debug DLL generations; live editor builds stage new code for a new process and retain transactional rollback without overwriting loaded libraries.
- Add an owned standalone LLDB DAP backend and pinned CodeLLDB SDK helper for Windows/macOS, with source-mapped adapter/pure-crate breakpoints, stepping, structural read-only variables, worker frames, bounded transport, stale-handle rejection and shutdown ownership. Retain Linux/GDB.
- Run native CI automatically for main/work branches and pull requests, retaining manual release qualification and canceling superseded runs. Extend native hosted VM campaigns to previous-release upgrade, injected failure, binary/full-install rollback, real debugger dock and guarded GUI/CLI export failure. Every VM consumes one canonical archive; platform approval requires its own complete source-bound result.
- Pin the upgrade baseline to 0.1.10-rc.2, disable incremental caches in validation, and keep native-restart, stock GUI-cancellation, experimental batching and stable-acceptance limits explicit. Prior Android evidence is version-specific and cannot qualify changed source.

## 0.1.10-rc.2 — platform and release-gate candidate

- Add guarded GUI/CLI export bundles, successful-hook acknowledgement, parser-error rejection before native staging, interrupted multi-file publication recovery and per-project wrapper ownership. Keep native Godot GUI cancellation explicitly unqualified.
- Add physical Android ARM64 debug/release, workers and pause/resume campaign; add pinned Windows/macOS native smoke runners with honest partial reports and verified official download hashes.
- Add source/ZIP-bound platform and stable readiness policy. Require actual mandatory-contract evidence and independent human/project acceptance; missing, partial, stale or cross-compiled-only reports cannot promote a stable release.
- Package the procedures, regressions and maintenance/migration contract. Retain native restart requirements, experimental batching and existing mandatory gaps.

## 0.1.9-rc.1 — Cargo, native debugging and workloads

- Qualify TOML-aware Cargo synchronization and incremental source inventory, Linux GDB native breakpoints/locals/worker stacks and source-mapped stepping, plus equivalent GDScript/Rust workloads and full previous-release upgrade/recovery campaigns.
- Fix completed-frame sample boundaries and require the full measured frame count in workload evidence. Preserve the same source archives between local and CI qualification.

## 0.1.8-rc.1 — typed authoring and native persistence candidate

- Derive typed fields, signatures/defaults, signals, constants, constructors and checked owner injection; retain the manual trait API and original-line compiler mapping. Generate handlers through the native Signals dock and compile direct dispatch without moving source lines.
- Validate explicit native virtuals against the complete pinned signature catalog; retain dedicated Node fast paths and distinguish AnimationNode's different `_process` ABI. Add actual GUI/tooltip/hit-test, shortcut, picking, Resource and AnimationTree event probes.
- Add weak-provider signal futures with emission, destruction and cancellation cleanup. Keep behavior main-thread-bound and owned-data work on Godot's pool.
- Initialize native attachments/duplicates before stored property restoration. Keep non-tool/placeholder Inspector storage inert; preserve typed-container hints and real field/separator identity.
- Add atomic author-source/UID writes, native FileSystem rename reconciliation and compiled UID mappings; add bounded cancellable source I/O with main-thread materialization, including PCK reads. Allow inert source previews without creating behavior on worker threads.
- Qualify text/binary persistence, shared/local-to-scene Resources, typed/nested containers, native multi-object Inspector/undo/warnings/handler generation and new-process UID resolution. Record the paired cyclic Resource saver limitation as blocked, not supported.
- Require new source-bound contracts, rendered editor and release-export reports in the Linux gate. Native defaults/static syntax/embedded scripts/threaded behavior/cyclic serialization gaps remain explicit; native updates still require new processes, and batching remains experimental.

## 0.1.7-rc.6 — independent source and asynchronous editor candidate

- Establish the independent plug-in repository, a pinned release profile and hash-verified durable upgrade baselines. Keep both archives source-only and game-independent.
- Inventory the pinned engine virtual methods and ScriptInstance ABI, including explicit no-ops, feature gaps, verification plans and ownership; require matrix drift checks.
- Replace production synchronous definition/hover/references/rename/quick-fix hooks with bounded, cancellable ticket-based actions and cached compatibility hooks. Coalesce open buffers, retry indexing/content-modified responses and retire analyzer clients without UI joins.
- Exclude ordinary TextFile tabs from script/editor identity pairing; refuse ambiguous associations rather than synchronizing or editing another file.
- Validate authored-source snapshots, UTF-16 ranges, paths, versions and marker integrity before multi-buffer preview/apply. Integrate grouped native undo/redo and actual keyboard shortcuts; write only on Save All.
- Format unsaved text in a bounded background rustfmt operation using its Cargo/workspace edition. Match editor icon sizes while preserving native Scene tree node icons.
- Add headless and rendered X11 action campaigns, source-bound UI latency/heartbeat gates, native template/signal/symbol paths and formatter/baseline/matrix regressions. Existing native-update, debugger, experimental batching and platform limits remain explicit.

## 0.1.7-rc.5 — Linux qualification candidate

- Keep completion/signature replies across slow workspace startup, publish only for the matching text/caret and bound/cancel pending requests. Retain diagnostic protocol errors and distinguish indexing from connection.
- Use a no-SIGPIPE Unix transport for the analyzer's stdin. Killing the analyzer must produce a disconnected state, rather than terminate the Godot host. Other platforms retain their pipe transport.
- Release the accessible language borrow during frame reaping and shutdown, allowing Godot to reenter its debugger while worker failures are reported.
- Add repeated debug/release lifecycle, reentrancy, async-scope, worker invalidation, panic recovery and shutdown campaigns; add actual CodeEdit scaling, memory, coalescing and analyzer-crash/restart tests.
- Add source-bound Linux release evidence, package/link/path audits, both ZIP bootstrap paths, previous-version upgrade and interrupted-build recovery. The gate requires rendered X11 and headless editor evidence and the existing complete regression suite.
- Exclude per-install generation tokens from source copies and reject them in release audits. Canonicalize receipt JSON so filesystem traversal order cannot change the source ZIP hash; retain previous-artifact provenance with qualification evidence.
- Separate navigation startup readiness from completion readiness in the live analyzer regression; explicitly suspend/resume its owned server to verify bounded navigation timeout and recovery. Document the remaining synchronous navigation limitation.
- Pin the validation dependency graph as an input. Qualification never overwrites a user project's dependency policy, enables batching by default or claims native hot replacement.

## 0.1.7-rc.4 — dynamic Inspector and debugger candidate

- Add owned dynamic property lists, schema-revision/explicit notifications, native revert (including nil), native property validation and shared usage-aware storage/snapshots.
- Refresh metadata after behavior leases, coalesce nested notifications and retain the previous cache after a provider panic. Most-derived declarations own inherited field access/defaults.
- Supply inherited source frames, native notification/class callback state and explicit helper scope/local capture. Preserve caught failure text/stacks without retaining native objects or attributing later errors to an old stack.
- Correct step-out depth for frames active before the pause; preserve async poll and worker-submission error origins without native debugger access from workers.
- Add independent Inspector/UndoRedo, scene/Resource/GDScript round-trip, metadata recovery, batching and real TCP breakpoint/stepping tests. Linux evidence does not establish cross-platform production readiness.

## 0.1.7-rc.3 — runtime safety and native callbacks candidate

- Preserve method/property metadata through reentrancy, queue typed property writes, add opt-in pre-callback property snapshots and contain setter panics.
- Add weak script-generation owner tokens, owner-bound worker results, cooperative cancellation, nonblocking handle destruction and terminal ParallelMap failures/cancellation. Shutdown still joins native jobs.
- Reject script-instance access on scene subthreads; use main-thread adapters and owned-data WorkerThreadPool computations. Require panic=unwind for containment.
- Add typed CanvasItem, Control, RigidBody2D/3D, Node warning, Resource local-scene and CollisionObject2D/3D callbacks, native-base validation and typed reflection.
- Fix debugger instrumentation introducing self borrows inside valid mutable-field scopes; automatic checkpoints are line-only and skip worker threads.
- Add independent-project debug/release runtime contracts, native-event evidence, shutdown proof and compile-failure safety probes. Full callback coverage/platform qualification remain pending.

## 0.1.7-rc.2 — startup and installation safety candidate

- Added a native headless editor documentation barrier, tested with cold --quit/--import sessions even when the GDScript dock plugin is disabled. The upstream engine defect remains distinct from this tested containment.
- Unified Build Rust/Build Editor/native rollback under one compile/validation/promotion lock, with a shared-cache artifact lock when configured.
- Validate native candidates in an isolated Godot process before journaled promotion of the library, version stamp, descriptor and history; recover interruptions and retain archives after restoration failures.
- Added receipt-based source upgrades with conflict detection, custom Cargo/user-file preservation, a full previous-installation copy and interrupted directory-swap recovery. Legacy upgrades require an extracted baseline.
- Added failure/death injection tests and independent-project startup/upgrade/native-rollback checks. Native rollback rejects a different/unknown plugin version.

## 0.1.7-rc.1 — portable scripting candidate

- Added bounded reentrant lifecycle/input/notification delivery after the active Rust callback and explicit rejection of nested synchronous Rust calls. Native Godot method fallback remains available.
- Fixed zero-reference RefCounted objects remaining in ObjectDB; the binding now allows Godot to destroy them. Failed constructors are checked for actual destruction by instance ID.
- Added Script resource `instantiate(arguments)`, one-shot parameterized initialization and `invoke_static(method, arguments)` with type/arity/default validation. These are explicit add-on APIs, not automatic GDScript static syntax.
- Added independent-project safety/factory tests and two-process ENet RPC validation with typed payloads, local execution, authority rejection and disconnect.
- Pinned godot bindings to 0.5.5 and included a pinned-toolchain Linux CI workflow in generated standalone repositories. Remote CI execution and other platform validation remain pending.

## Unreleased

- Added tree lifecycle, input and notification callbacks, preserving editor execution restrictions and inheritance ordering.
- Added Inspector PropertyInfo overrides, typed return/signal metadata, trailing method defaults, constants and RPC configuration hooks. Native instance default metadata remains empty to avoid a Godot 4.7 ABI crash; resource metadata and call dispatch expose/apply defaults.
- Added AsyncScope for main-thread signal/timer futures with behavior-owned cancellation and extension shutdown cleanup.
- Fixed debugger instrumentation accidentally capturing self inside static futures and closures; added checkpoints for the new synchronous callbacks.
- Added an isolated language-contract regression and optional standalone Linux release validation.


- Added the `RustObjectScript` contract, compatible `RustNodeScript` alias, and Resource/RefCounted templates in the Rust Tools menu. Invalid Godot base classes and node callbacks on non-node objects are rejected.
- Added explicit target builds and staging for desktop, Android arm64/x86_64 and iOS arm64, plus a prerequisite-gated CLI export wrapper. Mobile device support remains unvalidated.
- Added regressions for object lifetime, methods, Resource persistence, exported PCK loading, staging failures and the export prerequisite gate.
- Corrected README links to the bundled documentation.


- Prevented non-tool scripts and placeholders from executing callbacks/custom methods in the editor, including after source refresh and late script attachment. This fixes repeated gameplay InputMap errors while editing scenes; Inspector property access remains available.
- Preserved Godot processing flags under batching so `set_process(false)` and `set_physics_process(false)` stop the corresponding Rust behavior. Godot still enters each enabled script instance with a no-op callback; previous batching benchmarks must be rerun.
- Restored extracted behavior and the batch schedule after callback panics; batched panicking entries stop dispatching until a source revision refreshes them.
- Refreshed batched behavior and callback metadata when a script source revision changes, without waiting for a direct script method call.
- Added disposable batch semantics tests for processing flags, panic recovery and revision refresh.
- Made batching opt-in after current debug and release benchmarks found it slower than per-node dispatch for minimal callbacks.
- Deferred GDExtension activation on fresh Python installs until the EditorPlugin has loaded. Rebuilding an existing installation retains its descriptor.
- Kept headless bootstrap from starting a GUI editor during an automatic restart.
- Serialized `build_editor.py` compilation and staging for each installation, with an explicit wait message for concurrent builds.
- Added a pinned Linux clean-install smoke test covering both initial scans, concurrent helper builds, a recoverable Cargo failure, plugin activation, and an active-extension restart.
- Added [P0–P5 reliability gates](docs/RELIABILITY_PLAN.md). The immediate headless exit abort with an already active GDExtension remains open.

## 0.1.6 — 2026-10-27

- Added a manual upgrade guide for projects with an existing add-on and project-specific Cargo dependencies.
- Added troubleshooting for first builds, crate downloads, linker failures, Asset Store DNS, ZIP conflicts, and native editor restarts.
- Updated benchmark reproduction commands to refer to a selected current install ZIP instead of a historical release filename.
- No runtime or editor feature changes from 0.1.5.

## 0.1.5 — 2026-10-25

- Build Editor and Build Rust try cached Cargo dependencies offline first and retry online only when the local cache is incomplete.
- Kept separate source-only ZIPs for Python installation and Godot's ZIP importer.

## 0.1.4 — 2026-10-25

- Reduced periodic editor source scanning through incremental discovery and hash audits.
- Added a Godot ZIP without a project-root Python installer, avoiding that file conflict during a fresh import.

Earlier preview builds are not retrospectively itemized here. See [performance measurements](docs/PERFORMANCE.md) for the dates and methods behind reported timings.
