# References

This add-on implements a Rust script language for Godot. The Rust files users attach to nodes are compiled into this add-on's GDExtension; they are not interpreted at runtime.

## Godot APIs

- [Installing editor plugins](https://docs.godotengine.org/en/4.7/tutorials/plugins/editor/installing_plugins.html) and [making editor plugins](https://docs.godotengine.org/en/4.7/tutorials/plugins/editor/making_plugins.html)
- [The `.gdextension` file](https://docs.godotengine.org/en/4.7/engine_details/engine_api/gdextension/gdextension_file.html)
- [ScriptLanguageExtension](https://docs.godotengine.org/en/4.7/classes/class_scriptlanguageextension.html) and [ScriptExtension](https://docs.godotengine.org/en/4.7/classes/class_scriptextension.html)
- [WorkerThreadPool](https://docs.godotengine.org/en/4.7/classes/class_workerthreadpool.html) and [thread-safe APIs](https://docs.godotengine.org/en/4.7/tutorials/performance/thread_safe_apis.html)

## Rust tools

- [`godot` crate 0.5.5 API](https://docs.rs/godot/0.5.5/godot/) and the [godot-rust book](https://godot-rust.github.io/book/)
- [Cargo book](https://doc.rust-lang.org/cargo/), [`cargo new --lib`](https://doc.rust-lang.org/cargo/commands/cargo-new.html), [path dependencies](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#specifying-path-dependencies), and [`rustfmt`](https://github.com/rust-lang/rustfmt)
- [rust-analyzer manual](https://rust-analyzer.github.io/book/)

For the add-on's editor actions, build flow, and script contract, see [Language and editor support](LANGUAGE_EDITOR_SUPPORT.md). The [roadmap](ROADMAP.md) records limits and planned work.
