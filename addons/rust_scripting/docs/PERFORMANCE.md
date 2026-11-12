# Rust integration performance baseline

Measured on 2026-10-25 with Godot 4.7.2 headless, Rust 1.99.1, Linux x86_64, and a 13th Gen Intel Core i5-13420H (12 logical CPUs). The benchmark extracts the source-only ZIP into temporary Godot projects and loads a matching native GDExtension. No test sources are placed in the game project. Raw results are kept outside the project in `godot-rust-scripting-distribution/benchmark-2026-10-25.json`, `build-benchmark-2026-10-25.json`, `cold-build-benchmark-2026-10-25.json`, and `release-runtime-benchmark-2026-10-25.json`.

## Editor operations

Each fixture has one open pure Rust file. The second also has 500 additional, small, unmarked `.rs` files. Times below are medians of repeated calls after Godot has loaded, except the explicitly cold calls (one sample). The icon classification row visits all additional files. The analyzer sync measurement uses a counting stub so it isolates the editor plugin's dispatch work.

| Operation | 1 Rust file | 501 Rust files |
| --- | ---: | ---: |
| First source signature | 0.355 ms | 14.175 ms |
| Unchanged source signature, 25 calls | 0.184 ms | 9.281 ms |
| Forced source hashing, 3 calls | 0.216 ms | 14.417 ms |
| First icon classification of extra files | — | 7.647 ms |
| Cached icon classification of extra files | — | 1.341 ms |
| FileSystem icon refresh, 10 calls | 0.023 ms | 1.985 ms |
| First open-buffer analyzer sync | 0.028 ms | 0.032 ms |
| Unchanged open-buffer sync, 30 calls | 0.003 ms | 0.002 ms |

The counting analyzer received one initial buffer sync and zero more for unchanged buffers. In the 501-file fixture, a warm refresh through the real native analyzer bridge took 0.049 ms median over 10 calls. In that earlier client, rust-analyzer reported `ready` after 101 ms; that status marked the LSP initialization handshake, **not** completion of workspace indexing or completion latency. Total headless process time was 4.4 s and 5.6 s respectively, one run per fixture. These totals include Godot import, benchmark operations, and analyzer startup, so they are not isolated editor startup measurements.

At the time of this baseline, the 9.281 ms unchanged signature scan ran on the editor thread once per second. FileSystem icon refresh added about 2 ms every two seconds. These are synthetic small files; timing will change with directory layout, storage, file size, and simultaneous editor activity. The periodic source scan was subsequently made incremental, as measured below.

## Asynchronous editor completion (2026-11-10)

The old client waited up to 650 ms for each completion reply and discarded late results. With one logical CPU shared by the test and three load processes, the attached-script test failed twice. The new client returned the initial request in **24–31 µs** and passed both runs, preserving valid replies that took **17.27–17.32 s**. This measures the client call and server reply separately; it does not indicate that indexing itself became faster.

In the Godot 4.7.2 headless editor smoke test, initial `CodeEdit` requests took **0–1 ms** at the engine timer's resolution. Without a second user request, the editor received `String::new` in both a marked node script and a pure Cargo module. These are small samples in a disposable project. CI runs the real editor smoke test and the Rust request-state regressions.

## Incremental source discovery (2026-10-25)

The editor now caches the source inventory and signature. Its one-second check samples up to 64 file modification times and hashes 16 known files. A FileSystem event waits 400 ms for further changes, compares tracked source names, then hashes known files in batches of 16 per editor frame. Every 30 seconds it compares source names in tracked directories without hashing unchanged files. This also detects new files when directory timestamps have only one-second precision.

In a disposable Godot 4.7.2 headless fixture with 504 tracked files, 24 direct calls to the periodic check had a **1.936 ms median** and **2.532 ms maximum**. The earlier full-signature baseline was **9.281 ms median** with 501 files. These are different runs and slightly different file counts, so the roughly 79% reduction is indicative rather than a controlled paired result. A steady 30-second fallback check with unchanged names took 5.631 ms in one sample. Discovering a newly added file through that fallback required a one-time 13.974 ms inventory in another sample.

The packaged v0.1.4 ZIP was then measured with the updated benchmark probe and 500 additional Rust files. Its periodic check took **2.034 ms median**, **3.407 ms p95**, and **3.696 ms maximum** over 25 direct calls. The older 9.281 ms figure used the prior full scan, a different fixture run, and a slightly different number of tracked paths; the apparent reduction is about 78%, not a paired estimate. The packaged run is recorded outside the project in `godot-rust-scripting-distribution/incremental-scan-benchmark-2026-10-25.json`.

