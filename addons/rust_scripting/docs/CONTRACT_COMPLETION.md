# Contract completion — 0.1.12 development

These changes extend the reusable plugin. They are not a stable release or a declaration of complete GDScript parity. The published 0.1.11-rc.2 artifacts remain immutable. New source needs its own qualification on every advertised target.

## Implemented workflows

| Area | New behavior | Current boundary |
| --- | --- | --- |
| Language services | Main-thread engine/named globals, lifecycle, worker thread context, bounded debugger globals, helper/macro catalogs | Engine delivery and binding calls are reported separately; arbitrary native-call interception is not implemented |
| Built-in scripts | Marked source stored/discovered in text and binary `.tscn`/`.tres`/`.scn`/`.res`; fresh binary-only build; original-source LSP/editor refactors | Pinned binary formats 3–6, 64 MiB container / 2 MiB author-source bounds; new native code still requires a new process |
| LSP file operations | Ordered create/rename/delete plus text edits for saved pure modules; disk snapshots, journals, conflict guards, native undo/redo | Official profile keeps native FileSystem guards; optional v2 adds bounded adapter/UID moves, closed-file deletion, autoloads and reference adapters with async staging; general workflow remains partial |
| Export dialog | `Rust (transactional)` platform in Project → Export; delegates a native preset and publishes a guarded ZIP | Ordinary unwrapped presets retain the stock hook limitation; PCK-only and Run/deploy flags are unsupported |
| Proofs | Source/archive/profile-bound raw reports and individually hashed contract proofs | A passing group campaign does not automatically validate all its contracts; partial implementations remain partial |
| Android preparation | Both signed ARM64 APKs can be prepared without ADB | Physical callbacks/resources/workers/pause-resume must still pass on a connected device |

See [editor actions](EDITOR_ACTIONS.md), [persistence](PERSISTENCE_AND_LOADING.md), [language support](LANGUAGE_EDITOR_SUPPORT.md) and [export](EXPORTING.md) for the public workflows. Save author source before building; never edit generated bridge files. Native updates need a new game process or editor restart.

The debugger now resolves the exact native `ScriptInstance` pointer returned by the SDK factory. Frames carry an owned object/instance/revision stamp rather than a pointer, `Gd` or strong state reference. The main-thread weak registry rejects invalid stack levels, detached/replaced/refreshed behaviors and freed/queued owners; retained panic frames expose no instance. The real TCP debugger test requests stack variables and checks the engine-provided `self` field. See [Inspector/debugger](INSPECTOR_DEBUGGER.md).

Built-in author text is indexed under `.godot/rust_scripting/embedded_sources.json`; never edit this generated index or the Cargo mirrors. Binary discovery parses storage tables without loading scene objects or running project scripts. Compression alone uses the pinned Godot binary in an isolated empty temporary project, through `PackedByteArray.decompress`, with a 30-second deadline. Missing codecs/unsupported versions, malformed offsets, excessive sizes/depth and corrupt storage fail before native promotion. The source container is read-only. Native first builds, no-change builds, corrupt-source preservation and editor text/binary workflows have separate probes.

## How proof collection works

`ci/contract-probes.json` maps each reviewed contract to named probe executions, required checks and delivery (`engine` or `workflow`). The integration test emits explicit `contract_assertions`. Actual cold language entry counters help establish native delivery; direct trait calls alone do not qualify engine marshalling. No per-frame callback counters are added. RefCounted globals are released after the registry borrow ends; an engine regression exercises a Rust destructor querying that registry during removal.

`tools/contract_evidence.py` validates the raw reports against the immutable commit SHA, exact source archive SHA-256, pinned Godot/Rust and host profile. It creates `contract-evidence.json` plus `contracts/*.json` with report digests. Verification recomputes the book and every proof. Unreviewed assertions, stale reports, foreign archives, unsafe paths and changed files are rejected. The Linux qualifier runs collection automatically for its new probes.

A composite workflow can declare `probe_checks`: each named probe must prove its own checks, and their union must equal the contract's reviewed required checks. All declared probes are required. A successful binary round-trip alone cannot approve binary-only discovery or the editor workflow. Rules can require a positive integer native observation; booleans, missing counts and zero are rejected. The proof book reports mandatory total, individually validated, implemented without proof, blocked, partial and unimplemented counts separately.

A book may be **partial** and still have individually valid proofs. `--require-complete` makes missing coverage an error. Stable promotion always requires complete mandatory coverage and independent human acceptance. The stable CLI gate reads the policy from the tested ZIP and ignores self-declared validated rows in platform reports. Supply the proof book through `--contract-evidence profile=/path/to/contract-evidence.json`.

## Recovery and integrity

File-operation transactions share the builder's stable ownership lock. They verify preview-time disk and buffer snapshots before any write. A failed publication restores prior contents; interrupted writes recover at plugin startup or before a build. Recovery refuses to overwrite unrelated edits and retains the journal on conflict. Completed journals do not block builds after later folder moves. Filesystem scan requests are coalesced for a future process frame and wait for the native first scan and imports to finish. Recovery, source creation and file-operation undo/redo share this gate; they do not start an inline scan from a deferred callback. They use incremental `scan_sources()` rather than replacing the filesystem root with a full `scan()` while Godot's documentation loader can still reference it. This avoids reentering plugin initialization and active scan threads. Unchanged files are not rewritten during recovery. Source is UTF-8; file modes are retained. Source transactions do not modify Cargo dependencies.

