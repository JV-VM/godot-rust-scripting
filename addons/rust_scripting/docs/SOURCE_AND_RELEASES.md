# Authoritative source and releases

The authoritative plug-in source is [JV-VM/godot-rust-scripting](https://github.com/JV-VM/godot-rust-scripting). Game repositories consume its source-only ZIPs; they are not build inputs. The root BASELINE.json records the qualified historical import. No game Cargo dependencies are present in this source tree.

[release-profile.json](../ci/release-profile.json) fixes the initial Godot/bindings/validation toolchain and public API policy. Rust 1.94 is the manifest minimum; the qualification profile actually tests Rust 1.99.1. User Cargo.lock/manifests are not replaced by the validation lock. Breaking pre-1.0 API changes need an explicit migration and regression evidence; tested old declarations stay usable unless a versioned migration says otherwise.

[baselines.json](../ci/baselines.json) pins upgrade packages from immutable versioned release tags (the historical `validation-baselines-v1` tag or a per-version tag such as `v0.1.7-rc.6`). Assets are verified by SHA-256 and embedded plug-in version before use. Changing/replacing a remote asset cannot silently change the baseline. Access to a private repository needs GitHub authentication; an explicitly supplied audited ZIP supports offline tests. Never fall back to the candidate itself or to the latest unreviewed workflow artifact.

The imported rc.4/rc.5 packages retain their original source revisions and qualification provenance. Their archive versions describe those historical assets, not the current source checkout. Subsequent candidates get their own source-bound evidence. Native updates still require a new game process or editor restart.

Run the [Linux qualification](LINUX_QUALIFICATION.md) from a fresh external directory. Both ZIPs, test logs, policy and hashes remain outside game projects. Default packages exclude generated bridges, binaries, Cargo targets and user dependencies; any future prebuilt packages must be separate per target and independently qualified.

The authoring macro component is versioned independently (`rust_script_debug` 0.2.0 for the typed API). Bump its package version whenever released macro behavior changes; copied release trees must not share a version identity with an older macro implementation in an explicit shared Cargo target. The validation lock/profile pin that component. The add-on's root manifest keeps the same dependency requirements as rc.6, so upgrades preserve the user's exact root Cargo text and local libraries rather than bypassing the manifest-merge guard.
