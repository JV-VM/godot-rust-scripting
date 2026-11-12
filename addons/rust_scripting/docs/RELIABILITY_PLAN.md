# Reliability and performance gates (P0–P5)

Implemented features and production evidence are distinct. The [Linux qualification policy](LINUX_QUALIFICATION.md) automates the declared Linux profile, while the gates below retain boundaries beyond that profile. A pass is bound to the exact source archive and toolchain.

## P0 — Predictable installation and startup (critical)

Three source-only bootstraps from each ZIP, the reviewed dependency lock, explicit first-load restart behavior, concurrent helper serialization, interrupted compilation and recovery are part of the Linux gate. Both the old and new binaries must remain usable through the appropriate failure paths. The documentation barrier contains the reproduced Godot 4.7.2 first-scan issue; see [installation safety](INSTALLATION_SAFETY.md). This does not claim an upstream engine fix for every build/version.

## P1 — Execution safety and integrity (high)

The runtime campaign checks queue-free, scene replacement, script revision invalidation, reentrancy, Resource release, pending futures, weak worker delivery and shutdown. A genuine older package is upgraded with custom Cargo/user files intact. Failed/aborted builds preserve the last functional library. Directly freeing/replacing an owner during an active mutable Rust callback remains outside the contract; use queue_free/deferred operations. Worker closures use owned data and cooperative cancellation, not scene-tree objects. See [ownership and worker rules](SAFETY_WORKERS_CALLBACKS.md).

## P2 — Runtime determinism (high)

Individual Godot callbacks are the supported default. The repeated lifecycle campaign also runs in batch mode, but does not prove mixed-language ordering or every priority/thread-group permutation. Batching remains opt-in and experimental. The existing semantic regression covers processing toggles, panic restoration and revision refresh. Do not enable batching by default without representative performance and broader ordering evidence.

## P3 — Editor and compilation performance (medium-high)

The scale campaign records scan/call/diagnostic/completion median, p95 and p99, incremental file detection, coalescing, pending-request and cache bounds, analyzer RSS growth and recovery from process death. Both headless and rendered X11 CodeEdit paths must pass. The gate separates warm response latency from initial indexing; it does not promise a frame rate or qualify every workspace size. See [performance evidence](PERFORMANCE.md).

## P4 — Runtime performance (medium)

Integration stability does not imply every Rust workload is faster than GDScript. Representative AI, calculations, worker workloads and node API costs still need separate benchmarks on multiple CPUs, including mean/median/p95/p99 frame time. Empty-callback batching did not show a benefit. Keep calculation, dispatch and engine API costs separate and optimize measured bottlenecks.

## P5 — Validation and distribution

The Linux gate audits source ZIP contents, documentation links, local Cargo paths and provenance; repeats both installation paths; verifies a previous-version upgrade and exported execution; and runs the existing contract suite in hosted CI. See [qualification commands and limits](LINUX_QUALIFICATION.md). Each new release needs its own evidence; an older green run is insufficient. Windows, macOS, Linux arm64 and mobile device validation remain separate release gates. Web is not configured.
