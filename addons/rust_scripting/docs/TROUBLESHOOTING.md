# Troubleshooting Rust Scripting

## Gameplay InputMap errors repeat while editing

If messages such as `The InputMap action "move_up" doesn't exist` repeat while
the game is stopped, check whether a non-tool attached Rust script is running
in the editor. The editor's InputMap is separate from the gameplay actions in
`project.godot`; gameplay code should not poll it in editor callbacks.

The corrected bridge suppresses callbacks and custom script methods for
placeholders and non-tool editor instances, including after resource refresh
and late attachment. Scripts explicitly returning `true` from
`is_editor_tool()` may still execute in the editor. Property access for the
Inspector and native node methods remain available.

Rebuild/stage the plugin, save open scenes, and restart the editor once to load
the corrected native library. The running editor retains the previous library
until restart. Actual game processes still execute their gameplay callbacks;
genuinely missing gameplay action definitions must be fixed in Project Settings.

## Rust is missing from Attach Script

Enable **Rust Scripting** in **Project Settings → Plugins**. A source-only Godot ZIP needs its first native build before Rust can register as a language. The Python installer stages a library but leaves the descriptor inactive on a fresh install. Open the Rust dock and use **Build Editor** if the automatic build failed. When the dock prompts for a restart, save your work and restart the editor. A plain `cargo build` does not stage the library or activate the `.gdextension` descriptor; `rust/build_editor.py --godot /path/to/godot` validates/stages it; the EditorPlugin requests transactional activation through the helper. In headless mode, the plugin reports that a restart is needed without launching a GUI editor.

Godot 4.7.2 has an upstream headless quick-exit documentation race. The 0.1.7-rc.2 native startup barrier now synchronizes documentation through the public editor API, even with the dock plugin disabled; ten cold quick-quit/import runs passed. This is tested containment for this add-on, not an engine patch or complete platform qualification. See [installation safety](INSTALLATION_SAFETY.md) for the engine references, recovery commands and remaining boundaries. If an update was interrupted, run the extracted installer with `--recover` before reopening Godot. For GUI crashes keep the complete output and follow [complete upgrade rollback](UPGRADING.md#roll-back-a-complete-upgrade).

## Cargo cannot download a crate

**Build Editor** and **Build Rust** first try Cargo's local cache in offline mode. If a required version is missing, they retry the network. An error for `index.crates.io` or a crate such as `serde_json` means dependency resolution or download failed; inspect the complete Cargo output in the Rust dock. Restore access to crates.io or run `cargo fetch --manifest-path addons/rust_scripting/rust/Cargo.toml` on the target machine while it has connectivity, then retry the build. Do not delete the Cargo cache to solve a DNS error.

If Cargo reports that a C linker such as `cc` is missing, install a working native C toolchain for your platform. The Steam Linux runtime may need the host toolchain; the editor plugin has a host-toolchain path for the Linux x86_64 Steam container. A build failure after dependency download can still be a separate Rust compiler or linker error.

Cargo diagnostics name the internal crate `godot_rust_scripting` from `rust/Cargo.toml`. Its crate version may differ from the add-on release version shown in `plugin.cfg` and the ZIP filename.

## The Godot Asset Store cannot verify its repository

The Asset Store uses `store.godotengine.org`; Cargo uses `index.crates.io`. A failure to resolve the Asset Store hostname does not come from Rust dependency resolution or the add-on's Cargo cache. Check that `https://store.godotengine.org/api/v1/` opens in a browser or responds on the host network.

On Linux, a Godot editor kept running inside Steam's runtime across a network change can retain an old, read-only `/etc/resolv.conf`. In the originating environment, a fresh Godot process inside a new Steam runtime reached the Asset Store API while the old editor still used obsolete DNS servers. **Save your work, close the Godot editor and Project Manager completely in Steam, then relaunch the application**. Restarting only the project editor may reuse the same Steam runtime. Click **Retry** in Asset Store after relaunching. The local `-godot.zip` import does not depend on the online repository.

## A newer ZIP reports file conflicts

The `-godot.zip` archive is for a fresh installation through Godot's ZIP importer. An existing add-on has many matching paths, and Godot skips conflicting files rather than replacing the add-on consistently. Follow the [manual upgrade procedure](UPGRADING.md) for an existing project. Use the `-install.zip` archive and root-level Python installer only for a fresh installation outside Godot's importer.

## A build succeeds but changes do not appear

**Build Rust** stages changed code for a new game process. The editor keeps its already loaded native library, so changes to native script metadata or the language integration require an editor restart. The add-on does not safely hot-swap native code in a running editor. Use the Rust dock's restart action after saving your work. See [compilation and staging](LANGUAGE_EDITOR_SUPPORT.md#how-compilation-works).
