#!/usr/bin/env python3
"""Exercise Rust virtuals inside VideoStreamPlayer and AnimationTree."""
import argparse
import json
from pathlib import Path

from qualification_common import Fixture, write_json


PLAYBACK = r'''// godot-rust-script
// godot-rust-base: VideoStreamPlayback
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] playing: bool,
    #[export] updates: PackedFloat64Array,
}

#[crate::rust_script(fields)]
impl Script {
    #[virtual_method]
    fn _play(&mut self) { self.playing = true; }

    #[virtual_method]
    fn _stop(&mut self) { self.playing = false; }

    #[virtual_method]
    fn _is_playing(&self) -> bool { self.playing }

    #[virtual_method]
    fn _get_playback_position(&self) -> f64 { self.updates.as_slice().iter().sum() }

    #[virtual_method]
    fn _update(&mut self, delta: f64) {
        self.updates.push(delta);
        if self.updates.len() == 3 { self.playing = false; }
    }
}
'''

STREAM = r'''// godot-rust-script
// godot-rust-base: VideoStream
use godot::classes::VideoStreamPlayback;
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] playback: Option<Gd<VideoStreamPlayback>>,
    #[export] calls: i64,
}

#[crate::rust_script(fields)]
impl Script {
    #[virtual_method]
    fn _instantiate_playback(&mut self) -> Option<Gd<VideoStreamPlayback>> {
        self.calls += 1;
        self.playback.clone()
    }
}
'''

ANIMATION = r'''// godot-rust-script
// godot-rust-base: AnimationNodeExtension
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] deltas: PackedFloat64Array,
}

#[crate::rust_script(fields)]
impl Script {
    #[virtual_method]
    fn _process_animation_node(&mut self, playback_info: PackedFloat64Array,
                               test_only: bool) -> PackedFloat32Array {
        if playback_info.len() == 8 && !test_only {
            self.deltas.push(playback_info.as_slice()[1]);
        }
        PackedFloat32Array::from(&[2.0, 0.25, 0.125, 0.0, 0.0, 0.0][..])
    }
}
'''

PROBE = r'''extends SceneTree

func require(condition, reason):
    if condition:
        return true
    push_error(reason)
    quit(1)
    return false

func _initialize():
    run.call_deferred()

func run():
    var playback = load("res://playback.rs").instantiate([])
    var stream = load("res://stream.rs").instantiate([])
    var animation = load("res://animation.rs").instantiate([])
    if not require(playback is VideoStreamPlayback and stream is VideoStream and animation is AnimationNodeExtension,
            "Missing one of the Rust media instances"):
        return
    stream.playback = playback
    var view = VideoStreamPlayer.new()
    root.add_child(view)
    view.stream = stream
    var finished = []
    view.finished.connect(func(): finished.append(true))
    view.play()
    for step in range(15):
        await process_frame
        if not finished.is_empty():
            break
    var deltas = playback.updates
    if not require(stream.calls == 1 and deltas.size() == 3 and deltas[0] == 0.0 and
            deltas[1] > 0.0 and deltas[2] > 0.0 and not view.is_playing() and
            is_equal_approx(view.stream_position, deltas[1] + deltas[2]) and finished == [true],
            "Native video did not drive returned playback to completion: " + str(deltas)):
        return
    view.free()

    var player = AnimationPlayer.new()
    player.name = "Player"
    var library = AnimationLibrary.new()
    library.add_animation(&"sample", Animation.new())
    player.add_animation_library(&"", library)
    root.add_child(player)
    var blend = AnimationNodeBlendTree.new()
    blend.add_node(&"rust", animation)
    blend.connect_node(&"output", 0, &"rust")
    var tree = AnimationTree.new()
    tree.anim_player = NodePath("../Player")
    tree.tree_root = blend
    tree.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
    root.add_child(tree)
    tree.active = true
    tree.advance(0.125)
    tree.advance(0.25)
    var seen = animation.deltas
    if not require(seen.size() >= 2 and seen[-2] == 0.125 and seen[-1] == 0.25,
            "AnimationTree did not deliver the two authored step sizes: " + str(seen)):
        return
    tree.free()
    player.free()
    print("MEDIA_PROBE " + JSON.stringify({"video-deltas": Array(deltas), "animation-deltas": Array(seen)}))
    quit(0)
'''

CHECKS = {
    'VideoStream._instantiate_playback': 'native-player-used-returned-playback',
    'VideoStreamPlayback._update': 'native-player-delta-position-and-finished',
    'AnimationNodeExtension._process_animation_node': 'manual-animation-tree-produced-typed-playback-info',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    for name, source in [('playback.rs', PLAYBACK), ('stream.rs', STREAM),
                         ('animation.rs', ANIMATION), ('probe.gd', PROBE)]:
        fixture.write(name, source)
    fixture.build()
    output = fixture.run('media', [fixture.godot, '--headless', '--fixed-fps', '60',
                                  '--path', str(fixture.project), '--script', 'res://probe.gd'], timeout=30)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    observations = json.loads(next(line.removeprefix('MEDIA_PROBE ') for line in output.splitlines()
                                   if line.startswith('MEDIA_PROBE ')))
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': list(CHECKS.values()), 'observations': observations,
        'contract_assertions': [{'id': contract, 'status': 'pass', 'delivery': 'engine', 'checks': [check]}
                                for contract, check in CHECKS.items()]})
    print('Native media contracts observed:', len(CHECKS))


if __name__ == '__main__':
    main()
