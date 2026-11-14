# Runtime safety, Godot workers and class callbacks

The 0.1.7-rc.3 candidate extends the existing Godot 4.7.2 scripting contract. These APIs use Godot's own object lifetime, scene callbacks, physics state and WorkerThreadPool. They do not require the originating game's code. New runtime evidence is Linux x86_64, debug and standalone release.

## Reentrant properties and lifecycle

A callback owns `&mut self`; synchronous signals can call back into the attached script before it returns. Method/property metadata now remains available during this lease. A typed property write during reentrancy is queued in the existing bounded event queue and applied after the outer callback. Incompatible Variant types are rejected before queuing; custom setter rejection/panic is diagnosed at delivery. Overflow rejects the operation. Events and writes retain FIFO delivery order within the 128-event queue/drain limit.

Property reads can opt into a **pre-callback snapshot**:

```rust
impl RustObjectScript for Script {
    fn reentrant_property_snapshot(&self) -> bool { true }
    // Other callbacks and exported fields...
}
```

The snapshot is captured when a behavior is leased, before callback mutation. Example: value7 at entry, Rust changes it to9 and emits a synchronous signal, the receiver reads7 and queues a write23, Rust then sets11; delivery after return leaves23. This preserves one mutable Rust owner rather than pretending to provide synchronous GDScript mutation semantics. Snapshots are opt-in because copying every exported Variant on every callback has a cost. Ordinary scripts retain the branch-only path without property snapshots.

Without opt-in, reentrant reads of Rust properties fail with an explicit diagnostic. Native Object properties continue to fall through normally. Reentrant serialization is meaningful only with snapshots and observes that pre-callback state; otherwise defer saving until after the callback. Unknown native methods/properties are not consumed by Rust. Metadata declarations remain stable within one compiled revision; comprehensive dynamic Inspector refresh remains separate work.

Setter/callback panic handling restores the extracted behavior, discards pending events where applicable and reports the failure. It does **not** roll back Rust field mutations or engine side effects performed before a panic. `panic=abort` cannot support this contract and is rejected at compile time; use Cargo's default `panic=unwind` strategy.

Use `queue_free` or deferred script replacement for the active owner. Direct `free` or immediate script replacement during its own active callback remains outside the supported engine/binding lifetime contract. Direct destruction from a worker or concurrent access to an attached Rust behavior is not supported. Legacy ScriptInstance behavior/callbacks/properties require main; legacy scene sub-thread dispatch is rejected and can resume after switching back. In dev.6, the explicit synchronized `parallel::ParallelScript` endpoint supports process/physics in real thread groups with value-only main handoff. It does not move the main behavior; see [the endpoint contract](NATIVE_ENDPOINTS.md). Creating Rust script instances during background Resource loading is likewise rejected: load/instantiate these script-bearing objects on the main thread. Owned pure Rust computations are the parallel path.

## WorkerThreadPool API

### Batch mutation regression in 0.1.12-dev.5

Batch dispatch temporarily owns the active schedule. A callback may cause another
participant to run `_ready` again through `request_ready` and reparenting. Registrations
made during that interval replace the existing entry for the same owner ID when the
schedule is returned; they are not appended as duplicate participants. A replacement
script registration likewise supersedes the old entry. New entries run on a later
manager tick, and the dirty schedule is rebuilt before using its order again.

The `tree_changed` listener marks the separate schedule without borrowing the running
manager. It is disconnected when the manager exits. `refresh_schedule` also avoids
borrowing the manager, allowing calls from a synchronous participant signal. Manager
exit restores ordinary per-node delivery; recreating it installs one new listener.
`tests/batch_mutation_smoke.py` exercises these paths in real engine processes,
including disable/detach after re-registration. This bounded mutation fix does not
establish equivalence with mixed-language ordering, thread groups or arbitrary
synchronous reentrant behavior calls.

`tests/core_contract_smoke.py` copies the exact checksummed SDK crate into its external
fixture and adds entry logging only to foreign ABI callbacks. Original and patched
hashes/diff, logs, semantic checks and positive observations are retained. No trace
counters or patched bindings ship with the plugin. `tests/native_buffer_guard_smoke.py`
confirms the 23 mandatory signature refusals and actual opaque integer marshalling
from native ray queries; it deliberately emits no buffer contract approvals.

Godot's [WorkerThreadPool](https://docs.godotengine.org/en/stable/classes/class_workerthreadpool.html) owns task scheduling. The bridge joins completed jobs through its main-thread reaper and waits for outstanding callbacks before extension shutdown.

| API | Contract |
| --- | --- |
| `tasks::spawn(|| data)` | Finite owned Rust computation, producing PoolTask. |
| `tasks::spawn_cancellable(\|token\| data)` | Running work checks CancellationToken.is_cancelled(). |
| `PoolTask::cancel()` | Nonblocking request; try_take returns Cancelled once. |
| `PoolTask::try_take()` | Main thread only; pending, one result/error, then AlreadyTaken. |
| `tasks::parallel_map(items, workers, map)` | Bounded chunks, preserving input order; failure cancels siblings and becomes terminal. |
| `ParallelMap::cancel()` | Nonblocking cancellation with a terminal Cancelled result. |
| `tasks::spawn_for(owner, \|token\| data)` | OwnerTask bound to one attached Rust behavior generation. |
| `OwnerTask::try_take()` | Main-thread delivery of `(Gd<Object>, data)` only while the original owner/generation remains valid. |
| `tasks::pending_count()` | Main-thread diagnostic count of jobs not yet joined. |

