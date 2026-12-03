# Linux qualification and release decisions

The gate qualifies a specific source archive for **Linux x86_64, Godot 4.7.2.stable.official.ed1daf0bf and Rust 1.99.1**. The supported default is individual node processing. Resource/RefCounted contracts, owned-data Godot workers, source-only installation and restart-based native updates are included. Passing does not enable native hot reload, imply GDScript parity, qualify other platforms or promote experimental batching.

## Reproduce outside a game project

Python 3.11+, the pinned Rust toolchain with rust-analyzer/rust-src, a matching Godot editor plus debug and release templates, and Xvfb are required. Tools create their own virtual X11 display and never attach to the user's desktop. Rendered probes explicitly select OpenGL and Dummy audio; CI installs Mesa's software Vulkan driver and pins both Vulkan ICD environment variables to lavapipe, because Godot also probes RenderingDevice in the editor. Missing audio hardware or a globally selected headless ICD must not masquerade as plug-in failures. The action probe still rejects every engine/script ERROR; it never filters these startup failures out.

```sh
GODOT_BIN=/absolute/path/to/godot \
GODOT_EXPORT_DEBUG_TEMPLATE=/absolute/path/to/linux_debug.x86_64 \
GODOT_EXPORT_RELEASE_TEMPLATE=/absolute/path/to/linux_release.x86_64 \
CARGO_TARGET_DIR=/absolute/path/outside/project/cargo-cache \
python3 addons/rust_scripting/tools/qualify_linux.py \
  --output /absolute/path/outside/project/new-qualification \
  --previous-install-zip /absolute/path/to/previous-install.zip
```

The output directory must be new. The previous ZIP must match the version named in [the reviewed policy](../ci/linux-release-policy.json), currently 0.1.9-rc.1. CI retrieves a durable release asset pinned by SHA-256 in [the baseline manifest](../ci/baselines.json), retaining the source and asset provenance. Missing/replaced baselines block the gate; workflow artifact retention cannot change the selected baseline. An audited previous archive can still be supplied explicitly for offline qualification. Updating a baseline digest or validation lock requires review.

## Faster feedback before the official run

The official run stops at the first failure, so each regression found late costs a full campaign. Diagnostic modes find them sooner; none of them is ever a qualification:

- `--preflight` runs only the probes that most often failed late (`release-gate`, `path-state`, `native-cpp-consumer`, `native-buffer-guards`, `iteration`, `resource-graph`, `parallel-group`), after the normal package and build steps.
- `--only name[,name]` selects steps by name; `--changed-since REF` adds every step whose test script changed since REF. Both combine with `--preflight`.
- `--keep-going` runs the whole campaign and records every failure instead of stopping.

`--jobs N` runs the independent contract, authoring and rendered probes on N isolated workers; it applies to official and diagnostic runs alike. Each worker uses a hardlink of the pinned Godot binary (identical SHA-256) in its own self-contained directory with a private `editor_data`, so parallel editors never share editor settings, and export templates are shared read-only. Each rendered probe owns its X11 display. Each worker also has its own persistent Cargo target dir (`<CARGO_TARGET_DIR>-w<N>`; worker 0 keeps the configured one): Cargo identifies the plug-in crate by its workspace-relative path, so fixtures interleaved in one target dir would reuse each other's build scripts and libraries. A worker runs its fixtures one after another. Timing-sensitive steps (`iteration`, `workloads`, `runtime-campaign`, the headless and X11 editor scale/action campaigns and `package-campaign`) and the regression suite still run alone afterwards. `--jobs 1` keeps the historical serial order.

Diagnostic runs write `diagnostic.json` with all failures, passed and skipped steps, and a `qualification.json` whose status is `blocked` with `mode: diagnostic`. They produce no platform result, proof book or readiness report. Fix everything they find, then run the official fail-fast mode on the frozen ZIP for evidence.

## Mandatory evidence

- **Runtime:** debug and exported release; individual and opt-in batch modes; three independent process repetitions per combination; 128 lifecycle iterations per process. Check ObjectDB identities, live behavior baseline, pending futures, owner-generation cancellation, reentrant snapshot/write ordering, setter/worker panic recovery, pool drain and shutdown join. Expected injected failures must match the diagnostics; other errors fail the campaign.
- **Editor:** 4,096 Cargo modules; both adapter and pure-Rust buffers; 64 samples per kind; incremental edit/add/rename/remove; 512 cached duplicate and superseding requests; three analyzer process kills and explicit restart recoveries. The rendered test uses real X11/CodeEdit with software rendering. It does not stand in for every manual editor click path.
- **Packages:** source-only/path/link/dependency audit of both ZIPs, three clean editor bootstraps per archive, a real previous-version upgrade with a custom Cargo library and user file, rejected-upgrade preservation and recovery after killing the helper/compiler process group.
- **Regressions:** Rust/macro tests, live analyzer, export/transaction gates, Inspector/UndoRedo and TCP debugger, worker/native-class/lifetime contracts, source upgrades, two-process RPC, batching and clean install.

A first headless bootstrap may require one documented restart to load the newly built native language. The next process must expose the language. The test does not silently retry arbitrary failures. Upgrade and interruption tests operate with the editor closed; native files are validated before promotion.

## F03–F05 source-bound contracts