The same fixture verified that a known external edit queued a build after eight manual periodic checks; addition and removal through FileSystem events updated the inventory. A same-length edit with its cached timestamp deliberately held equal was found by the hash audit after 32 checks. At the normal one-second cadence these counts correspond to approximately eight and 32 seconds when no FileSystem event arrives. A live FileSystem event for an edited known file queued a build after 628 ms in one headless run. New files without an event are discovered by the 30-second directory-name comparison. These timings describe editor discovery work, not the subsequent Cargo build or rendered frame rate.

## Build and staging

The build fixture has one marked Godot Rust script. `cargo build --offline` was timed with a clean target and with an existing dependency cache. The helper's staging step was timed separately. An edit changes executable code and the benchmark checks that Cargo recompiles the crate.

| Operation | Clean Cargo target | Reused dependency cache |
| --- | ---: | ---: |
| First debug build | 44.365 s | 2.927 s |
| First unchanged build after staging | 0.609 s | 0.665 s |
| Settled unchanged build | 0.026 s | 0.031 s |
| Edited script build | 1.079 s | 1.084 s |
| First stage | 0.196 s | 0.199 s |
| Unchanged stage | 0.194 s | 0.220 s |
| Edited-script stage | 0.530 s | 0.499 s |

The first stage writes version history beneath the project tree. Cargo's broad directory watch causes one extra compile on the next command. The following unchanged command is clean. Previously, `build_editor.py` rewrote version history on every unchanged stage, causing repeated compiles; it now preserves that file when source and destination match. The benchmark verifies the unchanged history timestamp and that an edited script triggers compilation.

In a separate clean-target run limited to one Cargo job, the first debug build took 67.8 s and the release build took 215.9 s. These timings reflect dependency compilation on this machine and should not be compared directly with the parallel build table above.

## Runtime callback dispatch

The runtime fixture attaches a compiled Rust script and a GDScript to separate nodes. It invokes their empty `_process` methods through `Node.call` 50,000 times per sample, with three samples in alternating order. The figures are paired medians in the same headless Godot fixture:

| Library used for the Rust script | Rust `_process` | GDScript `_process` | Rust/GDScript ratio |
| --- | ---: | ---: | ---: |
| Debug | 6.480 µs/call | 0.079 µs/call | 82.1× |
| Release | 1.702 µs/call | 0.089 µs/call | 19.1× |

This measures the fixed cost of dynamic script callback dispatch through the original bridge, including its state-refresh, debugging, and profiling checks. The release build reduces that cost substantially, but the empty Rust callback remains much more expensive than the empty GDScript callback. The test does not measure normal frame scheduling or useful Rust work inside the callback. A compute-heavy callback can amortize fixed dispatch cost; that outcome still needs a workload benchmark.

## Callback optimization (2026-10-25)

`RustScriptInstance` now compares a shared atomic source revision before borrowing the Godot script resource. The callback path creates source paths and debug frames only when the debugger is active. Profiling uses an atomic active flag and constructs its signature only while profiling is enabled. At this stage, the method name was converted once per call.

The source-only install ZIP was built into a disposable Godot 4.7.2 project. The revised runtime probe also changes a script's source, then checks that the behavior is rebuilt and its exported state survives the revision. Each callback result is the median of three 50,000-call samples:

| Library | Before Rust | After Rust | After GDScript | Approximate Rust reduction |
| --- | ---: | ---: | ---: | ---: |
| Debug | 6.480 µs/call | 2.682 µs/call | 0.101 µs/call | 59% |
| Release | 1.702 µs/call | 0.807 µs/call | 0.103 µs/call | 53% |

The before and after runs used the same machine and benchmark method but were not taken in one process. They show a clear reduction; the percentages are approximate. Rust still has higher fixed dispatch cost than GDScript for an empty callback.

A second probe brackets normal `_process` delivery with two timing nodes, across 120 frames in each of three samples. The release medians were 87 µs/frame for 100 Rust nodes and 1,056 µs/frame for 1,000 Rust nodes; the matching GDScript samples were 18 and 178 µs/frame. These are absolute headless timings after the optimization; there is no before measurement for this frame probe. Results include Godot's node dispatch and the two timing markers, and do not predict a specific game's frame rate.

