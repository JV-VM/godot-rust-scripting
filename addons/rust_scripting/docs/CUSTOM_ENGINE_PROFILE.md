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

The reviewed `native-profile` probe is accepted only for the custom profile. Evidence must match the source ZIP, plugin commit, pinned Rust, modified Godot version, upstream commit/archive, patch SHA and actual editor SHA. The copied build record is hashed and checked again when proofs are verified. Old official proof books remain verifiable using their original frozen policy.

Two focused passing contracts do not approve a platform. Bootstrap, rendered editor, upgrade, rollback, native debugger, exports and export failure recovery remain required by the full qualification policy. Stable release additionally requires complete individual mandatory coverage and independent human/project acceptance.

## Current boundaries

Exporting with this custom editor is refused **before discovery, Cargo or staging** because matching patched export templates have not been qualified. Stock export templates do not implement this ABI; changing the editor alone cannot make static calls work in an exported game. Use the official engine profile and its explicit APIs for the currently supported export workflow.

Raw-pointer audio/physics/movie/text contracts, arbitrary thread-group/background ownership, unrestricted synchronous reentrancy, cyclic Resource persistence and attached/UID-aware LSP file operations are not completed by this patch. Batching remains experimental. Other operating systems, Android custom templates and iOS are not qualified by this editor build; iOS is outside project scope.