Dropping a handle now cancels without waiting on the main thread. Running non-cooperative work can continue; its result is discarded. This allows scene/node destruction without waiting for a computation that might be waiting for a later application step. Cooperative loops should check the token, and all jobs must remain finite. Shutdown still joins native worker callbacks: unbounded/non-cooperative work can block shutdown because native code cannot be safely force-killed/unloaded.

`spawn_for` captures a weak owner token, not a strong Gd in the worker. Destruction, script detach, or accepted behavior replacement cancels its work. A queued-for-deletion owner is not a valid new target. OwnerTask rechecks validity before delivery and returns OwnerGone if the object or generation changed. Plain removal/reentry in the tree does not by itself invalidate a live script; cancel explicitly on exit_tree if that is the desired behavior.

```rust
use crate::tasks::{self, OwnerTask, TaskError};
// Field: pending: Option<OwnerTask<Vec<u64>>>
// In a main-thread callback:
self.pending = Some(tasks::spawn_for(owner, |cancel| {
    let mut values = Vec::new();
    for n in 0_u64..100_000 {
        if cancel.is_cancelled() { break; }
        values.push(n * n);
    }
    values
})?);
// In process, handle pending.try_take(): apply only after receiving Some((owner, data)).
```

The snippet assumes a surrounding Result-returning helper for `?`; normal trait callbacks should match the returned Result. Worker closures/results require Send + 'static. Do not capture scene-tree objects, script references, or engine references hidden in Variants/wrappers. Rust rejects a direct Gd capture; Send is not a license to call arbitrary engine APIs. PoolTask spawning/polling from a worker returns WrongThread. Apply results promptly on the main thread and revalidate if retaining an owner across later frames/awaits.

## Native-class callbacks

Use the matching base in the script header. Implementations receive the existing `&mut Gd<Object>` owner plus the typed arguments below. Wrong base classes make the script non-instantiable; wrong argument types/arity are rejected. Native virtual names are reserved when their typed hook is implemented, avoiding duplicate reflection entries.

| Required native base | Rust hook | Godot virtual | Arguments/result after owner |
| --- | --- | --- | --- |
| CanvasItem | `draw` | `_draw` | none / () |
| Control | `get_minimum_size` | `_get_minimum_size` | none / Vector2 |
| Control | `has_point` | `_has_point` | Vector2 / bool |
| RigidBody2D | `integrate_forces_2d` | `_integrate_forces` | &mut Gd<PhysicsDirectBodyState2D> / () |
| RigidBody3D | `integrate_forces_3d` | `_integrate_forces` | &mut Gd<PhysicsDirectBodyState3D> / () |
| Node | `get_configuration_warnings` | `_get_configuration_warnings` | none / PackedStringArray |
| Resource | `setup_local_to_scene` | `_setup_local_to_scene` | none / () |
| CollisionObject2D | `input_event_2d` | `_input_event` | Gd<Viewport>, Gd<InputEvent>, i32 / () |
| CollisionObject3D | `input_event_3d` | `_input_event` | Gd<Camera3D>, Gd<InputEvent>, Vector3 position, Vector3 normal, i32 / () |

Physics state references belong to that callback's engine context. Never retain them or move them into jobs/futures. Draw commands belong to the draw window, as explained by [CanvasItem](https://docs.godotengine.org/en/stable/classes/class_canvasitem.html); rigid-body state updates belong in [integrate_forces](https://docs.godotengine.org/en/stable/classes/class_rigidbody3d.html#class-rigidbody3d-private-method-integrate-forces). Reentrant class-specific callbacks are rejected rather than queued because their context or return value cannot be deferred. Normal lifecycle/property queues still drain after the callback.

In script composition, void hooks run ancestor-to-descendant; returned queries use the most-derived layer actually declaring that hook. Non-tool editor instances/placeholders remain inert. Editor configuration-warning behavior requires an explicit tool script.

## Debugger semantics

Automatic debug checkpoints now record source lines without borrowing self. This preserves valid field borrows, matches/loops, closures and async code. Callback-entry snapshots remain available in ordinary debug frames; use an explicit `rust_breakpoint!(self)`/checkpoint_state at a borrow-safe location for refreshed members/locals. Automatic checkpoints do nothing on workers and do not turn pure helper calculations into scene-tree/debugger access. Arbitrary native local evaluation is still not implemented.

## Verification

```sh
GODOT_BIN=/path/to/godot \
CARGO_TARGET_DIR=/external/cache \
GODOT_EXPORT_RELEASE_TEMPLATE=/path/to/linux_release.x86_64 \
RUST_RUNTIME_CONTRACT_DIR=/new/external/evidence \
python3 addons/rust_scripting/tests/runtime_contract_smoke.py
```

The test installs a source-only package in an unrelated project. Both debug and standalone release exercise synchronous signal snapshots/deferred writes, metadata visibility, setter panic recovery, task/map completion/cancellation/panics, wrong-thread API rejection, nonblocking node deletion, successful result application to live Node/Resource owners without retaining them, owner deletion/detach/revision/scene changes, Resource destruction, and cancellation/join before process exit. Compile-failure probes check direct Gd capture and panic=abort without replacing the last native library.

Native event evidence covers CanvasItem redraw, Control minimum-size calculation, real 2D/3D physics stepping/state updates, Resource.setup_local_to_scene and an inherited query. has_point, picking and configuration-warning payloads have typed direct-invocation tests; full GUI hit testing, 2D/3D event picking and editor warning visuals remain unqualified. This is a concrete callback set, not every virtual method of every Godot class. Other platforms, all physics/threading configurations and complete P0/P1/P2 qualification still need separate evidence.
