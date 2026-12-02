#!/usr/bin/env python3
"""Verify the title supplied by Rust to the stock OpenXR binding editor."""
import argparse
from pathlib import Path

from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
// godot-rust-base: OpenXRActionBindingModifier
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _get_description(&self) -> GString {
        godot_print!("OPENXR_NATIVE_DESCRIBED");
        "Rust XR proof modifier".into()
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin

func _enter_tree():
    probe.call_deferred()

func probe():
    for step in 12:
        await get_tree().process_frame
    var modifier = load("res://xr_modifier.rs").instantiate([])
    var editor = ClassDB.instantiate("OpenXRBindingModifierEditor")
    if modifier == null or editor == null:
        push_error("Native OpenXR binding editor or Rust modifier is missing")
        get_tree().quit(1)
        return
    get_tree().root.add_child(editor)
    editor.setup(OpenXRActionMap.new(), modifier)
    var correct = editor.get_binding_modifier() == modifier and         editor.find_children("*", "Label", true, false).any(func(label): return label.text == "Rust XR proof modifier")
    editor.free()
    if correct:
        print("OPENXR_NATIVE_TITLE")
    get_tree().quit(0 if correct else 1)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    fixture.write('xr_modifier.rs', SOURCE)
    fixture.build()
    fixture.editor_probe(EDITOR)
    output = fixture.run('openxr-editor', [fixture.godot,'--headless','--editor','--path',str(fixture.project)], timeout=50)
    calls = output.splitlines().count('OPENXR_NATIVE_DESCRIBED')
    if calls < 1 or 'OPENXR_NATIVE_TITLE' not in output or any(
            line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-5000:])
    checks = ['native-openxr-editor-consumes-rust-modifier-title']
    write_json(fixture.root/'result.json', {'status':'pass', 'provenance':fixture.provenance, 'checks':checks,
        'contract_assertions':[{'id':'OpenXRBindingModifier._get_description','status':'pass','delivery':'engine',
                                'checks':checks,'observed_calls':calls}]})
    print('Native OpenXR editor consumed the Rust binding modifier title')


if __name__ == '__main__':
    main()
