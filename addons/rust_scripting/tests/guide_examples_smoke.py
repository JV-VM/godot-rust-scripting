#!/usr/bin/env python3
"""Build every example of docs/GAME_DEVELOPMENT_GUIDE.md in a disposable project and run it in Godot.

Usage: GODOT_BIN=/path/to/godot python3 tests/guide_examples_smoke.py --output /new/external/dir
"""
import argparse
import sys
from pathlib import Path

from qualification_common import Fixture, write_json

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples' / 'guide'
SCRIPTS = ['player.rs', 'hud.rs', 'spawner.rs', 'weapon_data.rs', 'base_actor.rs', 'enemy.rs', 'pathfinder.rs']

PROBE = r'''extends SceneTree
var failed := false
var coin_events := 0
var died := false
var path_len := -2
func check(ok: bool, message: String) -> void:
	if not ok:
		failed = true
		push_error(message)
func _initialize() -> void:
	call_deferred("run")
func frames(count: int) -> void:
	for i in count:
		await process_frame
func run() -> void:
	var player := CharacterBody2D.new()
	player.name = "Player"
	player.set_script(load("res://player.rs"))
	root.add_child(player)
	player.connect("coins_changed", func(_total): coin_events += 1)
	check(player.get("speed") == 300.0, "player default speed")
	check(player.add_coins() == 1, "default argument")
	check(player.add_coins(5) == 6, "explicit argument")
	check(coin_events == 2, "coins_changed emitted twice")
	check(player.get_script().get_script_constant_map().get("MAX_COINS") == 999, "constant")
	var hud := Label.new()
	hud.set_script(load("res://hud.rs"))
	hud.set("player_path", NodePath("/root/Player"))
	root.add_child(hud)
	await frames(2)
	player.add_coins(1)
	check(hud.text == "Coins: 7", "hud follows signal: " + hud.text)
	var weapon := Resource.new()
	weapon.set_script(load("res://weapon_data.rs"))
	weapon.set("damage", 10)
	weapon.set("cooldown", 0.5)
	check(is_equal_approx(weapon.dps(), 20.0), "resource method uses pure crate")
	var enemy := Node2D.new()
	enemy.set_script(load("res://enemy.rs"))
	root.add_child(enemy)
	enemy.connect("died", func(): died = true)
	await frames(3)
	check(enemy.position.x < 0.0, "child process callback moves enemy")
	check(enemy.take_damage(30) == 70, "inherited method")
	enemy.take_damage(500)
	check(died, "inherited signal")
	await frames(2)
	check(not is_instance_valid(enemy), "queue_free after death")
	var finder := Node.new()
	finder.set_script(load("res://pathfinder.rs"))
	root.add_child(finder)
	finder.connect("path_found", func(length): path_len = length)
	check(finder.request_path(10), "worker request accepted")
	for i in 120:
		if path_len != -2:
			break
		await process_frame
	check(path_len == 19, "worker path delivered on main: " + str(path_len))
	var template := Node2D.new()
	var packed := PackedScene.new()
	packed.pack(template)
	template.free()
	var spawner := Node2D.new()
	spawner.set_script(load("res://spawner.rs"))
	spawner.set("enemy_scene", packed)
	spawner.set("interval", 0.05)
	spawner.set("max_alive", 3)
	root.add_child(spawner)
	await create_timer(1.0).timeout
	check(spawner.get_child_count() == 3, "async spawner capped: " + str(spawner.get_child_count()))
	if not failed:
		print("GUIDE_EXAMPLES_PASS")
	quit(1 if failed else 0)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    f = Fixture(parser.parse_args().output)
    for script in SCRIPTS:
        f.write(script, (EXAMPLES / (script + '.example')).read_text(encoding='utf-8'))
    for path in sorted((EXAMPLES / 'game_core').rglob('*.example')):
        relative = path.relative_to(EXAMPLES / 'game_core').as_posix().removesuffix('.example')
        f.write('game_core/' + relative, path.read_text(encoding='utf-8'))
    manifest = f.addon / 'rust/Cargo.toml'
    text = manifest.read_text(encoding='utf-8')
    manifest.write_text(text.replace('[dependencies]\n', '[dependencies]\ngame_core = { path = "../../../game_core" }\n', 1),
                        encoding='utf-8')
    f.run('pure-tests', ['cargo', 'test', '--offline', '--manifest-path', str(f.project / 'game_core/Cargo.toml')])
    f.build()
    f.write('probe.gd', PROBE)
    output = f.run('runtime', [f.godot, '--headless', '--path', str(f.project), '--script', 'res://probe.gd'], timeout=120)
    if 'GUIDE_EXAMPLES_PASS' not in output or 'ERROR:' in output:
        raise RuntimeError(output[-5000:])
    write_json(f.root / 'result.json', {'status': 'pass', 'provenance': f.provenance, 'examples': SCRIPTS + ['game_core']})
    print('Guide examples compile and run: PASS')


if __name__ == '__main__':
    main()
