# F09–F10: platform qualification and release acceptance

This procedure separates implementation, machine validation and independent human acceptance. The add-on remains a release candidate. A passing Linux campaign does not approve another OS/ABI or remove mandatory contract gaps from the [inventory](SCRIPT_CONTRACT_MATRIX.md).

## Platform evidence

The [release policy](../ci/release-policy.json) pins Godot 4.7.2 and Rust 1.99.1. Every profile needs a full immutable source commit, the exact source ZIP SHA-256, tool versions, native target execution, all required checks and artifact hashes. Cross-compilation, an emulator on another ABI, and a partial report cannot approve that profile. Test signing keys are never store-distribution credentials.

- Linux: run the complete [qualification campaign](LINUX_QUALIFICATION.md), including headless and rendered X11, genuine previous-release upgrade, interrupted recovery, native debugger, workers and workload checks. The new `guarded_export_smoke.py` exercises the real export dialog and CLI rejection of invalid Rust.
- Windows x86_64/macOS ARM64: the `Native desktop qualification` workflow uses hosted native `windows-2022` and `macos-15` VMs, pinned Rust, digest-verified official Godot assets and CodeLLDB 1.12.3. It first freezes one canonical source ZIP; each VM independently verifies package identity, then installs that exact ZIP. Coverage includes rendered editor, runtime, live staging/new process, binary rollback, old-release upgrade with preserved custom Cargo/files, failed-upgrade recovery, real debugger/dock, and successful/failed guarded GUI/CLI exports. Reports pass only after every required check succeeds; a green packaging or smoke job is insufficient. For explicit macOS architecture the helper derives thin template binaries using Apple `lipo` from the verified universal SDK, recording both hashes. This is SDK preparation, not cross-target qualification.
- Android ARM64: use an authorized physical device and the external disposable object fixture. `android_device_campaign.py` checks signed debug/release APKs, ARM64 ELF, callbacks, RefCounted/Resource persistence, Godot workers, real background/resume and execution without desktop tools. It installs/removes only `org.godot.rustvalidation.f09`, refuses an existing installation, hashes the serial, and reads only that app's log stream. Unlock the device and accept its USB-installation prompt. A denied installation is a blocked device run, not a runtime pass.
- iOS: explicitly out of scope by user decision; no qualification task or release requirement is planned for it. Existing helper code is not a support claim. Web remains a separate research track.

Example, after creating the object fixture using [the export guide](EXPORTING.md):

```sh
python3 addons/rust_scripting/tests/android_device_campaign.py \
  --fixture /external/new-fixture --sdk /path/android-sdk \
  --godot /path/godot --templates /path/matching-templates \
  --serial DEVICE_SERIAL --source-sha FULL_COMMIT_SHA --prepare-only
```

After preparation, keep the device unlocked and repeat the same command with `--run-prepared` instead of `--prepare-only`. This verifies both saved APK hashes, source/ZIP identity and runtime markers before installing, with no build delay between the two USB confirmations. Preparation alone is explicitly `prepared-not-executed`, never a runtime pass.

The SDK layout used by this campaign is NDK 27.1.12297006, build-tools 35.0.0, platform Android 35 and platform-tools; Java 21 is required. Matching `android_debug.apk` and `android_release.apk` must exist in the templates directory. The current campaign runs from Linux and explicitly selects `gl_compatibility` for both the project and its mobile rendering override. Vulkan is not qualified by this profile; any driver error still fails the campaign. It modifies only its explicitly supplied disposable fixture. Preserve compact logs/results and hashes; regenerate large native artifacts when needed.

The current desktop scope is Linux x86_64 and Windows x86_64. The two desktop campaign contracts are independent. `feature.windows-qualification` requires its own proof on Windows x86_64. The macOS ARM64 contract applies when that profile is announced.

## Guarded export and the native GUI boundary

Use **Rust → Tools → Export Rust bundle…** or the CLI with `--bundle`. Configure a normal Godot export preset first, select its matching target/ABI, and choose an absolute ZIP path outside the project. The operation stays in a background thread. Per-project wrapper ownership rejects overlapping wrapper exports. Rust parser rejections block staging even if Cargo itself succeeded. The wrapper also requires a successful acknowledgement from the actual export plugin; a missing/failed callback does not publish a ZIP.

An existing output ZIP changes with one atomic replacement only after both builds succeed. Ordinary executable/PCK export uses a recovery journal and verified backups; the next wrapper invocation restores an interrupted publication before starting. A failed restoration retains its journal. This is crash recovery, not simultaneous multi-file atomicity for external readers. Prefer ZIP bundles for distribution.

