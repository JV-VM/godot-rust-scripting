# Cancellable file transactions

Development version 0.1.12-dev.4 separates preparation from publication. Text-only refactors remain unsaved buffer edits; this document concerns the explicit disk-writing create/rename/delete preview. It does not enable native hot replacement.

## Editor workflow

1. Save All, create destination directories, then request a supported Rename/Quick Fix in the Rust dock and review its file-operation preview.
2. Apply. The dock reports **Preparing Rust file operation**. Ordinary editor frames continue while an owned worker prepares the transaction. Use **Tools → Cancel File Operation** to stop it. Starting another file operation while one is active is refused.
3. The main thread rechecks buffers and autoload settings, then invokes a short, locked commit. If anything relevant changed, the operation is rejected; request a new analysis. No undo action is created for a cancelled/rejected preparation.
4. Successful publication synchronizes source tabs, cached Script source/path, UIDs and affected autoload values. Native editor undo/redo restores the transaction only while participating sources, UIDs, dependent files, buffers and owned settings still match.

The official Godot 4.7.2 profile supports the previous saved pure-module workflow. Moving/deleting adapters or UID-bearing sources requires the optional [contracts-v2 editor](CUSTOM_ENGINE_PROFILE.md); the plugin never emulates that engine capability on the official profile. Do not edit generated bridge files. Cargo dependencies and module declarations are not implicitly rewritten; ordinary LSP text edits can accompany a file operation.

## Supported native-profile operations

- Chained renames collapse to the original source and final destination. A temporary path can exchange two existing sources without losing resource/UID identities. Existing unrelated destinations cannot be overwritten.
- Closed sources can be deleted with their UID sidecars when no retained resource references or attached Rust instances use them. Open tabs and live instances must be closed/detached first. Autoload configuration entries can be moved or removed transactionally, but removal does not detach live instances or silently destroy nodes.
- `project.godot` changes are restricted to the declared autoload values; other bytes remain unchanged. Matching in-memory Project Settings are updated after publication. This is not a generic arbitrary-settings editor.
- Native dependents: `.tscn`/`.tres` format 3 and `.scn`/`.res` format 6, including compression. An isolated editor updates metadata without loading authored objects, user extensions, autoloads or import plugins. The same staging editor uses the vendor codec for `.rustgraph` dependencies and preserves their embedded UID and graph identities. There is no load/resave conversion fallback.
- Additional lexical adapters: literal GDScript `extends`, `preload`, `load`, `load_threaded_request`, `exists` and `get_dependencies` references; Rust `// godot-rust-extends:` directives; shader `#include` literals. Ordinary labels/comments stay unchanged. Relative references are resolved against their containing file. UID references retain identity. The worker scans text itself because Godot's dependency catalog does not enumerate every GDScript reference.

Dynamic/generated paths, arbitrary custom loaders and an arbitrary future script grammar are not promised. A detected unsupported dependent format/syntax is refused before publication. Shader scanning/rewrite is unit-tested; the native editor campaign specifically exercises GDScript dependencies. The general resource-operation contract remains **partial**; these bounded workflows do not imply parity with every FileSystem operation.

## Ownership, commit and recovery

`rust_workspace_job.gd` passes only command strings to its Thread. Editor Nodes, resources and buffer changes stay on the main thread. `rust/workspace_async.py` prepares a sealed, request-bound ticket under `.godot/rust_scripting/workspace-prepared/`; it never publishes authored files during preparation. The brief initial recovery lock is released before native staging, so a long preparation does not hold the build lock.

Before publication the helper validates the ticket's request hash/editor identity, catalog membership and file stat snapshots, original bytes, UIDs and dependency hashes. Project Settings on disk and the editor's autoload/buffer snapshots are rechecked too. A new reference, changed buffer, external UID/source edit, expired preparation or lock contention fails closed. Preparation checks file hashes before staging; commit uses stat/catalog guards plus exact snapshots for files it writes. It does not defend against a malicious external writer deliberately preserving inode, size, mtime and bytes during a race.

The locked publication contains no Cargo build or staging editor. Each file replacement is atomic, but a multi-file transaction is not one filesystem-atomic syscall. A journal records rollback state before writes. A write failure restores the previous snapshots. If rollback meets unrelated edits or also fails, retain the journal and files; normal build/plugin startup blocks rather than overwriting that work. Resolve the reported conflict and retry recovery. Do not delete pending journals to bypass a conflict.

Cancellation and owner-process death stop the worker's owned staging/codec process group. Linux process birth stamps avoid PID reuse; shutdown waits for that worker to retire. Windows has a separate process-time/taskkill path; this increment does not claim new Windows/macOS qualification. Disabling the plugin during preparation cancels the operation. A crash before commit leaves authored files untouched; expired/dead-owner preparations are discarded on startup/build. A crash during publication is recovered by the existing transaction journal. Completed journals do not block later ordinary folder moves. Older builders see a compatibility marker and refuse interrupted native transactions during a downgrade.

Limits: 120-second total controlled preparation deadline; 45-second staging editor and 30-second codec subprocess deadlines; 300-second ticket expiry; 16 prepared tickets; 8 MiB total native snapshots, 256 dependents and 8192 catalog entries. Reference files above 4 MiB are refused. Editor metadata collection yields every four entries; it still performs bounded native metadata reads on the main thread. Initial preparation of very large catalogs needs its own scale/latency qualification. Completed history is capped at 64 transactions / 32 MiB; archive completed history only after its editor undo history is no longer needed.

The commit is intentionally a synchronous main-thread publication after revalidation. It has no universal latency guarantee: Python startup, catalog checks and filesystem sync depend on the machine. Reports record worker preparation and commit microseconds separately; they are editor-operation times, not runtime callback costs. No counters or polling were added to hot runtime callbacks.

## Reproduce the tests

Run outside any game project. Use the exact modified editor and build record from the v2 builder:

```sh
python3 -m unittest discover -s addons/rust_scripting/tests -p 'test_*.py'
GODOT_BIN=/external/v2/editors/EDITOR_SHA/godot \
python3 addons/rust_scripting/tests/workspace_operations_smoke.py \
  --engine-record /external/v2/build-record.json --output /external/new-operations-run
GODOT_BIN=/external/v2/editors/EDITOR_SHA/godot \
python3 addons/rust_scripting/tests/workspace_async_smoke.py \
  --engine-record /external/v2/build-record.json --output /external/new-async-run
```

The operations probe covers chained moves, safe deletion/refusals, live/disk autoloads, GDScript/cache/buffer updates, permutations, UID cache rescans and byte-exact undo/redo. The async probe holds a real staged result using instrumentation added **only to its disposable fixture**, then tests cancellation, buffer/source/catalog/settings/UID conflicts and shutdown. It hashes that instrumentation separately. Unit regressions inject every publication write failure, persistent rollback failure, abrupt child-process exits without finally blocks, restart recovery, owner death, ticket tampering, lock contention and process-group cancellation including a TERM-resistant descendant.

Repeat `native_resource_edits_smoke.py` to verify native binary/compressed dependencies and live behavior preservation followed by a fresh build/process. Source-bound evidence must identify the immutable plugin commit, source ZIP, engine patch and executable. These focused tests do not replace complete Linux qualification, export/mobile regression or independent release acceptance. Existing release artifacts and platform proofs remain immutable.
