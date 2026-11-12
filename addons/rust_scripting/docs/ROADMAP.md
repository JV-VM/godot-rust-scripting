# Rust scripting status and roadmap

The [complete integration plan](NATIVE_INTEGRATION_PLAN.md) defines the proposed F00–F10 phases, task IDs, dependencies, acceptance gates and separate native-reload/Web research tracks. It describes future work; it does not extend the qualification of an existing archive.

This add-on is a release candidate with an explicit Linux qualification profile. Implemented code, a passing regression and production support are distinct claims. The source version remains a candidate until its complete evidence is reviewed and a release is promoted.

| Area | Current contract | Boundary |
| --- | --- | --- |
| Rust files | Marked `.rs` files attach to Node, RefCounted and Resource bases; unmarked files are editable Cargo code. | User domain libraries remain independent of Godot and are never registered as node scripts. |
| Editor | Templates, icons, syntax colors, asynchronous completion/signatures, diagnostics, navigation, Cargo/library tools and debugger snapshots. | Arbitrary native locals/evaluation and complete GDScript parity are not claimed. |
| Runtime | Per-node callbacks by default, typed properties/methods, object factories, signals and the documented native-class hooks. | This is an enumerated contract, not every virtual of every Godot class. Reentrant writes/events use the documented deferred policy. |
| Workers | Godot WorkerThreadPool with owned data, weak generation-bound delivery, cooperative cancellation and shutdown joins. | Rust closures cannot capture live `Gd` values or access the scene tree. Running work must cooperate with cancellation. |
| Native updates | Validated staging, rollback and closed-project upgrades preserve user data. A new process loads the new library. | Safe native hot replacement is not implemented; an editor restart/new game process is part of the supported workflow. |
| Batching | Opt-in scheduling, guarded behavior restoration and individual fallbacks. | Experimental; the empty-callback benchmark does not show a benefit, and mixed-language order is not equivalent. |
| Linux x86_64 / Godot 4.7.2 | Debug/release runtime, source installation, editor and exports have regression evidence; the new campaign has a fail-closed release gate. | A candidate is approved only by its own complete `qualification.json`, not an older candidate's passing CI run. |
| Other exports | Desktop/mobile mappings and build helpers exist. Android x86_64 emulator runtime has limited prior evidence. | Windows/macOS/Linux arm64 and mobile device coverage remain unqualified; Web is not configured. See [export evidence](EXPORTING.md). |

## F00–F02 implementation

The authoritative source and durable release baselines now live in the independent plug-in repository; see [source and release policy](SOURCE_AND_RELEASES.md). F01 supplies the [full contract inventory](SCRIPT_CONTRACT_MATRIX.md), with mandatory gaps retained. F02 adds [asynchronous editor actions and guarded edits](EDITOR_ACTIONS.md), qualified only by each candidate's own complete headless/X11 evidence. F03 adds typed declarations and native signal-handler generation; F04 adds signature-checked generic virtual dispatch and weak signal futures; F05 adds the persistence/Inspector/UID/source-handoff contracts. See [typed authoring](AUTHORING_API.md) and [persistence/loading](PERSISTENCE_AND_LOADING.md). Each candidate must pass the expanded gate.

## Implementation sequence

1. **Runtime stability campaigns:** repeat scene changes, queue-free during callbacks, reentrant writes, behavior revision invalidation, Resource release, pending-future cancellation, worker panic recovery and process shutdown. Run three independent processes per mode/profile, with 128 lifecycle iterations each.
2. **Editor at scale:** use 4,096 real Cargo modules, 64 samples for each script category, 512 superseding requests and three deliberate analyzer crashes. Verify incremental changes/add/remove/rename, actual CodeEdit updates, bounded requests and memory growth. Measure median/p95/p99; do not confuse client-call time with server analysis time.
3. **Linux release gate:** audit both source ZIPs, test three clean bootstraps per archive, upgrade a genuine prior artifact, inject failed/interrupted builds, preserve custom Cargo/user files and run the existing complete regressions. Require both a headless and a rendered virtual X11 editor. See [qualification policy and commands](LINUX_QUALIFICATION.md).

These blocks are automated. Their presence in the repository does not mark an unexecuted candidate as qualified. Evidence is bound to the source ZIP hash and exact Godot/Rust versions. Missing, failed, stale or insufficient evidence blocks promotion.

## After Linux qualification

- Extend native-class callback coverage using explicit class-by-class contracts and actual engine events.
- Validate Windows/macOS and additional architectures separately; declare only the combinations that passed.
- Expand per-class native event coverage beyond the tested families. Cyclic Resource persistence remains blocked by the paired native saver result; typed/nested containers, picking and rendered Inspector flows now have explicit source-bound probes.
- Improve the debugger beyond explicit snapshots only through a distinct native-debugging integration.
- Prototype native behavior-library swapping as a separate ABI/state-lifetime project; keep restart-based builds reliable meanwhile.
- Revisit batching only with representative workloads and observable scheduling equivalence. It remains optional regardless of the qualification campaign's lifecycle results.

The [reliability gates](RELIABILITY_PLAN.md), [Inspector/debugger contract](INSPECTOR_DEBUGGER.md), [worker and callback contract](SAFETY_WORKERS_CALLBACKS.md), and [performance record](PERFORMANCE.md) define the current guarantees and limits.

F06–F08: [iteração, Cargo, depuração nativa Linux/GDB e workloads](ITERATION_AND_DEBUGGING.md), com evidência vinculada ao pacote do candidato. Plataformas adicionais permanecem em F09.

F09–F10 candidate tooling: [platform campaigns, guarded export and fail-closed release acceptance](RELEASE_ACCEPTANCE.md). Stable promotion remains blocked while mandatory inventory gaps or independent acceptance are missing.
