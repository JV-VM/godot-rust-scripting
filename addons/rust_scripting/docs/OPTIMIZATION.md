# Rust add-on optimization tasks

This list covers the Rust language integration and editor workflow. Measure editor responsiveness and build behavior on a representative project before changing the compilation model.

## Implemented

- **Coalesce background builds:** wait 400 ms after the latest queued change before starting Cargo. The synchronous Play/build callback still builds immediately. A change during a running build queues another build after the current one finishes.
- **Send changed editor buffers only:** cache each open Rust buffer's editor identity, length, and content hash. Clear the cache when rust-analyzer is restarted so every open buffer is sent again.
- **Reduce icon work:** cache the marked/unmarked icon decision for each Rust file, invalidate it on FileSystem changes, and recheck after 15 seconds to cover changes that bypass Godot's scan. Poll visible FileSystem and script-list icons every two seconds, with immediate refresh on relevant editor events.
- **Avoid a redundant analyzer restart:** Sync Libraries leaves rust-analyzer running when it finds no manifest changes.
- **Keep unchanged staging read-only:** `build_editor.py` no longer rewrites archived version history when the built and staged libraries match. See the [performance baseline](PERFORMANCE.md) for before/after behavior.
- **Record a repeatable baseline:** `tools/benchmark_plugin.py` measures editor work in disposable Godot projects and Cargo builds in an isolated fixture.
- **Reduce callback dispatch cost and unnecessary scheduling:** source revisions use a shared atomic counter; callback names are cached per instance; the debugger state is sampled once per frame; inactive profiler/debugger paths skip instrumentation, and rare source refresh and custom method paths are separated from lifecycle dispatch. Only implemented lifecycle callbacks are scheduled, including inherited callbacks. The release empty-callback median fell from 1.702 to approximately 0.56 µs across benchmark runs; a reproducible 0.5 µs has not been established. See [performance measurements](PERFORMANCE.md).
- **Offer experimental batching:** each script keeps its own compiled state and editor attachment, while one native runtime callback traverses active Rust behaviors per frame or physics tick. The earlier pinned-core speedup depended on suppressing Godot's per-node processing flags, which broke `set_process(false)`. With those flags preserved, a 2026-10-30 benchmark found batching slower than direct dispatch for a tiny integer update in both debug and release. Per-node dispatch is now the default; opt into batching with `rust_scripting/batch_callbacks = true`. See [batch measurements](PERFORMANCE.md#batched-rust-callbacks-2026-10-25).
- **Discover source changes incrementally:** cache the source inventory and signature. Godot FileSystem events compare source names, then spread content hashing across frames. Each one-second editor check examines timestamps for at most 64 known files and hashes 16 files to catch edits with unchanged metadata; every 30 seconds it compares tracked directory names without hashing known files. The final source-only ZIP measured a 2.034 ms median periodic check with 500 additional Rust files, compared with the earlier 9.281 ms full-signature baseline for 501 files. Edits, additions, and removals were verified separately. See [incremental scan measurements](PERFORMANCE.md#incremental-source-discovery-2026-10-25).

## 500 MB memory budget

Native validation loads the candidate in place in an isolated Godot process. The editor and build helper scan text scenes in chunks. Resource graphs read and write UID headers separately from the graph payload. An empty set of open Rust buffers can close documents on an existing rust-analyzer session without starting a new process.

Measurements used Godot 4.7.2 on Linux x86_64 with per-command memory limits and swap disabled. Native validation of the same 172 MB debug library dropped from 392 MB to 48 MB of peak cgroup memory. The build helper indexed a 600 MB text scene with about 19 MB of peak process RSS under a 200 MB cgroup. The previous helper was killed under a 500 MB cgroup on the same input.

The small release export in `tests/object_export_smoke.py` ran with the Compatibility renderer under X11 at **220 MB peak process RSS** and **102 MB peak cgroup memory**. The Godot editor exceeded the 500 MB limit even on an empty project with no add-on. A clean Rust build also hit the limit in `gdextension-api` with one Cargo job and debug symbols disabled. Game assets, renderer, and target platform affect the runtime budget.

## Next tasks, in priority order

1. **Benchmark useful Rust workloads.** The batch probe measures a small per-instance Rust state update, and the older frame probe measures empty callbacks. Add a representative CPU-heavy Rust task and a matching GDScript task before making claims about gameplay speedups.
2. **Narrow Cargo change tracking.** The build script watches broad project directories. The first version-history write triggers one extra rebuild after staging. Preserve discovery of newly added marked scripts while preventing generated and staged artifacts from invalidating a clean build.
3. **Bound rust-analyzer requests.** The native client currently pulls diagnostics every second and semantic tokens every two seconds for an open file. Track requests in flight and avoid sending another request for the same file until the earlier one completes or times out. Preserve updates caused by edits in other files.
4. **Control local build artifacts.** Debug `target/` and archived native libraries account for most add-on disk usage in a working checkout. Keep release ZIPs source-only; investigate configurable archive retention and platform-safe deduplication before changing rollback behavior. Never remove a user's Cargo cache automatically.
5. **Validate scanning at larger scale.** Repeat the periodic and event-driven measurements in real projects with thousands of Rust files. When tracked source names change, rebuilding the inventory still costs one editor-thread scan. Tune the batch sizes against responsiveness and change-detection latency on those projects.

The source-only distribution excludes Cargo `target/`, staged libraries, and generated mirrors. Working-checkout disk size is therefore different from install-package size.
