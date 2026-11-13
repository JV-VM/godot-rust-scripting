# Upgrade an existing Rust Scripting installation

Use the Python installer from an extracted release for transactional upgrades. Godot's AssetLib ZIP importer skips conflicting files and can leave a mixture of versions when used over an existing add-on. Save your work and close every Godot editor for the project before upgrading.

## Install or upgrade

For a fresh project, run from the extracted release:

```sh
python3 install_rust_scripting.py /path/to/project --godot /path/to/godot
```

For an existing installation with a release receipt:

```sh
python3 install_rust_scripting.py /path/to/project --upgrade --godot /path/to/godot
```

The installer builds/validates in a pending directory, preserves unmanaged user files and the exact custom Cargo.toml, then swaps installations under a lock with a recovery journal. It retains the previous installation in addons/.rust_scripting.previous. A build or validation failure leaves the old installation active. After success open Godot, enable Rust Scripting if necessary, and restart when prompted. Run a scene and review Rust diagnostics before exporting.

## Legacy installations and conflicts

Versions before the vendor receipt was introduced need the matching extracted old release as a baseline:

```sh
python3 install_rust_scripting.py /path/to/project --upgrade \
  --baseline /path/to/old-release/addons/rust_scripting --godot /path/to/godot
```

The baseline must match the installed vendor files. If a managed source was modified, a user file collides with an incoming file, or the new upstream Cargo.toml requirements changed, the installer refuses replacement and identifies the conflict. Review/merge those changes in a disposable project copy first. It does not guess which dependency declaration wins or silently discard custom source edits. Keep your project backup for major dependency migrations.

Project-specific dependencies such as ../../../core remain relative to the same project during the pending build. New project libraries can be connected through Sync Libraries after installation; see [Rust file types](RUST_FILE_TYPES.md#connect-the-add-on-to-a-custom-library).

## Recover interruption

From an extracted release, before reopening Godot:

```sh
python3 install_rust_scripting.py /path/to/project --recover
```

Recovery restores an uncommitted swap or completes retention of the previous directory after a committed swap. A failed restoration keeps its journal and backup for retry after fixing the filesystem error. Orphan pending directories from a killed preparation build are cleaned under the next installer lock.

## Roll back a complete upgrade

Close Godot. Move the current addons/rust_scripting directory to a safe location outside the project; retain it until recovery is verified. Rename addons/.rust_scripting.previous back to addons/rust_scripting. This restores matching editor sources, Cargo manifest and native library. Rebuild that installation with its helper and GODOT_BIN if needed, then reopen and validate the project. Preserve user changes made after the upgrade separately before restoring the old directory.

The **Rollback Rust** editor tool restores an earlier native build of the same plugin version, after validation. It rejects archives from a different or unknown plugin version; it cannot safely roll back editor sources or all user source changes. Native code still requires a new game process/editor restart.

See [installation safety](INSTALLATION_SAFETY.md) for transaction guarantees, boundaries and tests, and [troubleshooting](TROUBLESHOOTING.md) for toolchain/network errors.

## 0.1.10 candidate migration

No user Cargo dependency or script API rewrite is required from 0.1.9-rc.1. Upgrade the whole source add-on with the transactional installer; copying only the export dialog omits its Python helper, recovery code and hook acknowledgement. Enable Rust Scripting before guarded export, create a matching Godot preset and export outside the project. Old outputs remain usable; new bundles include a receipt. Native Project → Export retains its cancellation limitation. Review [release acceptance](RELEASE_ACCEPTANCE.md) before changing platform claims or promoting stable.

### Windows loaded DLLs

Activated debug descriptors select immutable `.versions/<sha256>.dll` files. Build Editor can stage and validate a new generation while the editor keeps its old loaded generation; the next game process/editor restart selects the newly committed descriptor. This does not replace running native code. Matching MSVC PDBs are retained by DLL hash under `.versions/symbols/` and verified before LLDB uses their search directory. Previous binaries/descriptors and their matching symbols stay available for rollback, and cleanup retries files that Windows still has loaded. Close the editor when upgrading a legacy installation whose descriptor points directly at the nominal DLL. Vendor receipt paths and distributed text are canonical across operating systems; existing user Cargo text is preserved byte for byte during upgrade.
