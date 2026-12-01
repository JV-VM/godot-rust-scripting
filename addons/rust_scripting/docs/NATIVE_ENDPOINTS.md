# Native endpoints — development contract

`0.1.12-dev.6` adds dedicated native physics/audio paths and synchronized parallel
callbacks. These are explicit author APIs. The generic `#[virtual_method]` Variant
path still rejects all 23 mandatory pointer signatures. An opaque integer never
becomes authority to read native memory. Source-bound evidence and remaining work
are recorded in [the active handoff](HANDOFF_1_3.md).

## Physics spaces

An attachable script uses `// godot-rust-base: RustPhysicsSpace2D` or
`RustPhysicsSpace3D` and returns its independent backend:

```rust
fn native_space_2d(&self) -> Option<Arc<dyn crate::native_spaces::Space2D>> {
    Some(self.backend.clone())
}
```

Implement all six `Space2D`/`Space3D` query methods. 3D also requires
`closest_point_to_object_volume`. Queries carry typed vectors/transforms, shape
RIDs, motion/margin/filter data and a callback-scoped, non-Send exclusion context.
Results are owned values. `intersect_point`, `intersect_shape` and `collide_shape`
receive capacity and return vectors; the bridge clips overproduction and writes
initialized native slots. Contact results are pairs of vectors. Motion fractions
must be finite, ordered and between zero and one; the bridge writes the engine's
`real_t` width, correcting the pinned SDK's erased `f64*` representation without
creating an `f64` reference. 3D motion may additionally return rest information.

A collider result is an optional `Gd<CollisionObject2D/3D>`, accepted only on main.
Release author endpoint state before the final collider validity check: a backend
can detach during the callback and its destructor can free a previously returned
collider. Results then become misses instead of publishing dangling pointers.
No other user callbacks run after pointer validation. Off-main native queries may
return RID/ID-only results; all engine API restrictions still apply there.

The main script and native object share a weakly tracked endpoint slot. Refresh
and detach clear/replace it without looking up an owner during destruction.
Native callbacks clone the endpoint under a short mutex and release the lock
before author code. Author destructors also run outside that lock. Revisions use
fresh endpoints; non-tool editor instances never install or execute providers.
Panics produce misses/zero counts; initialized fraction outputs remain safe.

The pinned binding serializes callbacks on a proxy. Same-proxy recursive entry
and arbitrary nested native exclusion queries are not qualified. Godot's native
query exclusions use thread-local state which nested queries can overwrite. This
API does not establish unrestricted reentrancy or implement the four remaining
PhysicsServer pointer callbacks.

## Audio

`native_audio::Playback` and `Effect` require `Send + Sync + 'static`. The
`playback`, `resampled_playback` and `effect` factories return native instances
without an attached Rust ScriptInstance. State contains no main-thread `Rc` or
owner handles. The native server can release that state on its audio thread.

Use runtime configuration resources to connect ordinary `AudioStreamPlayer` and
AudioServer buses:

```rust
let stream = crate::native_audio::stream_resource(
    || Arc::new(MyPlayback::default()),
    Some(24000.0), // None selects direct mixing
).unwrap();
let effect = crate::native_audio::effect_resource(
    || Arc::new(MyEffect::default()),
);
```

Factories create a fresh backend for every native instance; simultaneous players
do not implicitly share playback position. Author factories may deliberately
capture independently synchronized shared data. Rates must be finite and within
8000–384000 Hz. Native resampling initializes/reset its interpolation buffer by
calling `mix` before/at start; an inactive backend should produce zero frames.

`Input::read` copies one stereo frame with a checked index. `Output::push` writes
one frame and returns false at capacity. `written` is the native mixed-frame
count. The bridge initializes every unwritten frame to silence, also after a
panic; no borrowed input/output slices alias during in-place effect processing.
Contexts cannot outlive the callback or cross threads. No engine pointer enters
the author API. The bridge does not allocate per successfully mixed frame.
Author callbacks remain responsible for real-time costs and synchronization.