The preview explicitly states that file operations write disk. Unsaved participating buffers require Save All. Undo/redo follows native editor history and verifies sources before restoring. Journal retention is capped at 64 transactions / 32 MiB; archive completed history only when it is no longer needed for undo.

The native export smoke opens the real Project export dialog, selects the Rust preset, invokes Export Project, publishes a bundle, injects invalid Rust and checks that the previous bundle's digest survives. It launches the actual exported executable. Only the deliberate failed-export diagnostic is accepted; unexpected engine errors fail the probe.

## Remaining mandatory boundaries

The [generated matrix](SCRIPT_CONTRACT_MATRIX.md) is authoritative. Of the original 30 blocked + two partial mandatory contracts, debugger instance lookup and the embedded-script workflow now have implementations and targeted native tests. The current inventory is **789 implemented, 29 blocked, one partial**, out of 819 mandatory contracts. This is not complete individual qualification or stable release approval.

Remaining gaps include 23 raw-pointer audio/physics/movie/text interfaces, native MethodInfo defaults, automatic static syntax, main-thread behavior ownership versus arbitrary thread groups/background materialization, unrestricted synchronous reentrancy and cyclic Resource persistence. Attached/UID-bearing LSP file moves/removals remain partial. An integer pointer Variant alone is neither a buffer lifetime nor proof of a trusted engine call; it must not become a safe slice in generic dynamic dispatch. Native proxy classes with typed borrowed contexts are a possible separate adapter design, requiring per-interface tests, real engine invocation, audio-thread ownership and persistent glyph storage. They are not implemented by the debugger pointer registry.

The official 4.7.2 MethodInfo/static-hook limitations remain. The optional [contracts-v1 engine profile](CUSTOM_ENGINE_PROFILE.md) implements native default metadata and automatic static syntax using a pinned patch and negotiated capability marker. Targeted native tests pass, including a build-record-bound run, but the full custom platform is not qualified. Its projected inventory is 791 implemented / 27 blocked / one partial; the official inventory remains 789 / 29 / one. Profile-specific proof collection requires the exact upstream source, patch and editor binary digests and cannot promote these contracts in official-engine evidence. Export from this custom profile is refused before Cargo or staging until matching templates are qualified. Aliasing or `Send` rules cannot be bypassed by casting `Rc`/`Gd` across threads. The matrix retains these gates instead of counting diagnostic refusal as support. See [focused execution](CONTRACT_FOCUS.md).

## Mobile evidence

`tests/android_device_campaign.py --prepare-only` builds and verifies debug/release APKs without requiring a phone or issuing installation/removal commands. Godot's Android exporter may perform normal ADB discovery during preparation. The fixture must contain `project/` and `release/*-godot.zip`; `--source-sha` is a full immutable commit. Its output is `prepared-not-executed`, never a passing runtime report. `--run-prepared --serial DEVICE` verifies both APK digests before inspecting/installing on a physical ARM64 device. It installs/removes only `org.godot.rustvalidation.f09` and reads that application's logs without clearing global logcat.

The frozen baseline `9cb3ebbad32fd7065260e43e13ddfa6ab4b8d08b` passed debug/release on a physical Poco C65 (Android 15), including callbacks, Resources, workers and pause/resume; the disposable app was removed. That baseline also passed the complete Linux campaign. New commits require their own applicable release regressions. iOS is explicitly out of scope, not a pending hardware gate. The active work is [contract implementation and individual proof coverage](CONTRACT_FOCUS.md); the four-step plan considers export and Android implementation complete.

For an automated isolated fixture, run:

```sh
python3 addons/rust_scripting/tools/qualify_android.py \
  --archive /path/to/candidate-godot.zip --source-sha FULL_40_CHARACTER_COMMIT \
  --output /path/outside/project/android-validation \
  --sdk /path/to/android-sdk --godot /path/to/godot --templates /path/to/4.7.2/templates
```

When both APKs are ready, repeat the same arguments with `--run-prepared --serial DEVICE_SERIAL` to execute the physical campaign. Preparation checks pinned Godot/Rust, uses the source ZIP's validation lock and bootstraps the separate host editor library before exporting the ARM64 application. It does not install anything on a phone. The default signing key is disposable test-only material, never a store signing key.


## Native moves in contracts-v2

The next optional profile extends the partial file-operation workflow with staged native dependency rewrites, UID sidecars, byte-exact journals and editor cache synchronization. It includes binary-updater corrections and preserves ordinary behavior fields across path-only moves. Development version dev.4 adds cancellable preparation, guarded commit, autoloads, safe closed-file deletion, permutations and lexical reference adapters. It does not reclassify arbitrary loader/dynamic-reference handling as complete. [Transaction details](WORKSPACE_TRANSACTIONS.md) describe the exact bounds and failure/recovery probes. See [profile details](CUSTOM_ENGINE_PROFILE.md#additional-contracts-v2-development-profile) and [ordered next steps](NEXT_CONTRACT_STEPS.md).
