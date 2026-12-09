# Optional contracts-v1 engine profile

The normal installation continues to use official Godot **4.7.2.stable.official.ed1daf0bf**. This opt-in development profile builds a separate Linux x86_64 editor. It never replaces Steam, the official editor or a project's engine executable. Full platform qualification remains pending.

Two contracts have implementations and targeted native tests in this profile:

- Native `MethodInfo.default_arguments` copied from the GDExtension pointer array, including default argument reflection.
- Native script constructors and static calls such as `const Math = preload("res://math.rs")`, `Math.new()` and `Math.multiply(5)`, plus named global Rust classes. Declared static methods are reflected separately per script.

The SDK remains pinned to godot-rust 0.5.5 with API 4.7. The plugin negotiates the exact `ScriptExtension.get_native_script_contracts()` marker at scene initialization. Without that marker it keeps the official behavior: explicit `script.instantiate([...])` and `script.invoke_static("name", [...])`; native default metadata is omitted to avoid the original copying bug. No unsafe ABI override is attempted on stock Godot.

## Build and run

Run from the plugin repository root:

```sh
# Prepare pinned source, SCons and patch in an external cache only.
python3 addons/rust_scripting/tools/custom_engine.py
# Build an additional editor. The first build takes time and disk space.
python3 addons/rust_scripting/tools/custom_engine.py --build --jobs 2
```

The default cache is `~/.cache/godot-rust-validation/custom-engine/4.7.2-contracts-v1/`. The build needs a Linux x86_64 compiler/toolchain and at least 12 GiB free. Source and SCons downloads are hash checked; offline reuse is supported. The builder refuses modified patch targets instead of overwriting local changes. The recipe uses OpenGL/X11; Vulkan, Wayland and D-Bus are disabled. It is a development recipe, not a general Godot distribution.

`build-record.json` contains upstream archive/commit, patch hash, command, version and immutable editor path/hash. A successful build is marked `built-not-qualified`. Launch the `binary` path from that record with `--editor --path /path/to/disposable-project`. Build the plugin through its usual Build Editor command, then restart that editor. Do not manually edit generated bridge files. Native code changes still require a new process.

To repeat the focused probe, substitute the exact paths from your record:

```sh
GODOT_BIN=/external/cache/editors/BINARY_SHA/godot \
python3 addons/rust_scripting/tests/native_profile_smoke.py \
  --profile contracts-v1 \
  --engine-record /external/cache/build-record.json \
  --output /external/diagnostics/custom-profile-new-run
```

`--output` must be a new directory outside a game project. The test verifies the executable against the record and authored manifest, copies the record into its evidence directory and checks real GDScript-to-Rust calls. Use `--profile official` with the official executable to check fallback behavior.

## Proofs and release gates

`linux-x86_64-contracts-v1` is a separate qualification target. `ci/release-policy.json` projects only the two implemented contracts; it cannot remove IDs, waive requirements or self-validate rows. Its implementation inventory is **791 implemented / 27 blocked / one partial**, out of 819 mandatory contracts. The official profile remains **789 / 29 / one**. Implementation counts are not individual proof counts.

The reviewed `native-profile` probe is accepted only for the custom profile. On contracts-v2, the two workflow proofs require native debug and release exports and rejection of the wrong template in each mode. Evidence must match the source ZIP, plugin commit, pinned Rust, modified Godot version, upstream commit/archive, patch SHA and actual editor SHA. The copied build record is hashed and checked again when proofs are verified. Old official proof books remain verifiable using their original frozen policy.

Two focused passing contracts do not approve a platform. Bootstrap, rendered editor, upgrade, rollback, native debugger, exports and export failure recovery remain required by the full qualification policy. Stable release additionally requires complete individual mandatory coverage and independent human/project acceptance.

## Current boundaries

For contracts-v2 on Linux x86_64, use the guarded CLI export with a matching
build record and explicit template paths in the native Linux export preset.
The wrapper supplies the selected template to the Rust preflight, which checks
the actual executable and template digests and version against the patched
engine build record. The original v1 profile still requires its own template
integration.

