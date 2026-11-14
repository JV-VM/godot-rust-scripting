# Rust Scripting plug-in workspace

Inherit ~/AGENTS.md and the global interaction profile. This repository is the authoritative plug-in source; game projects are consumers. Follow .codex/agentic for runs and continuity.

Before the first edit to an existing authored file, copy it to .codex/backups/files/<relative-path> preserving metadata; never overwrite an existing backup. New files need no earlier copy. Generated caches and run journals are exempt.

Do not edit generated bridge sources manually. Keep pure Rust modules unmarked and attachable scripts marked. Tests and distributions go to external disposable directories, never into a user's game. Preserve user Cargo dependencies and authored files during installation/upgrades. Do not claim support without source-bound platform evidence. Godot 4.7.2/Linux x86_64 is the initial qualified profile. Native updates require a new process/restart; batching remains opt-in and experimental.

## Current handoff

Before resuming the authorized integration blocks 1 through 3, read `addons/rust_scripting/docs/HANDOFF_1_3.md`. Its numbering follows the latest user plan (core proofs, native interfaces, multithreading), not the older file-operation sequence. Keep qualification evidence tied to its original source commit.