The gate additionally requires typed authoring/error mapping and preservation of the last valid binary; actual native GUI, shortcut, picking 2D/3D, AnimationNode and Resource events; signal-future emission/provider-free/cancel/owner cleanup; persistence and async source handoff in debug and exported release; and Inspector/native signal-generation campaigns in headless and rendered X11 modes. Reports must contain their required checks, display/export mode and the same archive/toolchain provenance. Missing or partial new reports block a release even when all older regressions pass.

The persistence campaign includes a separate paired negative cyclic-Resource probe: it expects only the exact pinned native saver diagnostics and confirms the same missing back-reference for GDScript and Rust. That test records an engine limitation, not cyclic serialization support. See [persistence and loading](PERSISTENCE_AND_LOADING.md). All positive editor/runtime probes reject ERROR lines.

## Measured limits

The canonical values are in the policy JSON. The current guards require periodic scan and initial completion-call p99 at most 100 ms, warm suggestions and diagnostics p99 at most 2,000 ms, no outstanding requests after drain, at most 64 pending requests and 32 cached completion contexts, and at most 128 MiB analyzer RSS growth across the superseding-request burst. These are regression guardrails for shared CI machines, not FPS guarantees or minimum-RAM claims. Initial indexing is reported separately.

Quantiles use nearest-rank samples, with sample counts recorded. A 64-sample p99 is effectively the maximum observed sample; this is not a statistical guarantee about all workloads. RSS is sampled after warm-up and before analyzer restart, so a restart cannot hide burst growth. A complete fresh workspace can have substantial steady-state analyzer memory even when the growth test passes.

Definition, hover, references, rename, quick fixes and formatting now use the asynchronous [editor actions contract](EDITOR_ACTIONS.md). Both headless and rendered X11 action campaigns are mandatory, including native keyboard/symbol paths, templates/icons, existing signal handlers, stale multi-file edits, paused-analyzer cancellation and restart. API-call p99 and restart-call time must be at most 100 ms; frame-heartbeat p99 must be at most 250 ms. These loose CI regression ceilings do not describe the typical measured latency. The separate scale campaign records cold indexing and kills/restarts the analyzer three times.

The complete virtual/ScriptInstance inventory must regenerate without drift. The full regression set now includes 16 named families, adding durable-baseline verification, contract-matrix drift and the bounded formatter to the previous 13.

## Decisions and artifacts

`qualification.json` is `qualified` only when every requirement passes for the same Godot ZIP SHA-256. Missing/failed reports, another archive's report, reduced counts, absent rendered-editor evidence, missing baseline, latency/capacity regressions or incomplete existing regressions produce a nonzero exit and a blocked result. Logs and JSON reports are retained even on failure.

A qualified candidate is eligible for review/promotion within the declared profile. The tool does not publish tags, merge branches or mark unrelated features stable. Release artifacts should retain the source digest, policy, toolchain and CI provenance. The source ZIP remains free of generated bridges, native libraries and user-specific Cargo dependencies; the validation lock is a test fixture rather than the user's project lock.

## Faults caught by the first campaign

The analyzer crash test exposed SIGPIPE when Godot wrote to a dead child stdin pipe. Unix builds now use a UnixStream transport whose writes suppress SIGPIPE without changing process-global signal handling; the background writer also has a bounded write timeout. The failure becomes a disconnected state and can recover through analyzer restart.

Repeated worker failures exposed debugger reentrancy while the language frame held an accessible mutable borrow. Frame reaping and shutdown now use the Godot base guard, allowing error reporting to reenter the language safely. Panic containment restores the extracted behavior, not arbitrary field mutations or engine side effects; use the documented runtime contract.

## Native-copy retention during qualification

Completed, passing cases retire their regenerable `.so` copies under fixture `staged`/`export` directories before the next independent case. A `native-retention.json` records path, size and SHA-256 before deletion and marks completed retirement. Source inputs, logs, reports, screenshots and source ZIPs remain; shared Cargo caches and user/game directories are never cleanup targets. Old-style regressions retire copies only after a successful process return. Rebuild a disposable fixture to replay its native executable.

This keeps the complete cold-run CI campaign within runner disk capacity rather than reducing repetitions or suppressing failures. The earlier CI candidate ran out of disk while linking the batch regression after passing all new contracts; that was an infrastructure failure, not qualified evidence. The final source still requires its own complete local/CI gate.

Cancellation probes use a one-second wall-clock deadline and record cancellation latency. The coordinator polls at 100 ms; a fixed number of rendered frames is not a duration when X11/VSync settings change. The caret probe also verifies an actual caret change and a successfully queued request. This removes a frame-rate-dependent test assumption without suppressing stale replies or changing the runtime/editor implementation.

The F09 candidate also requires the real guarded-export dialog in both headless and rendered X11 modes, CLI rejection of broken Rust, and recovery of interrupted multi-file publication. Its profile result and separate candidate/stable readiness reports preserve the final archive identity. A blocked stable report is not overridden by Linux qualification.

## Development contract extensions

The campaign also requires `language_contract_smoke.py`, `resource_edits_smoke.py` and `native_export_smoke.py` (file operations/export in headless and X11), plus workspace transaction and contract-proof unit regressions. Language assertions distinguish actual engine delivery from typed binding calls. A zero native entry count does not count as proof.

The runner emits `contract-evidence.json` plus individual hashed proof files. Each proof binds the immutable source commit, exact source ZIP, pinned tools, target profile and reviewed probe/check mapping. Partial implementations remain partial even when their limited tests pass. See [contract completion](CONTRACT_COMPLETION.md).