Raw-pointer audio/physics/movie/text contracts, arbitrary thread-group/background ownership, unrestricted synchronous reentrancy, cyclic Resource persistence and attached/UID-aware LSP file operations are not completed by this patch. Batching remains experimental. Other operating systems, Android custom templates and iOS are not qualified by this editor build; iOS is outside project scope.


## Additional contracts-v2 development profile

`python3 addons/rust_scripting/tools/custom_engine.py --profile contracts-v2 --build --jobs 2` builds another separate editor/cache. The v1 profile and official installation are preserved. All pinned archive files are checked before and after a build; locally modified pinned files are refused. A failed new build retains the last successful build record and immutable binary.

V2 adds a negotiated native dependency-rewrite helper. LSP resource moves can stage native updates in a disposable editor, then journal source bytes, `.uid` sidecars and dependent text/binary files. The partial workflow now includes guarded closed-file deletion, chained moves/permutations, owned autoload settings and lexical GDScript/Rust-parent/shader references. Preparation is asynchronous/cancellable; the final locked commit rechecks saved buffers, UIDs, references and settings. Live attached instances, retained references and unsupported loaders still refuse deletion/publication. See [transaction details](WORKSPACE_TRANSACTIONS.md). The isolated project contains vendor control code and copied resource data, without the original extension, autoloads or user plugins. Pure metadata UID queries preserve external identities without loading their resources. Sources and dependent buffers must be saved before structural changes.

The pinned binary updater also required fixes: use `file_exists` when publishing its candidate, copy the compressed stream by remaining length so its terminal byte survives, and retain a zero legacy metadata offset. These corrections are part of the v2 patch and its source/binary evidence; they do not change official Godot. The staging layer validates the resulting dependencies and binary storage before publication.

V2 also forwards native Resource path-change notifications to the scripting extension. On official/v1 engines, plugin-managed moves explicitly notify the existing `set_path_cache` hook after transferring the resource cache path. Manual runtime moves on those engines need that same notification; no per-callback path polling is introduced.

Renaming a Script resource no longer resets an attached Rust behavior merely because its file path changed. Batched source locations refresh on a cold scheduling rebuild; no extra path lookup is added per callback. Actual code revisions retain the existing refresh rules.

Use `tests/native_resource_edits_smoke.py --output /external/new-fixture --engine-record /external/v2/build-record.json` with `GODOT_BIN` set to that record's editor path. The probe exercises the real editor, UIDs, cached/live scripts, text/uncompressed/compressed dependencies, exact byte undo, redo, external-edit refusal and a fresh build/process. `tests/native_profile_smoke.py --profile contracts-v2` checks the default/static ABI and capability negotiation separately.

The focused acceptance sequence and remaining integration work are in [next contract steps](NEXT_CONTRACT_STEPS.md). V2 is experimental and uses engine-specific evidence. Its inventory stays 791 implemented / 27 blocked / one partial; a passing bounded-move probe does not approve the complete file-operation contract.


## Matching contracts-v2 templates

```sh
python3 addons/rust_scripting/tools/custom_engine.py --profile contracts-v2 --build --build-templates --jobs 4
GODOT_BIN=/path/to/v2/editor python3 addons/rust_scripting/tests/native_profile_smoke.py \
  --profile contracts-v2 --engine-record /path/to/build-record.json \
  --output /external/new-fixture --export
```

Use `RUST_CONTRACTS_ENGINE_RECORD=/path/to/build-record.json` with the guarded
export CLI. Set the debug/release custom templates in its native Linux export
preset using the corresponding binary paths in the record. The smoke test
exports and executes both modes and retains receipts and template hashes.


For the native Linux desktop campaign, set `GODOT_BIN` to the recorded editor
and `RUST_QUALIFICATION_ARCHIVE`, `RUST_QUALIFICATION_ARCHIVE_SHA256` and
`GITHUB_SHA` to the frozen plugin source. Run the packaged
`tests/desktop_campaign.py` with `--engine-record`, `--previous-install-zip`
and an external `--output` directory in a rendered X11 session. The runner
exercises native GDB, export failures, upgrade and rollback alongside the
profile-specific language and editor probes.
