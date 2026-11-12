# Rust file specification

The add-on recognizes two kinds of `.rs` file. The distinction is **Godot script registration**, not compiled versus interpreted code.

| Kind | Marker on first line | Godot resource | Node attachment | Build route |
| --- | --- | --- | --- | --- |
| Godot-readable Rust | `// godot-rust-script` | `RustScript` | Yes | Add-on generated bridge and GDExtension |
| Ordinary Rust | None | Inert editor text wrapper | No | Cargo module or dependency, when referenced |

The marker must occupy the first line by itself, with optional surrounding whitespace. A longer comment such as `// godot-rust-script-example` is not a marker. A marked file must implement `RustNodeScript` for a `Script` type; the add-on discovers it, generates a mirror, and builds it into the native library. Unmarked Rust files remain outside this scan and can use any normal Rust crate layout.

Use **Attach Script → Rust → Godot Node Adapter** on a selected node for the marked template. For an unmarked module, right-click a FileSystem folder and choose **Create... → Pure Rust Module...**. **Project → Tools → New Pure Rust Module...** and **Rust dock → Tools → New Pure Module...** remain available. The add-on stores the templates separately under `addons/rust_scripting/templates/`; creating a pure module does not declare it in Cargo automatically.

The add-on does not prescribe a `game_core` directory or game state machine. If a project later adds a pure Rust crate, its `Cargo.toml` must be referenced through a normal Cargo path dependency from the add-on crate. Only the marked adapter should depend on that crate; the pure crate should not depend on Godot or the adapter when it is intended to stay engine independent.

An optional `.gdignore` in an ordinary Rust crate keeps its source out of Godot's FileSystem panel. The add-on skips ignored directories and Cargo `target` directories while looking for marked scripts.

See the packaged [Rust file types guide](RUST_FILE_TYPES.md) and [language/editor support](LANGUAGE_EDITOR_SUPPORT.md). Generated files under `addons/rust_scripting/rust/src/bridge/scripts/` are build outputs and must not be edited. Native code changes load in a new game process; changes to a loaded editor library require restarting the editor.