These Resources are runtime configuration, not serialized backends. Persist
ordinary author settings separately and reconstruct the native resource after
loading. The native test qualifies stereo Dummy-driver processing on the pinned
Linux engine, including actual worker callbacks and sample values. It does not
qualify every driver/speaker mode/platform. The factory's original main-thread
script can be released while native playback/effects continue.

## Parallel SceneTree callbacks

A Node script opts in through `RustObjectScript::parallel_callbacks`, returning
`Arc<dyn parallel::ParallelScript>`. Implement `process` and `physics_process`;
returning this endpoint enables both callbacks, without legacy callback stubs.
Ordinary methods, properties, lifecycle and script creation retain main-thread
behavior. On a sub-thread, notifications go to the endpoint's optional
`notification` method instead of touching the main behavior.

The endpoint receives `&self` and `&parallel::Context`. Use atomics/synchronization
for its independent Rust state. `Context::post_meta` and `post_call` accept owned
scalar values only, never `Gd` or Variant. Commands run on main at a SceneTree
frame boundary, after checking the exact owner/instance/generation stamp and
`queue_free`. Calls discard return values. Busy owners retry in per-owner FIFO
order, and the total queue including in-flight reservations is bounded to 1024.
Names/argument/string sizes are checked; false means cancellation, shutdown,
invalid input or full queue, so authors must handle backpressure.

Revision, detach, panic and shutdown cancel old contexts; stale queued work cannot
mutate a replacement owner. The runtime disconnects its frame listeners on exit.
Parallel endpoints use individual native callbacks even when experimental batch
processing is enabled. Separate engine thread groups can overlap; the main
behavior never becomes Send through this API. Background behavior materialization,
unrestricted synchronous reentrancy and general batch equivalence remain open.

## Explicit cyclic Resource graphs

`ResourceSaver.save(resource, "res://state.rustgraph")` and
`ResourceLoader.load(...)` select a registered native saver/loader. The explicit
format allocates every Resource/container before linking edges, preserving mixed
Rust/GDScript root back-references, shared Resource/container identity and typed
arrays/dictionaries. Scripts must have saved external paths. Plain/scripted
`Resource` nodes are graph-owned; Scripts and other native Resource subclasses
are external saved-path leaves. The root must have native class `Resource`.

The object-free Variant document has a 64 MiB file bound, 4096 nodes and 100000
edges. Validation checks shapes, references, types, duplicate stored names and
reachability before materialization. Runtime Callables/signals/RIDs, live
non-Resource objects, unsaved native subclasses and mutable container dictionary
keys are rejected. Script code is trusted project code and runs on main when
materializing. Loading graphs on a native background loader is refused.

Failed linking detaches only graph-owned scripts and clears owned containers;
it does not mutate cached external Resources. Writes use a same-directory,
exclusive temporary file and atomic rename, preserving an existing file on
pre-publication failure. Read-only files and file symlinks are refused. Explicitly
break reference cycles when releasing a graph; saving does not add cycle GC.

The loader reports external scripts/resources and its vendor helper as export
dependencies. It implements declared dependency rewriting. The graph header stores its UID in the same atomic write as the payload. Files
from dev.6 can still load and acquire a UID when saved into a project. The
runtime probe resolves the UID after editor import and executes a selected-graph
export. The native FileSystem probe renames the graph and a declared script dependency,
then duplicates the graph with a new UID and checks the copy in a fresh runtime.
The editor probe explicitly clears cycles before exit. Scene-local duplication
and Inspector undo still need independent coverage.
Native `.tres`/`.res` cycle semantics are unchanged. This is a partial workflow
implementation and does not close the entire cyclic persistence contract.


## Movie Maker recording

Set `rust_scripting/movie_writer/script` in `project.godot` to the path of a
compiled marked Rust adapter. Implement `RustObjectScript::movie_writer` to return
an extension and an owned `native_movie::Writer`. Start a fresh game process
with `--write-movie` and a path with that extension. The factory runs before
the engine selects its writer.

The backend receives the rendered `Image` and a borrowed interleaved stereo
PCM block at 48 kHz. Each callback exposes the initialized prefix of
`2 * floor(48000 / fps)` signed samples. Return `Error::OK` to continue. Failure
or panic stops delivery to the author callback. Normal engine shutdown calls
`end` so the backend can finish its output.
