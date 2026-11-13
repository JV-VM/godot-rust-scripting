# Rust export targets

The export helper builds an explicit Rust target and stages its library under `rust/export/<os>/<arch>/<debug|release>/`. The `.gdextension` template maps these artifacts. A desktop editor still loads its debug library from `rust/staged/debug/`; native desktop debug preparation updates that copy too. Restart the editor after native changes. Existing installations must merge the new `[libraries]` mappings from the template into their active descriptor before using new targets.

| Target | Build integration | Evidence in this environment |
| --- | --- | --- |
| Linux x86_64 | GNU target, debug/release | Explicit builds, PCK and standalone debug/release executables tested |
| Linux arm64 | GNU target | Unvalidated |
| Windows x86_64 | MSVC target | Native VM lifecycle/debugger/guarded-export campaign; exact candidate report required |
| Windows arm64 | MSVC target | Unvalidated |
| macOS arm64 | Apple target | Native VM lifecycle/debugger/guarded-export campaign; exact candidate report required |
| macOS x86_64 | Apple target | Unvalidated |
| Android arm64/x86_64 | NDK linker and target-specific `.so` | 0.1.10-rc.2 debug/release ran on physical Poco C65 (ARM64/Android 15); older x86_64 companion ran on API 26 emulator. New source requires its own report |
| iOS arm64 | Apple target and generated `.framework` | Requires macOS, Xcode, signing and device validation |
| Web | Not configured | Upstream Wasm support remains experimental |

Use Godot's matching export templates. A successful Cargo build proves compilation; a PCK test proves resource loading with a native library present. Neither proves that a standalone binary, APK or signed iOS app works on its target device.

## Project → Export

The plugin registers **Rust (transactional)** as a public export platform. First configure an ordinary platform preset (for example `Desktop`, Linux x86_64, with the matching export template). Add a **Rust (transactional)** preset, set **Rust → Native Preset** to `Desktop`, then use **Export Project** and select a ZIP outside the project. Save Rust buffers and finish active builds first. The wrapper delegates the configured native target, validates its Rust build/export acknowledgement and atomically publishes a complete ZIP. A failed build preserves the previous ZIP.

This is a new platform inside the native export dialog. Ordinary unwrapped presets keep Godot's stock export-hook cancellation limitation. Export PCK alone, Run/deploy flags and macOS universal binaries are not supported by this wrapper; select an explicit architecture. CLI automation may use the existing `export_game.py --bundle` command below. A project export is synchronous; this does not promise a responsive native export dialog during compilation. Native-dialog success, failed-build preservation and executing the exported game are required in both headless and rendered X11 qualification.

## Prepare a target

From your Godot project:

```sh
python3 addons/rust_scripting/rust/build_export.py --os linux --arch x86_64 --debug
python3 addons/rust_scripting/rust/build_export.py --os android --arch arm64 --check
python3 addons/rust_scripting/rust/build_export.py --os android --arch arm64
```

`--check` checks prerequisites without compiling. Install the Rust target reported by a failed check. For Android, set `ANDROID_NDK_HOME` (or `ANDROID_NDK_ROOT`) to the NDK directory. `ANDROID_API_LEVEL` defaults to 24. Alternatively supply Cargo's target-specific linker environment variable. Select NDK/API versions compatible with your Godot version. For iOS run on macOS with Xcode and the `aarch64-apple-ios` Rust target. The helper generates a framework; Godot's iOS exporter/Xcode still handles the application's signing and provisioning.

Build failures return a nonzero status and do not promote a failed Cargo output. The helper shares the editor builder's per-installation lock. Cross-desktop debug exports are rejected because the editor debug library path is shared; release paths are architecture-specific. Cross builds still require a working linker and SDK; installing a Rust target alone is insufficient.

## Export with a prerequisite gate

The stock GUI export hook reports errors but its callback cannot cancel native output. Use **Rust → Tools → Export Rust bundle…** for guarded GUI publication, or this wrapper for automation. Both reject invalid Rust syntax, require a successful export-hook acknowledgement, stage privately and preserve the previous output on failure:

```sh
python3 addons/rust_scripting/tools/export_game.py \
  --godot /path/to/godot --project /path/to/project \
  --os linux --arch x86_64 --preset Linux \
  --output /path/outside/project/game.zip --bundle
```

The bundle ZIP includes the executable, PCK, libraries and a SHA-256 file receipt. Without `--bundle`, ordinary executable/PCK output uses verified backups and a recovery journal; the next invocation recovers an interrupted publication. This does not provide simultaneous multi-file visibility to other readers. Use the preset matching the OS and architecture. Android presets may select more than one ABI; prepare every selected ABI. The wrapper and GUI hook build target libraries rather than silently reusing a host binary. Exported native libraries must accompany the PCK. Marked `.rs` resources are included by the export plugin; pure Rust source compiles into the native library and is not needed as runtime source.

## Regression probes

Set `GODOT_BIN` to the editor executable and optionally `CARGO_TARGET_DIR` to a reusable external Cargo cache, then run:

```sh
python3 addons/rust_scripting/tests/batch_semantics_smoke.py
python3 addons/rust_scripting/tests/object_export_smoke.py
```

