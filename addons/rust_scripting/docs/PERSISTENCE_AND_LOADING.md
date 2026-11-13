# Persistence, identity and loading

The Linux qualification adds native round trips for `.tres`, `.res`, `.tscn`, `.scn`, PackedScene instantiation, shallow/deep Resource duplication and Node duplication. Typed arrays, nested dictionaries/arrays, nullable Resource fields and shared Resource references retain their values and types. `resource_local_to_scene` copies data between scene instances while preserving sharing within an instance; `_setup_local_to_scene` is delivered by the engine. These are source-bound tests, not a claim for every custom converter or export platform.

## Construction and restoration

`#[constructor] fn initialize(&mut self, ...)` accepts `()` or `Result<(), GString>`. The Script resource's `instantiate([arguments])` validates arguments and invokes it once. Ordinary native attachment, scene instantiation and duplication invoke a no-argument constructor with trailing defaults **before** restoring stored properties. A constructor with required arguments must use the explicit factory; it cannot be instantiated by native flows that supply none. This also applies to legacy trait implementations: initialization now runs on ordinary native attachment, rather than exclusively through the explicit factory.

Constructors initialize their own state/native properties. They must not free the owner, change its script, insert it into the scene tree or synchronously invoke its script methods during attachment. Use ready/deferred work for operations requiring an attached instance. Inspector revert defaults come from the declared field's Rust `Default`, not arbitrary constructor side effects. Native MethodInfo argument defaults remain blocked by the pinned ABI; Script dictionaries and checked dispatch publish/apply them safely.

## Inspector and tools

Typed exported fields retain the SDK's object and typed-container hints. Group/category entries remain separators and cannot shadow a real field of the same name. Use `#[crate::rust_script(fields, tool)]` for editor execution; omit `tool` for gameplay-only behavior.

Non-tool instances and placeholders keep a separate editor storage map. Reading/writing/saving these values does not execute user getters, setters, constructors, runtime callbacks or migration hooks. Metadata/default/conversion providers still run to describe and validate fields, so they must be pure. A custom dynamic schema must expose stable metadata/defaults without relying on a gameplay setter executing in the editor. Tool scripts keep their normal dynamic schema/notification behavior.

The editor campaign uses actual EditorProperty changes, native UndoRedo history, multi-object editing, nil revert metadata, native scene-tree warning buttons, scene saving/reloading and the native Signals connection dialog. The generated Rust handler is saved to author source, compiled and executed in a new process. A rendered X11 campaign is required; headless dummy rendering has no scene thumbnail and exercises PackedScene storage instead of the thumbnail save path. Arbitrary native locals/debugging are a separate phase.

## File identity and saves

Marked file-backed `.rs` resources have Godot `.rs.uid` sidecars. The saver writes complete UTF-8 source through a sibling temporary file, syncs and atomically replaces it; read-only files and symlink destinations are rejected. UID writes are atomic too. The source and sidecar are separate files, so a sidecar failure is reported after a successful source save; they are not a multi-file atomic transaction. Native UID registration and dependency updates belong to EditorFileSystem.

The native FileSystem rename flow moves the sidecar, updates cached Script paths and scene references, and preserves loaded behavior through cold path reconciliation. Compiled UID mappings resolve moved scripts after a new process when their UID was included in that build. Copied scripts must get distinct UIDs; a duplicate marked-script UID fails compilation before a library is staged. Commit `.uid` files with source. Moves performed outside the editor require an EditorFileSystem rescan to refresh its persistent UID cache before loading dependent scenes. Unmarked pure modules are Cargo files, without script UIDs or scene attachment semantics. Previewed LSP CreateFile/RenameFile/DeleteFile operations are supported for saved pure modules through recoverable transactions. Attached or UID-bearing moves/removals still require the native FileSystem flow; those LSP requests are rejected. See [editor actions](EDITOR_ACTIONS.md).

## Asynchronous source requests

Use the Rust language object's `request_source("res://adapter.rs")`, then poll `poll_source(ticket)` on the main thread. Responses contain `status` (`pending`, `ready`, `error`, `cancelled`); `ready` contains `script`, and errors contain `message`. `cancel_source(ticket)` cancels/discards the request. Obtain the language by searching `Engine.get_script_language(i)` for an object exposing `request_source`; `Script.get_language()` is not a public GDScript method.

I/O runs in Godot's WorkerThreadPool and returns owned UTF-8 text, not live engine objects. Each worker owns its local FileAccess, supporting disk and exported PCK reads. The main thread validates the snapshot and creates the source resource or reuses an existing cached Script's identity. A cached source differing from the disk snapshot returns an error requiring an explicit save/reload; the background request never overwrites unsaved/cached text or silently refreshes live behavior. Requests are bounded to 16 outstanding tickets and 4 MiB per file; old tickets are retired at capacity. Cancelled work is cooperative. Disk changes detected during reading or before materialization require a fresh request; this is not filesystem snapshot isolation against arbitrary concurrent writers.

Native editor preview workers may load a source-only RustScript resource. They never create user behavior, call its factories or instantiate owners. Source userdata uses the pinned bindings' synchronized access and a mutex for mutable path tracking; no unsafe `Send`/`Sync` is introduced. Attached instances and behavior remain main-thread-only. General native background creation of objects bearing Rust scripts, scene thread-group dispatch and arbitrary worker access to scene objects remain unsupported. Preload/materialize on main or use explicit source requests; do not wait on main while a loader worker waits for main.

Reading changed text does not replace compiled machine code. Build again and start a new game process/restart the editor to load native changes.

## Cyclic Resource graphs

Strong references can form cycles in memory. The application must break those links explicitly; the plug-in does not provide a cycle collector. The regression verifies that breaking both edges releases both Resources.

**Saving a cyclic Resource graph is blocked on Godot 4.7.2.** The paired negative probe reproduces a missing back-reference in both ordinary GDScript Resources and Rust Resources, in text and binary formats. The native saver may return OK while emitting a diagnostic and dropping the back-reference. Do not use that result as proof of a successful cyclic round trip. Serialize stable IDs/edges separately and reconstruct links, or wait for a qualified engine correction. This mandatory persistence gap prevents a claim of complete parity. Only that dedicated negative probe expects the exact native diagnostics; other editor/runtime probes reject all ERROR lines.

See [typed authoring](AUTHORING_API.md), [runtime safety](SAFETY_WORKERS_CALLBACKS.md), [contract inventory](SCRIPT_CONTRACT_MATRIX.md) and [Linux qualification](LINUX_QUALIFICATION.md).

## Built-in Rust source

Built-in adapters can be created with the Attach Script dialog's Built-in Script option. The build discovers marked source stored as `rust_source_code` in text `.tscn` / `.tres` files and generates compiled factories. Save the container before building. Generated mirrors are never edited. Native changes still require a new game process/editor restart.

The source persists through Godot's binary Resource formats and can resolve its compiled factory after relocation by an exact source match. A newly authored source existing **only** in `.scn` / `.res` is not discovered by the build. Keep the text source container as a compilation input. This remains a partial mandatory workflow, not complete embedded-source parity. Built-in author-source diagnostics, navigation and LSP mirrors are not yet equivalent to file-backed `.rs` editing.
