# Asynchronous Rust editor actions

Both marked Godot adapters and unmarked Rust modules use the same editor tools. A module still needs to belong to a Cargo module tree; build adapters once to create their Cargo mirrors. No generated bridge should be edited manually.

## Use inside Godot

- Use the Rust dock **Tools** menu for Go to Definition, Documentation, References, Rename, Quick Fix and Format Rust. Godot's CodeEdit symbol navigation and hover also feed the asynchronous coordinator.
- Rename and supported quick fixes show a preview before applying. Changes stay in editable Script Editor buffers, including files opened by the operation. **Save All** writes them and initiates the normal build workflow.
- A multi-file edit has one grouped editor undo action. Ctrl+Z/Ctrl+Shift+Z in an unchanged participating Rust buffer undo/redo the group. Later manual edits retain their native undo behavior; the group refuses to overwrite diverged buffers.
- Moving the caret, editing the initiating buffer, switching scripts, deleting its file or starting another action invalidates the pending result. The dock reports pending, success or failure; retry after correcting the cause.
- Format Rust runs rustfmt on the unsaved buffer in a worker. It reads the nearest Cargo edition, including workspace inheritance, and uses 2024 for a standalone file. Child modules are not formatted. Install rustfmt in the toolchain running Godot. The Steam host-toolchain path is retained.

The pure-Rust turquoise R and Godot-adapter purple G icons use the editor's normal Script icon size in both FileSystem and Script Editor. Attaching an adapter preserves the node's native Scene tree icon. Create adapters through Attach Script; create a non-attachable module through FileSystem → Create → Pure Rust Module.

## Request lifecycle and bounds

`RustScriptLanguage.analyzer_request(kind, path, code, argument, buffers_json)` returns a positive process-unique ticket, or zero when it cannot enqueue. `code` includes the U+FFFF caret sentinel used by the language integration. `analyzer_poll(ticket)` returns JSON with pending/success/error/cancelled state; `analyzer_cancel(ticket)` invalidates delivery. `analyzer_open_buffers(buffers_json)` synchronizes unsaved documents. The coordinator supplies these inputs; external callers must use the same path/source contracts.

Analysis, source snapshots and RPC conversion run on the Rust worker. UI submission/polling never wait for rust-analyzer. Engine compatibility hooks for definition/hover/refactoring use cached results and return an empty result while pending; integrations requiring eventual delivery should use tickets. The old 650 ms synchronous helper exists only in legacy live regression tests, not in production UI requests.

The hub admits at most 16 actions, with a 60-second end-to-end deadline. ContentModified/server-cancelled and indexing-empty replies retry at bounded intervals within that deadline. Cancellation and disconnect are terminal; late replies cannot resurrect a ticket. Tickets remain unique across server restarts. Full open-buffer synchronization is coalesced to its newest snapshot, rather than indefinitely queueing full copies.

Refactor snapshots are bounded to 8,192 user Rust files / 32 MiB. Preview source text is capped at 2 MiB, converted results at 4 MiB, edits at 2,048, reference locations at 2,048 and quick fixes at 40. Input source/buffer payloads also have budgets. Exceeding a budget fails explicitly; it does not apply a partial refactor. Large projects can navigate/complete without invoking a whole-project refactor.

Restart detaches the old client without waiting in the UI; cancellation-aware initialization and background reaping retire it. At most eight unreaped clients are allowed. Extension shutdown joins workers before code unload. rustfmt has a 15-second child timeout; formatter shutdown can wait for that bounded operation. Indexing latency and teardown joins are separate from UI request-call latency.

## Edit integrity

The worker overlays original author sources onto generated Cargo mirrors before requests, including closed marked files. Results map back to authored paths. The UI verifies all expected source snapshots before applying any edit; a stale document, unsupported operation, unsafe target, invalid range or overlapping edit rejects the operation.

Only project-contained user `.rs` files are eligible. Generated add-on internals, traversal and symlink escapes are rejected. LSP document versions are checked where supplied. Previewed LSP file create/rename/delete operations and ordered text edits are supported for saved pure Rust modules. Attached/UID-bearing moves/removals require native Godot FileSystem dependency updates and are rejected by this path. Create destination folders first. Deleting an open tab is rejected; an open pure Rust tab follows a successful rename and undo.

Plain-text tabs are excluded before pairing native script editors with Script resources; a mismatch rejects the operation instead of associating another tab's text with a Rust path. The rendered/headless probes keep an alphabetically earlier text tab open throughout the action suite.

Ranges use LSP UTF-16 units and preserve non-BMP Unicode. Half-surrogate positions and invalid ranges fail. A closed CRLF file is checked against its raw snapshot before opening; Godot CodeEdit normalizes it to LF, so the newly opened buffer is compared using that documented normalization. Saving follows Godot's newline behavior. The required first-line `// godot-rust-script` marker is protected. Text-only refactors remain unsaved buffers. File operations display an explicit disk-writing preview, require Save All first, and publish through a recoverable transaction.

Grouped undo/redo validates every buffer and native history state. If history diverges, the operation refuses destructive restoration; it never reconstructs a user's edits by blindly rewriting saved files. Text-only edits remain unsaved until the user saves through Godot. File operations use a single native editor undo action plus disk snapshots; undo/redo refuses later external source changes. Journals under `.godot/rust_scripting/workspace-transactions` recover interrupted writes at plugin startup and before builds. A conflict preserves the journal and source and blocks automatic bootstrap; resolve the source conflict before retrying. History is capped at 64 transactions / 32 MiB; completed journals may be archived when undo history is no longer needed.

## Tested contract and remaining work

`tests/editor_actions_smoke.py` uses an unrelated fixture with a default Cargo feature, Linux cfg, a multi-member workspace and a second Cargo root. The real editor probe covers hover/Rustdoc, definition/references, native symbol lookup, a nonempty quick fix, cross-file rename preview/apply/undo/redo, actual keyboard undo shortcuts, unsaved/stale documents, CRLF/Unicode, semantic colors, both creation templates, both icon locations, native node icons and an existing reflected Rust signal handler. It suspends its own analyzer and verifies caret/source/deletion invalidation and nonblocking restart. The separate scale campaign tests server kills, recovery and 4,096 modules.

Headless and rendered isolated X11 are both mandatory in [Linux qualification](LINUX_QUALIFICATION.md). Reports include API-call p99, frame heartbeat p99, restart-call time and scenario flags; screenshots are retained. Budgets are regression guards for the pinned profile, not universal latency guarantees. Initial indexing is recorded separately by the scale campaign.

Automatic generation of typed Rust handlers from the Signals dock is covered separately by the persistence editor probe; this action suite verifies existing reflected handlers. The full coverage remains explicit in the [complete contract matrix](SCRIPT_CONTRACT_MATRIX.md). Native debugging, safe native hot replacement and other-platform qualification are also outside F02.