Both tests use disposable projects and source-only packaging. Full desktop/mobile validation also requires launching the actual exported application on each claimed platform. See the [reliability gates](RELIABILITY_PLAN.md) and upstream [Android](https://godot-rust.github.io/book/toolchain/export-android.html) and [iOS](https://godot-rust.github.io/book/toolchain/export-mac-and-ios.html) instructions.

Set `RUST_TEST_ANDROID=1` and `ANDROID_NDK_HOME` when running `object_export_smoke.py` to also compile its generated Rust scripts for Android ARM64 release. This checks the library build, not APK packaging or device execution.

Set `GODOT_EXPORT_DEBUG_TEMPLATE` to a matching Linux x86_64 debug export template to also export and run a standalone debug executable. The test enables the export plugin for that export. Templates are cached outside the Godot project.

## Validation on 2026-11-09

Build Editor now reports Cargo/Rustc executable paths and versions before compiling. The minimum supported Rust compiler is 1.94. Rustup 1.99.1 was selected in the local environment and inside Steam Linux Runtime with the corrected PATH. A toolchain override supplied explicitly through `CARGO`, `RUSTC` or Rustup still applies.

Linux x86_64 debug and release executables were exported with the plugin and CLI gate, then executed. Their fixture checks Node callbacks, RefCounted methods and reference release, Resource state and persistence, and invalid-base rejection. The checks use explicit failures because GDScript assertions are omitted in release.

Android ARM64 and x86_64 debug APKs were generated with the official matching Godot template, Java 21 and NDK 27.1.12297006/API 24. APK signatures and native ELF architecture are checked. The x86_64 companion ran on an API 26 emulator: callbacks, properties, callable methods, resource persistence, background pause and resume passed. At that earlier 2026-11-09 test no ARM64 device was connected; the later 0.1.10-rc.2 campaign below supersedes that historical limitation. SwiftShader reported shader/uniform errors on the emulator; this is script/runtime evidence, not graphics validation.

To reproduce, first run the object fixture with a fresh external directory:

```sh
GODOT_BIN=/path/to/godot \
GODOT_EXPORT_DEBUG_TEMPLATE=/path/to/linux_debug.x86_64 \
GODOT_EXPORT_RELEASE_TEMPLATE=/path/to/linux_release.x86_64 \
RUST_EXPORT_TEST_DIR=/path/outside/project/new-fixture \
python3 addons/rust_scripting/tests/object_export_smoke.py
```

Then provide Android tools and an authorized adb device. An x86_64 emulator gets a separate companion APK; its result must not be reported as ARM64 execution:

```sh
ANDROID_NDK_HOME=/path/to/ndk \
python3 addons/rust_scripting/tests/android_export_smoke.py \
  --fixture /path/outside/project/new-fixture --godot /path/to/godot \
  --template /path/to/android_debug.apk --sdk /path/to/android-sdk \
  --java /path/to/jdk --serial emulator-5554
```

The test uses isolated Godot editor settings and a test-only signing key inside the external fixture. It preserves APKs, Linux outputs and runtime logs there. The desktop/mobile fixture is a validation game, not the user's game project.

F09/F10 qualification, physical-device reproduction, guarded export boundaries and stable promotion requirements are documented in [release acceptance](RELEASE_ACCEPTANCE.md). Earlier evidence above belongs to its recorded source/version; it does not qualify a modified candidate.

## Native macOS templates

Godot 4.7.2 official macOS templates contain universal executables. An explicit ARM64/x86_64 export preset looks for a matching thin executable name. On macOS, `python3 addons/rust_scripting/tools/fetch_native_godot.py --output /external/sdk-cache` fetches digest-verified official assets and derives matching native debug/release templates using Apple `lipo`. It prints the resulting paths and records original/derived SHA-256 values. Select that ZIP in both custom template fields of the matching native architecture preset. The source archive remains untouched. This prepares a native SDK fixture; it does not qualify another architecture, debugger, store signing or notarization. The desktop smoke uses built-in ad-hoc signing for local testing.

## Source-bound desktop/device qualification

The complete desktop campaign now checks a canonical ZIP shared by native Windows x86_64 and macOS ARM64 hosted VMs, including actual rendered editor and debugger dock, live native staging followed by a new game process, upgrade with a custom Cargo library, injected failed upgrade, binary/full-install rollback, and successful/failed guarded GUI/CLI exports. Every check must pass in that candidate's report. Hosted native VMs are not evidence for another ABI or for iOS/mobile devices.

The immutable [0.1.10-rc.2 release evidence](https://github.com/JV-VM/godot-rust-scripting/releases/tag/v0.1.10-rc.2) includes signed debug/release execution on a physical Poco C65 (model 2310FPCA4G, Android 15/API 35, ARM64, GL Compatibility), with callbacks, Resources, Godot workers and pause/resume. These test-only signatures do not cover store publication. Preserve the source/archive binding: changing the plugin requires fresh approval; never relabel this older report as a test of a newer ZIP. See [release acceptance](RELEASE_ACCEPTANCE.md) for reproduction and remaining stable-release conditions.