Godot 4.7.2's stock `EditorExportPlugin._export_begin` has no cancellation return. Its error message cannot guarantee that the stock Project → Export dialog wrote no output. That native GUI cancellation contract remains a blocker; the guarded dialog is a distinct supported path, not a claim of engine parity.

## Independent human acceptance

Use a project independent of the original game and a person who actually operates the workflow. Do not count an automated fixture or an AI-generated assertion as human acceptance. Starting from the exact candidate archives:

1. Install in a clean unrelated Godot project; enable/restart as documented.
2. Create/edit a pure Rust library/module and an attachable Rust script; verify their icons and editor analysis.
3. Synchronize a custom Cargo library twice; verify no duplicated declarations or lost dependencies.
4. Attach to a node, run a scene and save/load a Rust Resource; verify persisted state.
5. Stop at a real native breakpoint, inspect locals and continue using the declared debugger backend.
6. Export/run the actual target application in debug and release.
7. Upgrade from the pinned previous release while preserving authored files and custom dependencies. Exercise failure recovery and rollback in a disposable copy.
8. Review the logs and explicitly attest to the result. Failed/unperformed steps remain false.

Create an acceptance JSON only after this review. Required fields: `source_sha`, `archive_sha256`, `operator_kind: "human"`, `reviewer`, `independent_project: true`, a non-sensitive `project_fingerprint`, `explicit_reviewed: true`, and `evidence_sha256` of the reviewed evidence archive. `checks` must contain individually verified booleans for `install`, `pure-rust`, `godot-rust`, `cargo-library`, `scene-resource`, `debug`, `export`, `upgrade`, `rollback`. Do not include secrets, signing passwords or private project source in shared evidence.

## Fail-closed promotion

```sh
python3 addons/rust_scripting/tools/release_readiness.py \
  --source-sha FULL_COMMIT_SHA --archive /external/candidate-godot.zip \
  --profile linux-x86_64 --report linux-x86_64=/external/profile-report.json \
  --stable --acceptance /external/reviewed-human-acceptance.json \
  --output /external/stable-readiness.json
```

Exit 1 means blocked. The gate audits the source archive, checks every announced platform, rejects stale evidence, requires zero mandatory implementation gaps, and requires per-profile `validated_contracts`: each row has `id`, `status: "pass"`, matching `source_sha` and `archive_sha256`, and `evidence_sha256`. Declaring a row implemented does not prove its execution. Omit `--stable` only to evaluate a candidate's platform checks; that does not approve a stable release. There is no automatic generation of human attestations or missing contract proofs.

Publish candidates with immutable prerelease tags, both source archives, SHA-256 sidecars, source-bound qualification and readiness results, changelog and migration instructions. Never retag a failed candidate or call missing evidence approved. The Linux campaign writes separate `candidate-readiness.json` and `stable-readiness.json`; a green Linux qualification is not a stable promotion when the latter is blocked. CI tiers are fast Python/policy tests, native integration smoke, and the full Linux release campaign; fast/integration successes cannot replace the full release gate.

## Maintenance after release

The [release profile](../ci/release-profile.json) pins bindings/macros and the validation lock. Before changing Godot, Rust or bindings: regenerate the API inventory, review ABI/semantic changes and minimum Rust, document migrations, repeat contract/runtime/editor/export/upgrade campaigns on every claimed profile, then publish a new immutable candidate. Keep old binaries/receipts until validated promotion and recovery finish. Pre-1.0 APIs either remain compatible or have an explicit migration; native host changes still require a new process/editor restart. See [upgrades](UPGRADING.md) and [iteration/debugging](ITERATION_AND_DEBUGGING.md).

## Per-contract proofs

The stable CLI gate reads policy/matrix/probe mappings from the frozen tested ZIP. Supply `--contract-evidence linux-x86_64=/path/to/contract-evidence.json` alongside its platform `--report`. It revalidates source/archive/profile provenance and every raw-report/proof digest. Self-declared `validated_contracts` in a platform report are discarded. Missing or partial proofs block stable promotion. Corrupt/missing frozen policy inputs produce a blocked JSON result. A partial proof book may be used to measure progress; it does not approve a release.

## Current four-step delivery scope

Export (step 3) and physical Android (step 4) are complete for qualified baseline `9cb3ebbad32fd7065260e43e13ddfa6ab4b8d08b`. iOS is excluded. Active work covers step 1 (remaining mandatory contracts) and step 2 (individual source-bound proofs), as detailed in [the focused backlog](CONTRACT_FOCUS.md). The stable contract and independent-acceptance gates remain unchanged.
