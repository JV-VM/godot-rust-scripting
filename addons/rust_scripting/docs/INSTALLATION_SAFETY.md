# Reliable startup, staging and upgrades

The 0.1.7-rc.2 candidate adds a common transaction path for Build Rust, Build Editor and native rollback. These changes serve unrelated Godot projects and do not depend on game scenes or local gameplay crates. Validation here targets Godot 4.7.2 / Rust 1.99.1 / Linux x86_64; the minimum Rust remains 1.94.

## Headless startup boundary

Godot's deferred extension-documentation generation can run after EditorHelp has destroyed its document store. We reproduced SIGABRT (-6 / shell exit 134) with both `--headless --editor --quit` and `--headless --import` in a fresh project with an active extension and disabled GDScript EditorPlugin. See upstream [issue 111048](https://github.com/godotengine/godot/issues/111048), [issue 111645](https://github.com/godotengine/godot/issues/111645) and the [proposed engine fix](https://github.com/godotengine/godot/pull/123658).

The add-on now registers a small native EditorPlugin automatically with Godot. In a headless editor, it requests the RustScript help entry through the public ScriptEditor.goto_help API. The Godot 4.7.2 implementation joins its documentation worker before returning, allowing the queued documentation work to complete while editor data still exists. This is synchronization using editor infrastructure, not an arbitrary sleep or fixed frame count. Interactive editor sessions do not execute this barrier. The native plugin loads even when the GDScript Rust dock plugin is disabled; game runtime callbacks do not run it.

Ten consecutive cold-cache quick-quit/import runs are covered by the reliability smoke test, in addition to the initial eight-run investigation. This is a tested containment for this integration, not a patch to the Steam/official Godot executable or a guarantee for arbitrary extensions/engine versions. The headless help workspace may include the RustScript documentation entry. Requalify the barrier when changing Godot versions, including when an upstream fix becomes available.

## Candidate validation and promotion

Before promotion, a disposable Godot process loads a copy of the native candidate and checks RustScript class registration and the Rust language provider. A failed load, crash or timeout rejects the candidate. Nothing is loaded into the Python installer or injected into the running editor. The probe verifies registration, not all user gameplay/tool behaviors.

The Python helper holds an OS lock through compilation, validation and promotion. Build Rust and Build Editor share this helper; explicit shared Cargo caches also have an artifact lock so another project cannot replace a just-built library before it is archived. OS locks are released when a process dies.

Promotion retains immutable SHA-256 archives and writes a durable recovery journal before replacing the binary, version stamp, descriptor or history. Replacements use temporary files and atomic renames; POSIX directories are fsynced. Failure restores the previous files. If restoration itself fails (permissions, unavailable filesystem), the journal and known-good archive remain for a later retry. Archives are pruned only after commit. Windows filesystem/durability behavior still needs platform-specific validation; no claim of power-loss safety on every filesystem is made.

Unchanged library/stamp/descriptor bytes do not rewrite the active library or history. Native code still needs a new game process or editor restart. This does not enable native hot reload.

CLI builds must know the Godot editor used for validation:

```sh
python3 addons/rust_scripting/rust/build_editor.py --godot /path/to/godot
# Or set GODOT_BIN. The Godot editor buttons pass their own executable automatically.
```

Recover an interrupted promotion without building:

```sh
python3 addons/rust_scripting/rust/build_editor.py --recover
```

The native rollback button uses this same validator/journal. Archives from a different or unknown plugin version are rejected: mixing an old native API with new editor scripts is unsafe. For a complete plugin upgrade rollback, restore the previous source installation as described in [upgrading](UPGRADING.md).

## Source installation transaction

The Python installer builds and validates a pending add-on in the same project's addons directory before swapping the installed source. Relative Cargo dependencies such as ../../../core therefore retain their meaning. The project.godot file and user scenes/scripts are not rewritten. Failed fresh installs leave no partially installed add-on. Failed upgrades preserve the previous installation.

A source-only release includes a vendor-file receipt. During upgrade the installer checks managed files, preserves unmanaged files, and retains the project's exact Cargo.toml bytes when the upstream manifest requirements are unchanged. Changed managed files, user-file collisions, or changed upstream Cargo requirements cause an actionable refusal before replacement. There is no silent dependency merge. Legacy versions require an extracted matching old-release baseline. An upgrade retains the full previous installed directory at addons/.rust_scripting.previous; this is a recovery copy, not a distribution artifact. Both Godot and Cargo discovery ignore the install/backup directories.

Interrupted directory swaps recover from a separate project journal. The next installer run performs recovery first; explicit recovery is also available from an extracted release:

```sh
python3 install_rust_scripting.py /path/to/project --recover
```

Keep Godot closed while upgrading or restoring an installation. The installer verifies source snapshots again before commit to catch changes made during compilation. Interruption and write-failure tests cover recovery after the new directory/binary becomes visible but before commit, and failed recovery followed by a successful retry. Recovery is synchronous: if an editor is opened on a project with a pending journal before running recovery, it may observe a partial transaction. Recover before reopening after an interrupted update.

## Reproduce

```sh
python3 addons/rust_scripting/tests/test_transactions.py
GODOT_BIN=/path/to/godot CARGO_TARGET_DIR=/external/cache \
RUST_RELIABILITY_TEST_DIR=/new/external/proof \
python3 addons/rust_scripting/tests/reliability_smoke.py
```

The portable, contracts, clean-install and export regressions remain complementary. This stage does not close all P1 ownership/WorkerThreadPool tests, all P0 GUI/platform gates, or platform qualification. The Linux CI workflow includes the new checks but still requires hosted execution.
