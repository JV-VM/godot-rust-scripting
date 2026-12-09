#!/usr/bin/env python3
"""Observe Rust script/language virtuals in native editor workflows."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import re

from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
// godot-rust-base: Node
// godot-rust-class: RustEditorContract
use godot::prelude::*;

#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] authored_value: i64,
}

#[crate::rust_script(fields)]
impl Script {
    /// Contract method documentation.
    #[func]
    fn compute_value(&self) -> GString {
        // Native code editor comment.
        if self.authored_value > 0 { return "rust text".into(); }
        "fallback".into()
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin

func _enter_tree():
    run.call_deferred()

func nodes(node):
    var result = [node]
    for child in node.get_children(true):
        result.append_array(nodes(child))
    return result

func require(condition, context):
    if condition:
        return true
    push_error(context)
    get_tree().quit(1)
    return false

func click_menu(tree_root, label):
    for node in nodes(tree_root):
        if node is PopupMenu:
            for idx in node.item_count:
                if node.get_item_text(idx) == label:
                    node.id_pressed.emit(node.get_item_id(idx))
                    return true
    return false

func frames(count):
    for frame in count:
        await get_tree().process_frame

func run():
    await frames(20)
    var editor = EditorInterface.get_script_editor()
    var source = load("res://author.rs")
    EditorInterface.edit_script(source)
    await frames(20)
    var script_editor = editor.get_current_editor()
    if not require(script_editor != null, "Native editor did not open authored Rust"):
        return
    var code: CodeEdit = script_editor.get_base_editor()
    var original = code.text
    if not require(original.contains("fn compute_value") and original == source.source_code, "Rust text missing"):
        return
    var checks = {}
    var comment_line = -1
    var branch_line = -1
    var definition_line = -1
    for line in code.get_line_count():
        if code.get_line(line).contains("Native code editor comment"):
            comment_line = line
        if code.get_line(line).contains('return "rust text"'):
            branch_line = line
        if code.get_line(line).contains("fn compute_value"):
            definition_line = line
    if not require(comment_line >= 0 and branch_line >= 0 and definition_line >= 0, "Malformed source fixture"):
        return
    var branch = code.get_line(branch_line)
    checks["native-comment-region"] = code.is_in_comment(comment_line, 15) >= 0
    checks["native-string-region"] = code.is_in_string(branch_line, branch.find("rust text")) >= 0
    var classes = ProjectSettings.get_global_class_list()
    checks["native-global-class-registration"] = classes.any(func(entry): return entry.class == "RustEditorContract" and entry.base == "Node" and entry.path == "res://author.rs")
    var rust_language
    for idx in Engine.get_script_language_count():
        var candidate = Engine.get_script_language(idx)
        if candidate.is_class("RustScriptLanguage"):
            rust_language = candidate
    if not require(rust_language != null, "Rust language registration missing"):
        return
    add_autoload_singleton("RustNativeContractGlobal", "res://shared_global.tscn")
    await frames(25)
    var registered = rust_language.get_global_constant("RustNativeContractGlobal")
    checks["editor-autoload-is-native-object"] = registered is Node and registered.name == "RustNativeContractGlobal"
    remove_autoload_singleton("RustNativeContractGlobal")
    await frames(25)
    checks["editor-autoload-is-removed"] = rust_language.get_global_constant("RustNativeContractGlobal") == null
    var created_editor = false
    if click_menu(editor, "New Script..."):
        await frames(4)
        for candidate in nodes(editor):
            if candidate.get_class() != "ScriptCreateDialog" or not candidate.visible:
                continue
            var language_control: OptionButton
            for item in nodes(candidate):
                if item is OptionButton:
                    for idx in item.item_count:
                        if item.get_item_text(idx) == "Rust":
                            language_control = item
                            item.select(idx)
                            item.item_selected.emit(idx)
                            break
                if language_control != null:
                    break
            if not require(language_control != null, "No Rust language in the native creation dialog"):
                return
            await frames(4)
            var path: LineEdit
            var has_template = false
            for item in nodes(candidate):
                if item is LineEdit and item.text.ends_with(".rs"):
                    path = item
                if item is OptionButton:
                    for idx in item.item_count:
                        if item.get_item_text(idx).contains("Godot Node Adapter"):
                            has_template = true
            if not require(path != null, "Native create dialog failed to choose the Rust suffix"):
                return
            checks["native-rust-file-extension"] = path.text.ends_with(".rs")
            checks["native-template-visible"] = has_template
            path.text = "res://new_adapter.txt"
            path.text_changed.emit(path.text)
            await frames(4)
            checks["native-script-path-validation"] = candidate.get_ok_button().disabled
            path.text = "res://new_adapter.rs"
            path.text_changed.emit(path.text)
            await frames(4)
            var enabled = not candidate.get_ok_button().disabled
            checks["native-script-path-validation"] = checks["native-script-path-validation"] and enabled
            if not require(enabled, "Editor rejected a valid Rust filename"):
                return
            candidate.get_ok_button().pressed.emit()
            await frames(12)
            var generated = FileAccess.get_file_as_string("res://new_adapter.rs")
            checks["native-template-saves-rust"] = generated.contains("// godot-rust-script") and generated.contains("// godot-rust-base: Node")
            created_editor = true
            break
    if not require(created_editor, "Native ScriptCreateDialog did not run"):
        return

    EditorInterface.edit_script(source)
    await frames(8)
    code = editor.get_current_editor().get_base_editor()
    code.text = original + "\nfn call_site() { comput }"
    code.set_caret_line(code.get_line_count() - 1)
    code.set_caret_column(code.get_line(code.get_caret_line()).find("comput") + 6)
    code.request_code_completion(true)
    await frames(12)
    checks["native-completion-offers-authored-name"] = code.get_code_completion_options().any(func(item): return str(item.display_text).begins_with("compute_value"))
    code.text = original
    code.set_caret_line(code.get_line_count() - 1)
    code.set_caret_column(code.get_line(code.get_caret_line()).length())
    code.insert_text_at_caret("\nfn invalid_syntax( {\n")
    await get_tree().create_timer(2.0).timeout
    var diagnostic = false
    for item in nodes(editor.get_current_editor()):
        if item is Label or item is RichTextLabel:
            var message = str(item.text).to_lower()
            if item.visible and ("error at" in message and ("expected" in message or "delimiter" in message or "cannot parse" in message or "unexpected" in message or "unclosed" in message)):
                diagnostic = true
    var marked = false
    for line in range(code.get_line_count() - 3, code.get_line_count()):
        if line >= 0 and code.get_line_background_color(line).a > 0.0:
            marked = true
    checks["native-validation-shows-rust-diagnostic"] = diagnostic and marked
    code.text = original
    code.text_changed.emit()
    await get_tree().create_timer(2.0).timeout
    code.set_caret_line(code.get_line_count() - 1)
    code.set_caret_column(code.get_line(code.get_caret_line()).length())
    code.insert_text_at_caret("\n// Native export metadata refresh probe.\n")
    await get_tree().create_timer(2.0).timeout
    checks["native-buffer-update-refreshes-script"] = source.source_code.contains("Native export metadata refresh probe")
    code.text = original
    code.text_changed.emit()
    await frames(6)
    editor.get_current_editor().go_to_method.emit(source, "compute_value")
    await frames(5)
    checks["native-editor-jumps-to-method"] = code.get_caret_line() == definition_line
    var runner = load("res://run_in_editor.rs")
    EditorInterface.edit_script(runner)
    await frames(6)
    if click_menu(editor, "Run"):
        await frames(10)
        checks["native-editor-script-run"] = Engine.get_meta("rust_native_editor_script", 0) == 73
    print("LANG_EDITOR_PROBE " + JSON.stringify(checks))
    get_tree().quit(0)
'''

LANGUAGE_HOOK_CHECKS = {
    'get_type': 'native-global-class-registration',
    'get_extension': 'native-rust-file-extension',
    'get_recognized_extensions': 'native-script-path-validation',
    'validate_path': 'native-script-path-validation',
    'get_built_in_templates': 'native-template-visible',
    'is_using_templates': 'native-template-visible',
    'make_template': 'native-template-saves-rust',
    'get_global_class_name': 'native-global-class-registration',
    'handles_global_class_type': 'native-global-class-registration',
    'get_comment_delimiters': 'native-comment-region',
    'get_string_delimiters': 'native-string-region',
    'complete_code': 'native-completion-offers-authored-name',
    'validate': 'native-validation-shows-rust-diagnostic',
    'add_named_global_constant': 'editor-autoload-is-native-object',
    'remove_named_global_constant': 'editor-autoload-is-removed',
}
SCRIPT_HOOK_CHECKS = {
    'get_language': 'native-comment-region',
    'get_member_line': 'native-editor-jumps-to-method',
    'update_exports': 'native-buffer-update-refreshes-script',
    'is_valid': 'native-editor-script-run',
}

EDITOR_SCRIPT = r'''// godot-rust-script
// godot-rust-base: EditorScript
use godot::prelude::*;

#[derive(Default)]
pub struct Script;

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _run(&mut self) {
        godot::classes::Engine::singleton().set_meta("rust_native_editor_script", &73_i64.to_variant());
    }
}
'''


def instrument(fixture, relative, implementation, hooks):
    """Add entry-only observations in the disposable copy while retaining a diff."""
    source = fixture.addon/'rust/src'/relative
    original = source.read_text(encoding='utf-8')
    before, after = original.split(implementation, 1)
    for hook in hooks:
        after, count = re.subn(rf'(?m)^(    (?:unsafe )?fn {hook}\([^{{]*\{{\n)',
                               rf'\1        eprintln!("EDITOR_NATIVE {relative} {hook}");\n', after, count=1)
        if count != 1:
            raise RuntimeError(f'Callback {hook} missing in {relative}')
    changed = before + implementation + after
    source.write_text(changed, encoding='utf-8')
    patch = ''.join(difflib.unified_diff(original.splitlines(True), changed.splitlines(True),
                                         'archive/'+relative, 'fixture/'+relative))
    (fixture.root/(relative+'.patch')).write_text(patch, encoding='utf-8')
    return hashlib.sha256(patch.encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    fixture.write('author.rs', SOURCE)
    fixture.write('run_in_editor.rs', EDITOR_SCRIPT)
    fixture.write('shared_global.tscn', '[gd_scene format=3]\n[node name="Shared" type="Node"]\n')
    patches = {
        'lib.rs': instrument(fixture, 'lib.rs', 'impl IScriptLanguageExtension for RustScriptLanguage {', LANGUAGE_HOOK_CHECKS),
        'script.rs': instrument(fixture, 'script.rs', 'impl IScriptExtension for RustScript {', SCRIPT_HOOK_CHECKS),
    }
    fixture.build()
    fixture.editor_probe(EDITOR)
    config = fixture.project/'project.godot'
    config.write_text(config.read_text(encoding='utf-8').replace('"res://addons/rust_scripting/plugin.cfg", ', ''), encoding='utf-8')
    output = fixture.run('editor', [fixture.godot, '--headless', '--language', 'en', '--editor',
                                   '--path', str(fixture.project)], timeout=120)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-7000:])
    checks = json.loads(next(line.removeprefix('LANG_EDITOR_PROBE ') for line in output.splitlines()
                           if line.startswith('LANG_EDITOR_PROBE ')))
    assertions = []
    failures = {}
    for section, file, mapping in [('ScriptLanguageExtension', 'lib.rs', LANGUAGE_HOOK_CHECKS),
                                   ('ScriptExtension', 'script.rs', SCRIPT_HOOK_CHECKS)]:
        for hook, check in mapping.items():
            calls = output.splitlines().count(f'EDITOR_NATIVE {file} {hook}')
            identity = f'{section}._{hook}'
            if calls and checks.get(check):
                assertions.append({'id': identity, 'status': 'pass', 'delivery': 'engine',
                                   'checks': [check], 'observed_calls': calls})
            else:
                failures[identity] = {'calls': calls, 'check': check}
    if checks.get('native-editor-script-run'):
        assertions.append({'id': 'EditorScript._run', 'status': 'pass', 'delivery': 'engine',
                           'checks': ['native-editor-script-run']})
    if failures:
        raise RuntimeError(f'Native editor evidence missing: {failures}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': checks, 'contract_assertions': assertions, 'observation_patches': patches,
        'discovery_failures': failures})
    print(f'Native editor contracts observed: {len(assertions)}. Missing: {failures}')


if __name__ == '__main__':
    main()
