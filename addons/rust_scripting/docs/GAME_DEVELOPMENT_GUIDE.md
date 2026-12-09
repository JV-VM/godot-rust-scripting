# Making a game in Rust with the Rust Scripting add-on

This guide shows how to write a Godot 4.7 game in Rust with this add-on, from your first script to worker threads and native endpoints. It covers both kinds of Rust code you will write:

- **Godot-facing scripts** (*adapters*): `.rs` files attached to nodes and resources, written with the [`godot`](https://docs.rs/godot/0.5.5/godot/) crate (godot-rust 0.5.5).
- **Pure Rust**: ordinary crates and modules with no Godot dependency, which hold your game rules and are tested with `cargo test`.

Every example in this guide comes from `addons/rust_scripting/examples/guide/` (for example [player.rs.example](../examples/guide/player.rs.example)). `tests/guide_examples_smoke.py` compiles those files in a fresh project and runs them in Godot, so the code shown here is the code that is tested. To use an example, copy it into your project and remove the `.example` suffix.

> Install the add-on first; see the [README](../README.md#requirements) for per-OS prerequisites. This guide assumes Godot 4.7, Rust 1.94+, Python 3.11+ and `rust-analyzer`.

## Contents

1. [How the pieces fit](#1-how-the-pieces-fit)
2. [Your first script](#2-your-first-script)
3. [Writing Godot-facing scripts](#3-writing-godot-facing-scripts)
4. [Pure Rust: game rules outside the engine](#4-pure-rust-game-rules-outside-the-engine)
5. [Basic utilities](#5-basic-utilities)
6. [Advanced utilities](#6-advanced-utilities)
7. [Saving, loading and exporting](#7-saving-loading-and-exporting)
8. [Debugging and iteration](#8-debugging-and-iteration)
9. [Rules that keep a Rust game safe](#9-rules-that-keep-a-rust-game-safe)
10. [Recommended project layout](#10-recommended-project-layout)
11. [Reference](#11-reference)

---

## 1. How the pieces fit

| Kind of file | First line | Attachable? | Built by | Use it for |
| --- | --- | --- | --- | --- |
| Godot script (adapter) | `// godot-rust-script` | Yes: nodes, `Resource`, `RefCounted` | The add-on's generated bridge | Reading input, moving nodes, signals, Inspector fields |
| Pure module | none | No | Cargo, when declared with `mod` in a crate | Small helpers inside a crate |
| Pure library crate | none (`Cargo.toml` + `src/lib.rs`) | No | Cargo path dependency of the add-on | Game rules, simulation, AI, data. Testable without Godot |

All of these compile into **one native library** for your project; nothing is interpreted. The usual data flow:

```text
Godot calls a callback ──► adapter reads node state and input
                           │
                           ▼
                pure Rust decides (combat, economy, pathfinding)
                           │
                           ▼
adapter applies the result to nodes and emits signals ──► Godot renders it
```

Keep `Gd<...>` objects in adapters. Pass plain values (numbers, structs, vectors) into pure code, and apply what comes back.

**Native code needs a new process.** After a build, *Play* starts a game process that loads the new library. The editor itself keeps its loaded library until you restart it; the Rust dock tells you when to.

---

## 2. Your first script

1. Select a node, then **Attach Script → Language: Rust → Template: Godot Node Adapter**, and save the `.rs` file.
2. The template gives you a working script:

   ```rust
   // godot-rust-script
   // godot-rust-base: Node2D
   use godot::prelude::*;
   use godot::classes::Object;

   #[derive(Default, crate::RustScriptProperties)]
   pub struct Script {}

   #[crate::rust_script(fields)]
   impl Script {
       #[callback]
       fn ready(&mut self, _owner: &mut Gd<Object>) {
           godot_print!("Rust script ready");
       }
   }
   ```

3. Save it. The add-on builds in the background and shows errors in the **Rust** dock and beside the lines.
4. Press **Play**. Play builds first and refuses to start if the build fails.
5. After you change **properties, methods or signals**, restart the editor when the dock asks, so the Inspector and autocompletion see the new definitions.

What each part means:

| Line | Meaning |
| --- | --- |
| `// godot-rust-script` | Must be the first line, alone. Without it the file is pure Rust and cannot be attached. |
| `// godot-rust-base: Node2D` | The Godot class the script attaches to. The default is `Node`. |
| `pub struct Script` | One value per attached object holds that object's state. Two nodes with the same script get two independent `Script` values. |
| `#[derive(Default, crate::RustScriptProperties)]` | `Default` builds new instances; `RustScriptProperties` exposes `#[export]` fields to the Inspector. |
| `#[crate::rust_script(fields)]` | Generates everything Godot needs (methods, signals, properties) from the `impl` block. Add `tool` to run the script in the editor: `#[crate::rust_script(fields, tool)]`. |

Optional header lines:

```rust
// godot-rust-script
// godot-rust-class: Player            ← registers a global class name
// godot-rust-base: CharacterBody2D    ← native base class
// godot-rust-extends: res://base.rs   ← inherit another Rust script (instead of godot-rust-base)
```

---

## 3. Writing Godot-facing scripts

The rest of this section builds a small platformer piece by piece.

### 3.1 The player: properties, callbacks, methods, signals and constants

`examples/guide/player.rs.example`:

```rust
// godot-rust-script
// godot-rust-class: Player
// godot-rust-base: CharacterBody2D
use godot::classes::{CharacterBody2D, Input, Object};
use godot::prelude::*;

use crate::bridge::owner_as;

/// Platformer player: Inspector-tuned movement, a coin counter and a signal.
#[derive(crate::RustScriptProperties)]
pub struct Script {
    #[export(range = "0,1000,1", group = "Movement")]
    speed: f64,
    #[export(range = "-2000,0,1", group = "Movement")]
    jump_velocity: f64,
    #[export(range = "0,4000,1", group = "Movement")]
    gravity: f64,
    // Not exported: plain per-instance Rust state.
    coins: i64,
}

// Inspector defaults and "revert" values come from Default.
impl Default for Script {
    fn default() -> Self {
        Self { speed: 300.0, jump_velocity: -400.0, gravity: 980.0, coins: 0 }
    }
}

#[crate::rust_script(fields)]
impl Script {
    #[signal]
    fn coins_changed(total: i64) {}

    #[constant]
    const MAX_COINS: i64 = 999;

    /// Adds coins and notifies listeners. `amount` defaults to 1.
    #[func]
    fn add_coins(&mut self, #[owner] owner: &mut Gd<Object>, #[default(1)] amount: i64) -> i64 {
        self.coins = game_core::economy::add_clamped(self.coins, amount, Self::MAX_COINS);
        owner.emit_signal("coins_changed", &[self.coins.to_variant()]);
        self.coins
    }

    #[func]
    fn coins(&self) -> i64 {
        self.coins
    }

    #[callback]
    fn physics_process(&mut self, owner: &mut Gd<Object>, delta: f64) {
        let Some(mut body) = owner_as::<CharacterBody2D>(owner) else { return };
        let input = Input::singleton();
        let mut velocity = body.get_velocity();
        if !body.is_on_floor() {
            velocity.y += (self.gravity * delta) as f32;
        } else if input.is_action_just_pressed("ui_accept") {
            velocity.y = self.jump_velocity as f32;
        }
        velocity.x = input.get_axis("ui_left", "ui_right") * self.speed as f32;
        body.set_velocity(velocity);
        body.move_and_slide();
    }
}
```

**Exported properties.** `#[export]` puts a field in the Inspector. The options are `range = "min,max,step"`, `hint`, `hint_string`, `category`, `group` and `read_only`. Supported types include numbers, `bool`, `GString`, `StringName`, `NodePath`, vectors, colors, `Option<Gd<T>>` for nodes and resources, and typed `Array<...>`. Fields without `#[export]` are ordinary Rust state, invisible to Godot. Defaults and the Inspector's *revert* value come from your `Default` implementation.

**Callbacks.** Mark engine callbacks with `#[callback]` and use these exact signatures:

| Callback | Signature (after `&mut self`) | Base class |
| --- | --- | --- |
| `ready`, `enter_tree`, `exit_tree` | `owner: &mut Gd<Object>` | Node |
| `process`, `physics_process` | `owner: &mut Gd<Object>, delta: f64` | Node |
| `input`, `unhandled_input`, `unhandled_key_input` | `owner: &mut Gd<Object>, event: Gd<InputEvent>` | Node |
| `gui_input` | `owner: &mut Gd<Object>, event: Gd<InputEvent>` | Control |
| `notification` | `owner: &mut Gd<Object>, what: i32, reversed: bool` | any Object |
| `draw` | `owner` → `()` | CanvasItem |
| `get_minimum_size` / `has_point` | `owner` → `Vector2` / `owner, point: Vector2` → `bool` | Control |
| `integrate_forces_2d` / `integrate_forces_3d` | `owner, state: &mut Gd<PhysicsDirectBodyState2D/3D>` | RigidBody2D / RigidBody3D |
| `input_event_2d` | `owner, viewport: Gd<Viewport>, event: Gd<InputEvent>, shape: i32` | CollisionObject2D |
| `input_event_3d` | `owner, camera: Gd<Camera3D>, event: Gd<InputEvent>, position: Vector3, normal: Vector3, shape: i32` | CollisionObject3D |
| `get_configuration_warnings` | `owner` → `PackedStringArray` (tool scripts) | Node |
| `setup_local_to_scene` | `owner` → `()` | Resource |

The `owner` is the attached object as `Gd<Object>`. Use `crate::bridge::owner_as::<CharacterBody2D>(owner)` to get a typed handle; it returns `None` when the class does not match. Godot only calls the callbacks your script implements, so a script with only `ready` costs nothing per frame.

For other engine virtuals, use `#[virtual_method]` with the Godot name and a Variant-compatible signature, for example `#[virtual_method] fn _get_tooltip(&mut self, point: Vector2) -> GString`. The base class and signature are checked against the pinned engine.

**Methods.** `#[func]` makes a method callable from Godot: GDScript, `call()`, signal connections and animation tracks.
- `#[default(expr)]` gives trailing parameters defaults, so `player.add_coins()` adds 1.
- `#[owner] owner: &mut Gd<T>` injects the owner as a typed handle. It is not a Godot argument.
- A `#[func]` without `self` is a **static** function. Call it from GDScript with `load("res://player.rs").invoke_static("name", [args])`.
- Exported methods cannot be `async`, generic, `unsafe` or take `self` by value. Put such code in private helpers.

**Signals.** Declare them with an empty body: `#[signal] fn coins_changed(total: i64) {}`. Emit with `owner.emit_signal("coins_changed", &[value.to_variant()])`. From GDScript, connect with `player.connect("coins_changed", callable)`; the property form `player.coins_changed.connect(...)` does not work for Rust signals.

**Constants.** `#[constant] const MAX_COINS: i64 = 999;` is visible to Godot (`get_script_constant_map()`) and usable from Rust as `Self::MAX_COINS`.

### 3.2 The HUD: finding nodes and connecting signals in code

`examples/guide/hud.rs.example`:

```rust
// godot-rust-script
// godot-rust-base: Label
use godot::classes::{Label, Object};
use godot::prelude::*;

use crate::bridge::owner_as;

/// Shows the player's coins. Connects to the player's signal from code.
#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    /// Path to the player, set in the Inspector.
    #[export]
    player_path: NodePath,
}

#[crate::rust_script(fields)]
impl Script {
    #[callback]
    fn ready(&mut self, owner: &mut Gd<Object>) {
        let Some(label) = owner_as::<Label>(owner) else { return };
        let Some(mut player) = label.get_node_or_null(&self.player_path) else {
            godot_warn!("HUD: player_path does not point to a node");
            return;
        };
        let handler = Callable::from_object_method(&label, "on_coins_changed");
        player.connect("coins_changed", &handler);
        self.show(label, 0);
    }

    /// Signal handler: a #[func], so Godot can call it through a Callable.
    #[func]
    fn on_coins_changed(&mut self, #[owner] owner: &mut Gd<Label>, total: i64) {
        self.show(owner.clone(), total);
    }
}

impl Script {
    // Plain Rust helper: not visible to Godot.
    fn show(&self, mut label: Gd<Label>, total: i64) {
        label.set_text(&format!("Coins: {total}"));
    }
}
```

- `NodePath` exports let designers point at a node in the Inspector; `get_node_or_null` resolves it safely.
- `Callable::from_object_method(&object, "method")` targets a `#[func]`, so Godot can call it when the signal fires.
- Plain `impl Script` blocks (without the attribute) hold private helpers that Godot never sees.
- In the editor you can also connect signals from the **Node → Signals** dock. For a typed script, Godot appends a `#[crate::rust_handlers] impl Script { ... }` block with the handler; implement its body, and the next build wires it up.

### 3.3 Data assets: `Resource` scripts

`examples/guide/weapon_data.rs.example`:

```rust
// godot-rust-script
// godot-rust-class: WeaponData
// godot-rust-base: Resource
use godot::prelude::*;

/// A data asset: create it in the FileSystem, edit it in the Inspector, save as .tres.
#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export]
    display_name: GString,
    #[export(range = "0,500,1")]
    damage: i64,
    #[export(range = "0.05,5,0.05")]
    cooldown: f64,
}

#[crate::rust_script(fields)]
impl Script {
    /// Damage per second, computed by the engine-independent crate.
    #[func]
    fn dps(&self) -> f64 {
        game_core::combat::dps(self.damage, self.cooldown)
    }
}
```

With `godot-rust-base: Resource` (or `RefCounted`), the script becomes data rather than a node. Create one from the FileSystem dock, or from code:

```gdscript
var sword := Resource.new()
sword.set_script(load("res://weapon_data.rs"))
sword.set("damage", 25)
ResourceSaver.save(sword, "res://items/sword.tres")
print(sword.dps())
```

Properties, methods and signals work; frame callbacks need a Node base. **Rust dock → Tools → New Rust Resource / New Rust RefCounted** creates these templates.

### 3.4 Inheritance between Rust scripts

`examples/guide/base_actor.rs.example`:

```rust
// godot-rust-script
// godot-rust-class: BaseActor
// godot-rust-base: Node2D
use godot::classes::{Node, Object};
use godot::prelude::*;

use crate::bridge::owner_as;

/// Shared health logic. Other scripts extend this file.
#[derive(crate::RustScriptProperties)]
pub struct Script {
    #[export(range = "1,1000,1")]
    max_health: i64,
    health: i64,
}

impl Default for Script {
    fn default() -> Self {
        Self { max_health: 100, health: 100 }
    }
}

#[crate::rust_script(fields)]
impl Script {
    #[signal]
    fn died() {}

    #[callback]
    fn ready(&mut self, _owner: &mut Gd<Object>) {
        self.health = self.max_health;
    }

    #[func]
    fn take_damage(&mut self, #[owner] owner: &mut Gd<Object>, amount: i64) -> i64 {
        self.health = game_core::combat::apply_damage(self.health, amount);
        if self.health == 0 {
            owner.emit_signal("died", &[]);
            if let Some(mut node) = owner_as::<Node>(owner) {
                node.queue_free(); // never free the owner directly inside its own callback
            }
        }
        self.health
    }

    #[func]
    fn health(&self) -> i64 {
        self.health
    }
}
```

`examples/guide/enemy.rs.example`:

```rust
// godot-rust-script
// godot-rust-extends: res://base_actor.rs
use godot::classes::{Node2D, Object};
use godot::prelude::*;

use crate::bridge::owner_as;

/// Extends BaseActor: the base's `ready`, health and signal run first.
#[derive(crate::RustScriptProperties)]
pub struct Script {
    #[export(range = "0,500,1")]
    speed: f64,
}

impl Default for Script {
    fn default() -> Self {
        Self { speed: 80.0 }
    }
}

#[crate::rust_script(fields)]
impl Script {
    #[callback]
    fn process(&mut self, owner: &mut Gd<Object>, delta: f64) {
        if let Some(mut node) = owner_as::<Node2D>(owner) {
            let position = node.get_position();
            node.set_position(position + Vector2::LEFT * (self.speed * delta) as f32);
        }
    }
}
```

- `// godot-rust-extends: res://base_actor.rs` replaces `godot-rust-base`; the oldest ancestor supplies the native class.
- Each file has its own `Script`. Ancestor callbacks run first (`ready`, `enter_tree`), and `exit_tree` runs child-first. Child methods and properties win on name clashes.
- `base_actor.rs` calls `queue_free()`. **Never `free()` the owner, or replace its script, from inside its own callback**; queue it.

### 3.5 Constructors with arguments

```rust
#[constructor]
fn initialize(&mut self, #[default(7)] level: i64) -> Result<(), GString> {
    if level < 1 { return Err("level must be >= 1".into()); }
    self.level = level;
    Ok(())
}
```

Godot calls a no-argument constructor (defaults filled in) whenever the script attaches: in scenes, on duplication and through `set_script`. Stored properties are restored after it. To pass arguments, use the factory: `load("res://enemy.rs").instantiate([5])`, which returns `null` and logs the error when the constructor returns `Err`. Constructors set up state; they must not add the object to the tree or free it. Do that in `ready`.

---

## 4. Pure Rust: game rules outside the engine

Put rules that don't need the engine in a **library crate**. You get `cargo test`, fast iteration, and code that never touches a dangling node.

### 4.1 Create and connect a library

- **Rust dock → New Library** (or **Project → Tools → New Pure Rust Library...**) creates `my_crate/Cargo.toml`, `src/lib.rs` and `target/.gdignore`, connects the crate and builds.
- For a crate you created yourself, press **Rust dock → Sync Libraries**. It adds the path dependency to the project copy of `addons/rust_scripting/rust/Cargo.toml`, inside a marked section that the release packager strips:

  ```toml
  # BEGIN PROJECT RUST LIBRARIES
  game_core = { path = "../../../game_core" }
  # END PROJECT RUST LIBRARIES
  ```

  The path is relative to `addons/rust_scripting/rust/`.
- **Rust dock → Libraries** adds or removes a crate's own dependencies (`crate@version`, or `res://path` for local crates) and can remove a library. Removed libraries are archived beside the project.
- Single pure files: **Create... → Pure Rust Module...** in the FileSystem dock. A file only compiles once a crate's module tree declares it (`pub mod name;`).

### 4.2 The example crate

`examples/guide/game_core/Cargo.toml.example`:

```toml
[package]
name = "game_core"
version = "0.1.0"
edition = "2024"

[dependencies]
```

`examples/guide/game_core/src/lib.rs.example`:

```rust
//! Engine-independent game rules. No `godot` dependency: test with `cargo test`.
pub mod combat;
pub mod economy;
pub mod grid;
```

`examples/guide/game_core/src/combat.rs.example`:

```rust
/// Damage per second for a weapon. A non-positive cooldown deals no damage.
pub fn dps(damage: i64, cooldown: f64) -> f64 {
    if cooldown <= 0.0 { 0.0 } else { damage as f64 / cooldown }
}

/// Remaining health after a hit, never below zero. Negative damage is ignored.
pub fn apply_damage(health: i64, amount: i64) -> i64 {
    (health - amount.max(0)).max(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dps_handles_zero_cooldown() {
        assert_eq!(dps(10, 0.5), 20.0);
        assert_eq!(dps(10, 0.0), 0.0);
    }

    #[test]
    fn damage_clamps_at_zero() {
        assert_eq!(apply_damage(10, 3), 7);
        assert_eq!(apply_damage(10, 30), 0);
        assert_eq!(apply_damage(10, -5), 10);
    }
}
```

`examples/guide/game_core/src/economy.rs.example`:

```rust
/// Adds `amount` to `total`, clamped to `0..=max`.
pub fn add_clamped(total: i64, amount: i64, max: i64) -> i64 {
    total.saturating_add(amount).clamp(0, max)
}

#[cfg(test)]
mod tests {
    #[test]
    fn clamps() {
        assert_eq!(super::add_clamped(998, 5, 999), 999);
        assert_eq!(super::add_clamped(2, -5, 999), 0);
    }
}
```

`examples/guide/game_core/src/grid.rs.example`:

```rust
use std::collections::VecDeque;

/// A walkable grid. Plain data: safe to move to a worker thread.
#[derive(Clone, Debug)]
pub struct Grid {
    width: i32,
    height: i32,
    blocked: Vec<bool>,
}

impl Grid {
    pub fn open(width: i32, height: i32) -> Self {
        Self { width, height, blocked: vec![false; (width * height) as usize] }
    }

    pub fn block(&mut self, x: i32, y: i32) {
        if let Some(index) = self.index(x, y) {
            self.blocked[index] = true;
        }
    }

    fn index(&self, x: i32, y: i32) -> Option<usize> {
        (x >= 0 && y >= 0 && x < self.width && y < self.height).then(|| (y * self.width + x) as usize)
    }

    /// Breadth-first shortest path including both ends, or None if unreachable.
    pub fn shortest_path(&self, start: (i32, i32), goal: (i32, i32)) -> Option<Vec<(i32, i32)>> {
        let start_index = self.index(start.0, start.1)?;
        self.index(goal.0, goal.1)?;
        let mut previous = vec![usize::MAX; self.blocked.len()];
        let mut queue = VecDeque::from([start]);
        previous[start_index] = start_index;
        while let Some((x, y)) = queue.pop_front() {
            if (x, y) == goal {
                let mut path = vec![goal];
                let mut current = self.index(x, y)?;
                while current != start_index {
                    current = previous[current];
                    path.push((current as i32 % self.width, current as i32 / self.width));
                }
                path.reverse();
                return Some(path);
            }
            for (dx, dy) in [(1, 0), (-1, 0), (0, 1), (0, -1)] {
                let (nx, ny) = (x + dx, y + dy);
                if let Some(next) = self.index(nx, ny) {
                    if !self.blocked[next] && previous[next] == usize::MAX {
                        previous[next] = self.index(x, y)?;
                        queue.push_back((nx, ny));
                    }
                }
            }
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::Grid;

    #[test]
    fn finds_shortest_path_around_a_wall() {
        let mut grid = Grid::open(3, 3);
        grid.block(1, 0);
        grid.block(1, 1);
        let path = grid.shortest_path((0, 0), (2, 0)).unwrap();
        assert_eq!(path.first(), Some(&(0, 0)));
        assert_eq!(path.last(), Some(&(2, 0)));
        assert_eq!(path.len(), 7);
    }

    #[test]
    fn unreachable_goal_returns_none() {
        let mut grid = Grid::open(3, 1);
        grid.block(1, 0);
        assert!(grid.shortest_path((0, 0), (2, 0)).is_none());
    }
}
```

Adapters call it like any crate: `game_core::combat::dps(self.damage, self.cooldown)`. Test it on its own:

```bash
cargo test --manifest-path game_core/Cargo.toml
cargo tree --manifest-path addons/rust_scripting/rust/Cargo.toml -p godot_rust_scripting   # game_core must appear
```

Guidelines:
- The pure crate must **not** depend on `godot` or on the add-on. Only adapters depend on it.
- Keep its external dependencies (for example `rand` or `serde`) in **its own** `Cargo.toml`.
- Pure data structs (`Grid`) are `Send`, so they can go to worker threads (§6.1).

---

## 5. Basic utilities

| Utility | Where | What it does |
| --- | --- | --- |
| `crate::bridge::owner_as::<T>(owner)` | adapters | Checked cast of the owner to a typed handle (`Option<Gd<T>>`) |
| `godot_print!`, `godot_warn!`, `godot_error!` | godot crate | Log to Godot's Output panel and debugger |
| `Input::singleton()` | godot crate | `is_action_pressed`, `get_axis`, `get_vector` for actions defined in **Project Settings → Input Map** |
| `Gd::instance_id()` / `Gd::<T>::try_from_instance_id(id)` | godot crate | Hold a weak reference across frames or futures, and check it is still alive |
| `node.get_node_or_null(&path)`, `node.get_node_as::<T>(&path)` | godot crate | Find nodes. `get_node_as` panics if the node is missing, so prefer `_or_null` with user-set paths |
| `Callable::from_object_method(&obj, "method")` | godot crate | Connect signals or defer calls to a `#[func]` |
| `node.call_deferred("method", &[...])` | godot crate | Run something after the current callback (safe re-entry) |
| `crate::language_support::global_constant("NAME")` | adapters | Read engine/global constants |
| **Build Rust** / **Play** | Rust dock / editor | Build project scripts; Play builds first and blocks on errors |
| **Build Editor** + restart | Rust dock | Rebuild the editor's own copy; needed after changing properties, methods or signals |
| **Rollback Rust** | Rust dock → Tools | Restore the previous library if a build misbehaves |
| **Format Rust** | Rust dock → Tools | `rustfmt` on the open buffer (undoable before saving) |
| **Docs at Caret / Find References / Rename Symbol / Quick Fix** | Rust dock → Tools | rust-analyzer actions with preview and grouped undo |
| Autocomplete | Script Editor | After `.` and `::`, or **Ctrl+Space**. Marked scripts get crate-aware results after their first build |

---

## 6. Advanced utilities

### 6.1 Worker threads (`crate::tasks`)

Heavy CPU work (pathfinding, procedural generation, AI planning) can run on Godot's `WorkerThreadPool`:

`examples/guide/pathfinder.rs.example`:

```rust
// godot-rust-script
// godot-rust-base: Node
use godot::classes::Object;
use godot::prelude::*;

use crate::tasks::{self, OwnerTask};

/// Runs a pathfinding search on Godot's WorkerThreadPool and applies the result on the main thread.
#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    pending: Option<OwnerTask<Option<Vec<(i32, i32)>>>>,
    last_path_len: i64,
}

#[crate::rust_script(fields)]
impl Script {
    #[signal]
    fn path_found(length: i64) {}

    /// Starts a search on a size x size grid. Returns false if a search is already running.
    #[func]
    fn request_path(&mut self, #[owner] owner: &mut Gd<Object>, size: i64) -> bool {
        if self.pending.is_some() {
            return false;
        }
        let size = size.clamp(2, 512) as i32;
        // Only owned, Send data goes to the worker: no Gd, no scene access.
        let grid = game_core::grid::Grid::open(size, size);
        match tasks::spawn_for(owner, move |cancel| {
            if cancel.is_cancelled() {
                return None;
            }
            grid.shortest_path((0, 0), (size - 1, size - 1))
        }) {
            Ok(task) => {
                self.pending = Some(task);
                true
            }
            Err(error) => {
                godot_error!("Could not start pathfinding: {error:?}");
                false
            }
        }
    }

    #[func]
    fn last_path_len(&self) -> i64 {
        self.last_path_len
    }

    #[callback]
    fn process(&mut self, _owner: &mut Gd<Object>, _delta: f64) {
        let Some(task) = self.pending.as_mut() else { return };
        match task.try_take() {
            Ok(None) => {} // still running
            Ok(Some((mut owner, path))) => {
                self.pending = None;
                self.last_path_len = path.map_or(-1, |p| p.len() as i64);
                owner.emit_signal("path_found", &[self.last_path_len.to_variant()]);
            }
            Err(error) => {
                self.pending = None;
                godot_error!("Pathfinding failed: {error:?}");
            }
        }
    }
}
```

| API | Use |
| --- | --- |
| `tasks::spawn(\|\| value)` → `PoolTask<T>` | One owned computation |
| `tasks::spawn_cancellable(\|token\| value)` | Long loops that check `token.is_cancelled()` |
| `tasks::parallel_map(items, workers, f)` → `ParallelMap<T>` | Map a list in parallel, keeping input order (`workers = 0` picks automatically) |
| `tasks::spawn_for(owner, \|token\| value)` → `OwnerTask<T>` | Bound to this object. `try_take` yields `(owner, value)` only if the object still exists with the same script |
| `.try_take()` | **Main thread only**: `Ok(None)` while running, `Ok(Some(..))` once, then `AlreadyTaken`. Errors report panics, cancellation, or the owner being gone |
| `.cancel()`, dropping the handle | Non-blocking cancellation |

Rules: closures and results must be `Send + 'static`. Never move a `Gd`, a script, or anything that wraps an engine object into a worker; the compiler rejects a direct `Gd` capture. Keep work finite: shutdown waits for running jobs. See [examples/worker.rs.example](../examples/worker.rs.example) for a `parallel_map` benchmark.

### 6.2 Async code on the main thread (`crate::async_scope`)

`examples/guide/spawner.rs.example`:

```rust
// godot-rust-script
// godot-rust-base: Node2D
use godot::classes::{Node2D, Object, PackedScene};
use godot::prelude::*;

use crate::async_scope::AsyncScope;
use crate::bridge::owner_as;

/// Spawns `enemy_scene` every `interval` seconds, using an async loop owned by the script.
#[derive(crate::RustScriptProperties)]
pub struct Script {
    #[export]
    enemy_scene: Option<Gd<PackedScene>>,
    #[export(range = "0.05,10,0.05")]
    interval: f64,
    #[export(range = "1,100,1")]
    max_alive: i64,
    // Futures spawned here are cancelled when the script is freed.
    scope: AsyncScope,
}

impl Default for Script {
    fn default() -> Self {
        Self { enemy_scene: None, interval: 1.0, max_alive: 10, scope: AsyncScope::default() }
    }
}

#[crate::rust_script(fields)]
impl Script {
    #[callback]
    fn ready(&mut self, owner: &mut Gd<Object>) {
        let Some(spawner) = owner_as::<Node2D>(owner) else { return };
        let Some(scene) = self.enemy_scene.clone() else {
            godot_warn!("Spawner: assign enemy_scene in the Inspector");
            return;
        };
        let (interval, max_alive) = (self.interval, self.max_alive);
        // Capture the owner's instance ID, not a strong reference.
        let id = spawner.instance_id();
        let started = self.scope.spawn(async move {
            loop {
                let Ok(spawner) = Gd::<Node2D>::try_from_instance_id(id) else { return };
                if !spawner.is_inside_tree() {
                    return;
                }
                let mut tree = spawner.get_tree();
                let timer = tree.create_timer(interval);
                drop(spawner);
                timer.signals().timeout().to_future().await;
                let Ok(mut spawner) = Gd::<Node2D>::try_from_instance_id(id) else { return };
                if spawner.get_child_count() as i64 >= max_alive {
                    continue;
                }
                if let Some(enemy) = scene.instantiate() {
                    spawner.add_child(&enemy);
                }
            }
        });
        if let Err(error) = started {
            godot_error!("Spawner could not start: {error:?}");
        }
    }

    #[callback]
    fn exit_tree(&mut self, _owner: &mut Gd<Object>) {
        self.scope.cancel_all();
    }
}
```

- `AsyncScope` (a field in your script) runs futures on Godot's main-thread executor; no external runtime is needed.
- Dropping the script cancels its futures, and `scope.cancel_all()` cancels them early. `scope.reap()` clears finished entries.
- Await signals with `object.signals().signal_name().to_future().await`, timers with `tree.create_timer(s)`, and arbitrary `Signal`s with `crate::async_scope::wait_signal(signal)`. That one resolves on the main thread even if emitted from a worker, and reports `ProviderFreed` if the emitter dies.
- Capture **instance IDs** and re-check them after each `await`. Holding a strong reference to your own owner inside a future can create a reference cycle.

### 6.3 Many entities and parallel frame callbacks

- **Batched callbacks (experimental):** set `rust_scripting/batch_callbacks = true` in Project Settings. One native manager then runs every Rust `process`/`physics_process` in priority and tree order. Measure first: in the current benchmarks, plain per-node dispatch is faster for empty workloads. After changing a node's priority at runtime, call `get_tree().root.get_node("RustBatchRuntime").refresh_schedule()`.
- **Parallel thread groups:** a script can return `Arc<dyn crate::parallel::ParallelScript>` from `parallel_callbacks` to run `process`/`physics_process` on Godot sub-thread groups. The endpoint gets `&self` plus a `Context`. Shared state uses atomics or locks, and changes reach the main thread only through `Context::post_meta`/`post_call` with owned scalar values. See [native endpoints](NATIVE_ENDPOINTS.md#parallel-scenetree-callbacks).

### 6.4 Native endpoints (engine-level extensions)

For systems that plug into Godot's servers:

| Need | API | Doc |
| --- | --- | --- |
| Custom physics queries (raycasts, shape casts) | `RustPhysicsSpace2D/3D` + `native_spaces::Space2D/Space3D` | [Physics spaces](NATIVE_ENDPOINTS.md#physics-spaces) |
| A full physics server written in Rust | `RustPhysicsServer2D/3D` + `ServerQueries2D/3D` (`body_test_motion`, contact buffers) | [Physics servers](NATIVE_ENDPOINTS.md#physics-servers) |
| Procedural audio, custom bus effects | `native_audio::stream_resource`, `effect_resource` (`Playback`, `Effect`) | [Audio](NATIVE_ENDPOINTS.md#audio) |
| Recording gameplay (Movie Maker) | `movie_writer` + `native_movie::Writer` | [Movie Maker](NATIVE_ENDPOINTS.md#movie-maker-recording) |
| Saving graphs with cycles | explicit `.rustgraph` resources | [Cyclic graphs](NATIVE_ENDPOINTS.md#explicit-cyclic-resource-graphs) |

These endpoints run on engine threads: their state must be `Send + Sync`, with no `Gd` handles and no main-thread `Rc`.

### 6.5 Script-level contracts you may need

| Hook / API | Purpose | Doc |
| --- | --- | --- |
| `reentrant_property_snapshot()` | Let a synchronous signal handler read your properties while your callback runs | [Runtime safety](SAFETY_WORKERS_CALLBACKS.md) |
| `property_info`, `dynamic_properties`, `validate_property` | Runtime-shaped Inspector fields, custom hints | [Inspector/debugger](INSPECTOR_DEBUGGER.md) |
| `rpc_config()` | Multiplayer RPC configuration for script methods | [Portable contracts](PORTABLE_PLUGIN.md#multiplayer-evidence) |
| `crate::profiling::native_call("name", \|\| ...)` | Show a native call boundary in Godot's profiler | [Language support](LANGUAGE_EDITOR_SUPPORT.md#language-lifecycle-services) |

---

## 7. Saving, loading and exporting

- **Resources and scenes.** Rust-scripted objects round-trip through `.tres/.res/.tscn/.scn`, including typed arrays, nested containers and shared resources.
- **UIDs.** Each attached script gets an `.rs.uid` file; commit it with the source. Rename and move scripts from Godot's FileSystem dock so scene references are updated.
- **Game saves.** Keep the save format in your pure crate, as plain structs you serialize yourself. Write the file with Godot's `FileAccess` from an adapter, or with `std::fs` under `user://` (resolved with `ProjectSettings.globalize_path`).
- **Cyclic resource graphs:** Godot 4.7.2 silently drops back-references when saving cycles. Store IDs and edges and rebuild the links on load, or use the explicit `.rustgraph` workflow.
- **Exporting.** First create a normal platform preset (for example "Windows Desktop"). Then add a **Rust (transactional)** preset that points to it, or use **Rust → Tools → Export Rust bundle**. Both build the target library first and publish only when the build succeeds. CLI: `python3 addons/rust_scripting/tools/export_game.py --godot ... --project . --os windows --arch x86_64 --preset "Windows Desktop" --output build/game.zip --bundle`. Pure crates compile into the library; their source is not shipped. See [exporting](EXPORTING.md).

---

## 8. Debugging and iteration

- **Breakpoints.** In debug builds, Godot breakpoints and stepping work on Rust callback and method lines. The debugger shows the callback's arguments and the exported fields. To capture specific locals, add `crate::rust_breakpoint!(self; my_local)`.
- **Native debugger dock.** Gives full Rust stacks and locals through GDB on Linux or LLDB (CodeLLDB) on Windows/macOS. See [iteration and debugging](ITERATION_AND_DEBUGGING.md) for setup.
- **Profiler.** Godot's script profiler shows call counts and time per Rust callback.
- **Panics.** A panic in a callback is caught, reported, and the script keeps running. Fields it already changed are not rolled back. Keep `panic = "unwind"` (the default); `panic = "abort"` is rejected.
- **When something doesn't show up:**
  - Restart the editor after changing exported properties, methods or signals.
  - Start a new Play after changing native code.
  - Use **Rollback Rust** if a new build crashes.
  - [Troubleshooting](TROUBLESHOOTING.md) covers build, network and missing-language errors.

---

## 9. Rules that keep a Rust game safe

1. **Scene objects live on the main thread.** Workers receive owned data only; apply results in `process` or `ready`.
2. **Queue, don't free.** Use `queue_free()` / `call_deferred` instead of freeing or swapping your own owner during a callback.
3. **Re-entry is deferred.** If a signal you emit calls back into the same script, tree, input and notification events are queued (up to 128) and run after your callback returns. A direct synchronous call to one of your `#[func]`s during your callback is rejected. Prefer `call_deferred` for that.
4. **Validate handles across time.** Store `InstanceId`, then use `try_from_instance_id` after `await` or across frames.
5. **Keep `Default` cheap and pure.** It runs for the Inspector, for revert, for static calls and for every attachment.
6. **No `cfg`-dependent exported items.** Branch inside method bodies or in pure crates instead.
7. **Known engine-side limits** (declared and documented):
   - Native default-argument metadata and `Class.static_method()` syntax are not available on official Godot. Use `instantiate([...])` and `invoke_static(...)`.
   - Background (off-main-thread) creation of Rust-scripted objects is not supported.
   - TextServer glyph-buffer callbacks cannot be written in Rust.
   - Unrestricted synchronous re-entrancy is not supported.
   - `EditorVCSInterface._get_line_diff` has no engine caller.

   See the [contract matrix](SCRIPT_CONTRACT_MATRIX.md).

---

## 10. Recommended project layout

```text
my_game/
├── project.godot
├── addons/rust_scripting/          ← the add-on (never edit src/bridge/scripts/, it is generated)
├── game_core/                      ← pure Rust crate: rules, data, simulation (cargo test)
│   ├── Cargo.toml
│   ├── src/lib.rs, combat.rs, grid.rs, ...
│   └── target/.gdignore            ← keeps build output out of Godot's FileSystem
├── actors/
│   ├── player.tscn + player.rs (+ player.rs.uid)
│   └── enemy.tscn  + enemy.rs, base_actor.rs
├── ui/hud.tscn + hud.rs
└── items/weapon_data.rs, sword.tres, axe.tres
```

- One adapter per scene role; the logic lives in `game_core`.
- Commit `.rs`, `.rs.uid`, `Cargo.toml` and `Cargo.lock`. Ignore `target/` and `addons/rust_scripting/rust/{target,staged,export}/`.

---

## 11. Reference

**This add-on**
- [README: install and prerequisites](../README.md) · [Typed authoring API](AUTHORING_API.md) · [Rust file types and crates](RUST_FILE_TYPES.md)
- [Complete language/editor reference](LANGUAGE_EDITOR_SUPPORT.md) · [Runtime safety, workers, class callbacks](SAFETY_WORKERS_CALLBACKS.md)
- [Native endpoints](NATIVE_ENDPOINTS.md) · [Persistence and loading](PERSISTENCE_AND_LOADING.md) · [Exporting](EXPORTING.md)
- [Iteration and debugging](ITERATION_AND_DEBUGGING.md) · [Editor actions](EDITOR_ACTIONS.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Contract matrix](SCRIPT_CONTRACT_MATRIX.md)

**godot-rust (the `godot` crate 0.5.5)**
- [API documentation on docs.rs](https://docs.rs/godot/0.5.5/godot/), including [`Gd`](https://docs.rs/godot/0.5.5/godot/obj/struct.Gd.html) and [`classes`](https://docs.rs/godot/0.5.5/godot/classes/index.html)
- [The godot-rust book](https://godot-rust.github.io/book/): concepts, objects, signals, threads

**Godot 4.7**
- [Class reference](https://docs.godotengine.org/en/4.7/classes/index.html): [Node](https://docs.godotengine.org/en/4.7/classes/class_node.html), [CharacterBody2D](https://docs.godotengine.org/en/4.7/classes/class_characterbody2d.html), [Input](https://docs.godotengine.org/en/4.7/classes/class_input.html), [Resource](https://docs.godotengine.org/en/4.7/classes/class_resource.html), [WorkerThreadPool](https://docs.godotengine.org/en/4.7/classes/class_workerthreadpool.html)
- [Signals](https://docs.godotengine.org/en/4.7/getting_started/step_by_step/signals.html) · [Thread-safe APIs](https://docs.godotengine.org/en/4.7/tutorials/performance/thread_safe_apis.html) · [Exporting](https://docs.godotengine.org/en/4.7/tutorials/export/index.html)

**Rust**
- [The Rust Book](https://doc.rust-lang.org/book/) · [Cargo Book](https://doc.rust-lang.org/cargo/) ([path dependencies](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#specifying-path-dependencies), [testing](https://doc.rust-lang.org/cargo/commands/cargo-test.html))
- [rust-analyzer manual](https://rust-analyzer.github.io/book/) · [rustfmt](https://github.com/rust-lang/rustfmt)
