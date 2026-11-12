# Language integration stages

This work progresses toward a complete Godot scripting contract. It does not claim complete GDScript parity or that every P0–P5 gate is closed.

1. **Runtime callbacks:** implemented tree entry/exit, input/unhandled/key/GUI dispatch, Object notifications and reversed notification ordering. Existing ready/frame callbacks and inert editor behavior remain. Real input dispatch, tree reentry and notification delivery are tested; GUI dispatch has a direct-call test, not full UI interaction coverage.
2. **Reflection/Inspector:** implemented PropertyInfo overrides, usage-aware storage, method return types/default arguments, signal argument types, constants and RPC metadata. Defaults work through resource metadata and dispatch; native instance default metadata is withheld due to the Godot 4.7 MethodInfo ABI crash described in LANGUAGE_EDITOR_SUPPORT.md. The explicit `instantiate(arguments)` factory and `invoke_static(method, arguments)` API are implemented in 0.1.7-rc.1. Automatic named-class static syntax, embedded scripts remain open. Dynamic Inspector updates and native revert are implemented in rc.4; see [the tested contracts](INSPECTOR_DEBUGGER.md).
3. **Async:** implemented AsyncScope using the upstream main-thread executor. Tests cover timer completion, dropping a behavior before its future runs, and a future freeing its own owner. Cancellation prevents later polls; it cannot interrupt a currently running poll. Pending-future engine shutdown is also tested. Test additional signal-disappearance, explicit cancellation, repeated scene transitions and worker-pool shutdown cases before claiming production readiness.
4. **Debugger/editor:** fixed hidden self captures introduced by checkpoints inside closures/async blocks; extended synchronous callback checkpoints. Automatic arbitrary-local inspection and native Rust expression evaluation need a separate debugger integration; they are not implemented by this stage.
5. **Safety:** the contract fixture, batch semantics and installation regressions exercise specific paths. Ownership/reentrancy fuzzing, interruption/activation-failure injection and transactional upgrade coverage remain open P1 work.
6. **Distribution:** package these source changes as a candidate outside the game project. Linux validation is separate from Windows/macOS/iOS and ARM64 device evidence. Earlier platform results do not establish that every new contract passed on every platform.

Run `tests/contracts_smoke.py` with `GODOT_BIN` and optionally `CARGO_TARGET_DIR`. Set `GODOT_EXPORT_RELEASE_TEMPLATE` to the matching Linux x86_64 release template to validate the same fixture in a standalone exported runtime. The probe uses explicit failure checks, which remain active in release.

## Portable candidate 0.1.7-rc.1

This candidate implements parameterized creation and explicit static dispatch, bounded reentrant event delivery, corrected RefCounted destruction, and separate-process RPC regressions. See [portable contracts](PORTABLE_PLUGIN.md) for the public API and exact semantics. Automatic named static syntax, arbitrary native debugging, full reentrancy and cross-platform production qualification are still open. The source-only package is installed and built in an unrelated project, including a path with spaces.

## Runtime safety / WorkerThreadPool / class callbacks — 0.1.7-rc.3

The next implemented block is described in [runtime safety contracts](SAFETY_WORKERS_CALLBACKS.md), with separate lifetime, worker and class callback probes in an independent project. Strict main-thread script instances bridge to owned-data parallel jobs. Existing native-restart, experimental batching and platform qualification boundaries remain.

## Inspector/debugger continuation — 0.1.7-rc.4

The user-requested phases 4→5 extend Inspector/serialization first, then debugger context and stepping. [INSPECTOR_DEBUGGER.md](INSPECTOR_DEBUGGER.md) defines the implemented APIs, independent editor/runtime fixtures and explicit remaining boundaries. These phases are distinct from the older numbered stage summary above.
