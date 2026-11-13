# Contract completion — 0.1.12 development

These changes extend the reusable plugin. They are not a stable release or a declaration of complete GDScript parity. The published 0.1.11-rc.2 artifacts remain immutable. New source needs its own qualification on every advertised target.

## Implemented workflows

| Area | New behavior | Current boundary |
| --- | --- | --- |
| Language services | Main-thread engine/named globals, lifecycle, worker thread context, bounded debugger globals, helper/macro catalogs | Engine delivery and binding calls are reported separately; arbitrary native-call interception is not implemented |
| Built-in scripts | Marked source stored in text `.tscn`/`.tres`, generated native factories, callbacks, binary save/load and relocation | Binary-only author source discovery and full embedded LSP/source mapping remain incomplete |
| LSP file operations | Ordered create/rename/delete plus text edits for saved pure modules; disk snapshots, journals, conflict guards, native undo/redo | Attached or UID-bearing moves/removals require native FileSystem; deleting an open tab is refused |
| Export dialog | `Rust (transactional)` platform in Project → Export; delegates a native preset and publishes a guarded ZIP | Ordinary unwrapped presets retain the stock hook limitation; PCK-only and Run/deploy flags are unsupported |
| Proofs | Source/archive/profile-bound raw reports and individually hashed contract proofs | A passing group campaign does not automatically validate all its contracts; partial implementations remain partial |
| Android preparation | Both signed ARM64 APKs can be prepared without ADB | Physical callbacks/resources/workers/pause-resume must still pass on a connected device |

See [editor actions](EDITOR_ACTIONS.md), [persistence](PERSISTENCE_AND_LOADING.md), [language support](LANGUAGE_EDITOR_SUPPORT.md) and [export](EXPORTING.md) for the public workflows. Save author source before building; never edit generated bridge files. Native updates need a new game process or editor restart.

## How proof collection works

`ci/contract-probes.json` maps each reviewed contract to named probe executions, required checks and delivery (`engine` or `workflow`). The integration test emits explicit `contract_assertions`. Actual cold language entry counters help establish native delivery; direct trait calls alone do not qualify engine marshalling. No per-frame callback counters are added. RefCounted globals are released after the registry borrow ends; an engine regression exercises a Rust destructor querying that registry during removal.

`tools/contract_evidence.py` validates the raw reports against the immutable commit SHA, exact source archive SHA-256, pinned Godot/Rust and host profile. It creates `contract-evidence.json` plus `contracts/*.json` with report digests. Verification recomputes the book and every proof. Unreviewed assertions, stale reports, foreign archives, unsafe paths and changed files are rejected. The Linux qualifier runs collection automatically for its new probes.

A book may be **partial** and still have individually valid proofs. `--require-complete` makes missing coverage an error. Stable promotion always requires complete mandatory coverage and independent human acceptance. The stable CLI gate reads the policy from the tested ZIP and ignores self-declared validated rows in platform reports. Supply the proof book through `--contract-evidence profile=/path/to/contract-evidence.json`.

## Recovery and integrity

File-operation transactions share the builder's stable ownership lock. They verify preview-time disk and buffer snapshots before any write. A failed publication restores prior contents; interrupted writes recover at plugin startup or before a build. Recovery refuses to overwrite unrelated edits and retains the journal on conflict. Completed journals do not block builds after later folder moves. Filesystem scan requests are coalesced for a future process frame and wait for the native first scan and imports to finish. Recovery, source creation and file-operation undo/redo share this gate; they do not start an inline scan from a deferred callback. They use incremental `scan_sources()` rather than replacing the filesystem root with a full `scan()` while Godot's documentation loader can still reference it. This avoids reentering plugin initialization and active scan threads. Unchanged files are not rewritten during recovery. Source is UTF-8; file modes are retained. Source transactions do not modify Cargo dependencies.

The preview explicitly states that file operations write disk. Unsaved participating buffers require Save All. Undo/redo follows native editor history and verifies sources before restoring. Journal retention is capped at 64 transactions / 32 MiB; archive completed history only when it is no longer needed for undo.

The native export smoke opens the real Project export dialog, selects the Rust preset, invokes Export Project, publishes a bundle, injects invalid Rust and checks that the previous bundle's digest survives. It launches the actual exported executable. Only the deliberate failed-export diagnostic is accepted; unexpected engine errors fail the probe.

## Remaining mandatory boundaries

The [generated matrix](SCRIPT_CONTRACT_MATRIX.md) is authoritative. At this development point, 11 former empty language hooks have implementations; the previous 43 mandatory gaps become 30 blocked and two partial workflows. This is implementation progress, not 819 individually validated contracts.

Remaining gaps include raw-pointer audio/physics/text interfaces and debugger ScriptInstance pointers, native MethodInfo defaults, automatic static syntax, main-thread behavior ownership versus arbitrary thread groups/background materialization, unrestricted synchronous reentrancy and cyclic Resource persistence. Extension userdata cannot safely be substituted for an engine ScriptInstance pointer. Each gap needs its own cause audit: some require engine/binding work, while others are missing plugin mechanisms. In particular, the binding already returns an opaque ScriptInstance pointer at creation; debugger use still needs a safe lifetime/generation registry. Changing a matrix label cannot substitute for implementation and tests.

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