## Callback fast path and selective scheduling (2026-10-25)

Callback names are now cached on each script instance, avoiding a Rust `String` conversion on the ordinary callback path. The language samples the Godot debugger state in its per-frame hook and on instance creation; callbacks read a shared atomic flag. A debugger attached during a frame may be recognized on the next frame. The benchmark starts Godot with `--debug` and verifies that a Rust callback sees one active debugger frame.

The bridge now advertises `_process` and `_physics_process` only when the Rust `Script` implementation defines them, including methods inherited from a Rust parent script. A ready-only script is not scheduled for empty per-frame callbacks. The Godot runtime probe checks both cases and confirms that source revisions still preserve exported state.

The final disposable-project run measured a release median of **0.565 µs/call** for an empty, explicitly implemented `_process` (three 50,000-call samples: 0.558, 0.565, and 0.576 µs). GDScript measured 0.094 µs/call in the same run. This is approximately 30% below the previous 0.807 µs Rust result and 67% below the original 1.702 µs result, comparing separate benchmark runs. The 0.5 µs target was not consistently reached.

For automatic `_process` delivery, the final release medians were 108 µs/frame with 100 Rust nodes and 1,033 µs/frame with 1,000 Rust nodes. These absolute results include Godot node scheduling and the timing markers. They do not measure the benefit from omitting callbacks on ready-only nodes; that behavior was checked functionally.

## Further callback work and the 0.5 µs target (2026-10-25)

The callback implementation now keeps source refresh, debugger frame creation, and custom method lookup outside the common lifecycle path. With profiler and debugger inactive, `_process` dispatch bypasses their guard construction entirely. Revision checks, Godot's reentrant owner guard, and the safe `godot-rust` script-instance wrapper remain in place.

The same disposable-project benchmark measured a release median of **0.562 µs/call** (samples 0.560, 0.562, 0.580 µs) and a GDScript median of 0.089 µs/call. The earlier 0.565 µs result and this result are too close to establish a reliable speedup. Under a busier desktop load, a paired measurement gave 0.672 µs for the outlined callback and 0.751 µs for the previous package, but the GDScript control also varied. The 0.5 µs target is therefore **not demonstrated** by these measurements. The runtime fixture still checks script revision/state restoration, selective callback scheduling, and an active debugger frame.

Thin LTO with one codegen unit, `-C target-cpu=native`, and the `godot-rust` release-safeguard disabling feature were tried in disposable packages. None improved the result reliably; the native-CPU run measured 0.693 µs/call while its GDScript control also slowed. The safeguard-disabling feature removes object validity and borrow checks, so it was not adopted. Reaching a reproducible 0.5 µs on this machine may require changes to the upstream `ScriptInstance`/GDExtension boundary or a different callback API; the present result should not be treated as a guaranteed per-call time on other hardware.

## ScriptInstance boundary and frame budgets (2026-10-25)

A second investigation used disposable copies of the release add-on and pinned Godot to one performance core (CPU 4) or one efficiency core (CPU 8) of the same i5-13420H. Each `Node.call("_process", 0.016)` result is the median of seven 100,000-call samples. The normal version was measured before and after two diagnostic ablations:

| Diagnostic version | Performance core | Efficiency core |
| --- | ---: | ---: |
| Normal, first run | 0.576 µs/call | 0.817 µs/call |
| Skip behavior dispatch after callback checks | 0.485 µs/call | 0.792 µs/call |
| Return immediately from `ScriptInstance::call` | 0.493 µs/call | 0.706 µs/call |
| Normal, repeated | 0.564 µs/call | 0.788 µs/call |

The immediate-return version still goes through `Node.call`, Godot's script dispatch, the GDExtension callback, and `godot-rust`'s script-instance wrapper. Inspection of `godot-rust` 0.5.5 found a mutable instance borrow, panic containment, argument handling, and a `Variant` return in that wrapper. The normal adapter also uses `SiMut::base_mut()` to preserve [reentrant Godot calls](https://godot-rust.github.io/docs/gdext/master/godot/obj/script/struct.SiMut.html#method.base_mut). The diagnostic versions deliberately skip script behavior and are **not** in the distributed add-on. Their timings are not exactly additive: they change compiler code generation, and even pinned runs varied. They indicate that a large part of an empty callback's cost remains before the script's Rust behavior runs. The immediate-return result on the efficiency core alone exceeds 0.5 µs.

One additional disposable test vendored `godot-core` 0.5.5 and removed one `StringName` clone in its `call_func`. Seven-sample medians on the performance core were 0.595 µs before, 0.544 µs with the change, and 0.594 µs after restoring the original crate. On the efficiency core they were 0.871, 0.898, and 0.831 µs. This is an upstream optimization candidate, but the mixed result does not justify shipping a maintained fork. The distributed package still uses the published `godot-rust` crate unchanged.

Normal automatic `_process` delivery, timed over 120 headless frames per sample, gave these ranges across the two normal runs:

| Empty Rust script nodes | Performance core | Efficiency core |
| --- | ---: | ---: |
| 100 | 0.120–0.128 ms/frame | 0.148–0.168 ms/frame |
| 1,000 | 1.061–1.255 ms/frame | 1.606–1.837 ms/frame |

For 1,000 empty callbacks, that is approximately **6–8%** of a 16.67 ms frame on the performance core and **10–11%** on the efficiency core. A 30 FPS frame has 33.33 ms, so those shares are roughly half as large. This includes Godot scheduling and measurement markers, excludes rendering and useful callback work, and measures a headless fixture on two core types of one laptop. It does not predict FPS on another device.

On the performance core, reducing the isolated call median from approximately 0.56 to 0.50 µs would save only about 0.06 ms for 1,000 calls, if that reduction carried through to automatic delivery. That is less than 0.4% of a 60 FPS frame budget. Larger FPS changes require measuring the complete CPU frame and GPU frame, especially once the callbacks perform real work.

The current `Scenes/main.tscn` instantiated to 16 nodes in a headless inventory probe, with **zero attached Rust scripts** and zero nodes with `_process` or `_physics_process` enabled. Thus the present main scene pays no Rust callback dispatch cost. Its rendered FPS on weaker hardware remains unmeasured. Godot recommends separating [frame, physics, and idle time in the profiler](https://docs.godotengine.org/en/stable/tutorials/scripting/debug/the_profiler.html) and checking GPU bottlenecks independently; Forward+ rendering, resolution, materials, and animation can dominate the full frame. To estimate a future scene on a target device, measure its actual non-script CPU and GPU frame times, then add the measured callback cost for the number of active script nodes. Treat any extrapolation from this laptop's efficiency core as a scenario, not a benchmark of that target device.

For a concrete **scenario**, if a future scene has 1,000 empty Rust callbacks on a CPU behaving like the measured efficiency core, about 1.6–1.8 ms of a 16.67 ms budget is used by their automatic delivery. If the rest of the CPU frame takes 15 ms on that same device, the CPU total is about 16.6–16.8 ms: close to 60 FPS before GPU time and frame caps. If the GPU needs 33 ms, rendering limits the rate to about 30 FPS regardless of this callback optimization. On a hypothetical CPU where callback delivery takes twice as long as the measured efficiency core, 1,000 callbacks would consume roughly 3.2–3.7 ms; the hypothetical factor is **not** a device benchmark. The current project selects Forward+, while Godot describes [Compatibility as its renderer for older or low-end hardware](https://docs.godotengine.org/en/stable/tutorials/rendering/renderers.html); renderer choice and actual graphics workload must be tested separately.

## Batched Rust callbacks (2026-10-25)

**Current implementation, measured 2026-10-30:** the scheduler now preserves user-controlled processing flags, recovers from callback panics, and refreshes script revisions in batched dispatch. It also leaves Godot's per-node `ScriptInstance` entry active as a no-op. On the same Linux x86_64 machine, an unpinned headless Godot 4.7.2 benchmark of a tiny Rust integer-increment callback produced these medians of three 120-frame samples:

| Active Rust script nodes | Per-node, debug | Batched, debug | Per-node, release | Batched, release |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 294 µs/frame | 361 µs/frame | 102 µs/frame | 110 µs/frame |
| 1,000 | 2,612 µs/frame | 3,351 µs/frame | 953 µs/frame | 1,231 µs/frame |

The batched path was slower in both profiles for this workload. The release 1,000-node batch samples varied from 1,079 to 2,097 µs/frame, so these numbers are directional, not a stable speed ratio. The benchmark also passed its physics, late-attachment, pause, node-removal, reentry, and debugger checks. Because this result does not establish a speed benefit, per-node dispatch is the default; `rust_scripting/batch_callbacks = true` remains an experimental opt-in. The raw debug and release results are in `godot-rust-scripting-distribution/diagnostics/2026-10-30-batch/` outside the game project. This does not measure real gameplay, rendering, or mixed-language ordering.

**Historical implementation:** the following measurements used an earlier scheduler that disabled each node's native processing flag. That behavior prevented `set_process(false)` from stopping a batched Rust behavior, so the table below does **not** measure the current implementation and must not be used to claim a current speedup.

The new game runtime registers attached Rust behaviors in a native `RustBatchRuntime`. One Godot `process` callback walks those Rust behaviors directly; a separate physics callback handles fixed ticks. The same Rust script was measured in both modes. Its `process` increments a per-instance Rust integer, and the probe verifies that the first and last script instances still received all expected calls. The fixture also checks `_physics_process`, late script attachment, node removal and reentry, pause modes, and a batch debugger frame under `--debug`. The project setting `rust_scripting/batch_callbacks` selects the mode before node creation.

| Active Rust script nodes | Per-node callbacks, release | Batched callbacks, release | Difference |
| ---: | ---: | ---: | ---: |
| 0 | 3 µs/frame | 12 µs/frame | +9 µs/frame |
| 100 | 157 µs/frame | 78 µs/frame | 79 µs/frame less |
| 1,000 | 1,639 µs/frame | 503 µs/frame | 1,136 µs/frame less |

Each entry is the median of three 120-frame headless samples on the same Linux x86_64 laptop described above, with the Godot processes pinned to performance CPU 2. At 1,000 scripts the measured difference is about 1.14 ms per frame, or 6.8% of a 16.67 ms frame budget. The manager's empty native method took 0.562 µs per GDScript-to-Rust **round trip** over 50,000 calls per sample. That method probe is a boundary measurement, not the duration of a full frame callback. Subtracting the 12 µs empty-batch baseline from the 1,000-node median gives about 0.49 µs per active script, including schedule checks and the Rust integer update; it is not a raw FFI call latency.

Debug builds showed larger times on the same pinned core: 100 nodes measured 736 µs/frame direct and 297 µs/frame batched, while 1,000 nodes measured 4,833 and 3,553 µs/frame respectively. Performance depends on build profile, script work, node API calls, CPU scheduling, and engine load. These headless numbers do not predict the rendered game's FPS.

The release measurement and individual samples are recorded in `godot-rust-scripting-distribution/batch-benchmark-pcore-2026-10-25.json` outside the project. Set `PLUGIN_ZIP` to the current `-install.zip` release outside your Godot project, then reproduce with:

```bash
PLUGIN_ZIP=/absolute/path/to/current-install.zip
taskset -c 2 python3 addons/rust_scripting/tools/benchmark_plugin.py \
  --zip "$PLUGIN_ZIP" \
  --godot /path/to/godot \
  --build-only --runtime --release-runtime --batch-only \
  --target-dir /path/to/reusable/cargo-target \
  --output /path/outside/project/batch-benchmark.json
```

## Reproduce the editor and original callback baseline

Generate the install ZIP first, then run the benchmark helper. Use a matching native debug library from a local first build:

```bash
PLUGIN_ZIP=/absolute/path/to/current-install.zip
python3 addons/rust_scripting/tools/benchmark_plugin.py \
  --zip "$PLUGIN_ZIP" \
  --godot /path/to/godot \
  --native-library addons/rust_scripting/rust/staged/debug/libgodot_rust_scripting.so \
  --counts 0,500 --build --output /tmp/rust-plugin-benchmark.json
```

Omit `--build` for editor-only measurements. `--build-only` skips Godot; `--target-dir /path/to/existing/target` measures a reused dependency cache. Without `--target-dir`, the helper creates and removes a clean temporary Cargo target. The fixture is disposable, but a reused target cache may receive benchmark build artifacts.

Add `--runtime --release-runtime` with `--build-only` and `--godot` to repeat the callback and automatic frame comparisons. A clean release build can take several minutes and use substantial memory; set `CARGO_BUILD_JOBS=1` when needed.

These measurements do not establish frame time in a visible editor, end-to-end rust-analyzer completion latency, useful Rust workload performance, or export performance. They are a baseline for the next changes in [optimization tasks](OPTIMIZATION.md).
