#!/usr/bin/env python3
"""Drive script navigation, creation, documentation and source reloading through Godot's editor."""
import argparse
import json
from pathlib import Path
import shutil
import sys

from native_language_editor_smoke import instrument
from qualification_common import ADDON, Fixture, write_json

sys.path.insert(0, str(ADDON/"tools"))
from qualification_display import virtual_display


SOURCE = r'''// godot-rust-script
// godot-rust-base: Node
// godot-rust-class: RustNavigationActor
use godot::prelude::*;

/// Overview for the unique Rust navigation contract.
#[derive(Default, crate::RustScriptProperties)]
pub struct Script {
    #[export] points: i64,
}

#[crate::rust_script(fields,tool)]
impl Script {
    /// Documentation for the unique Rust navigation contract.
    #[func]
    fn navigation_target(&self) -> i64 {
        let head = self.points;
        if head > 0 { return head; }
        13
    }
    #[func]
    fn call_navigation_target(&self) -> i64 {
        self.navigation_target()
    }
}
'''

EDITOR = r'''@tool
extends EditorPlugin

class DocumentationCategory extends RefCounted:
    func _get_property_list() -> Array[Dictionary]:
        return [
            {"name": "Rust source reference", "type": TYPE_NIL, "usage": PROPERTY_USAGE_CATEGORY,
             "hint_string": "res://source.rs"},
            {"name": "doc_proof_value", "type": TYPE_INT, "usage": PROPERTY_USAGE_EDITOR},
        ]

    func _get(property):
        if property == "doc_proof_value":
            return 22
        return null

var category: DocumentationCategory

func _enter_tree():
    run.call_deferred()

func frames(count):
    for frame in count:
        await get_tree().process_frame

func descendants(node):
    var all = [node]
    for child in node.get_children(true):
        all.append_array(descendants(child))
    return all

func menu(root, title):
    for candidate in descendants(root):
        if candidate is PopupMenu:
            for index in candidate.item_count:
                if candidate.get_item_text(index) == title:
                    return [candidate, index]
    return []

func tap(pair):
    if pair.is_empty():
        return false
    pair[0].id_pressed.emit(pair[0].get_item_id(pair[1]))
    return true

func choose_highlighter(root, title):
    var found = menu(root, "Syntax Highlighter")
    if found.is_empty():
        return false
    var popup = found[0].get_item_submenu_node(found[1])
    if popup == null:
        return false
    popup.about_to_popup.emit()
    return tap(menu(popup, title))

func edit_line(code, token):
    for index in code.get_line_count():
        if code.get_line(index).contains(token):
            return index
    return -1

func open_creation(root, node):
    var selection = EditorInterface.get_selection()
    selection.clear()
    selection.add_node(node)
    await frames(4)
    for child in descendants(root):
        if child is Button and child.tooltip_text.begins_with("Attach a new or existing script"):
            child.pressed.emit()
            break
    await frames(6)
    for child in descendants(root):
        if child.get_class() == "ScriptCreateDialog" and child.visible:
            for option in descendants(child):
                if option is OptionButton:
                    for index in option.item_count:
                        if option.get_item_text(index) == "Rust":
                            option.select(index)
                            option.item_selected.emit(index)
                            await frames(4)
                            return child
    return null

func help_has_description(editor):
    for node in descendants(editor):
        if node is RichTextLabel:
            if node.get_parsed_text().contains("Overview for the unique Rust navigation contract."):
                return true
    return false

func inspector_has_documentation_category():
    for node in descendants(EditorInterface.get_inspector()):
        if node is Control and node.tooltip_text == "class|RustNavigationActor|":
            return true
    return false

func run():
    await frames(16)
    var root = get_tree().root
    var editor = EditorInterface.get_script_editor()
    var script = load("res://source.rs")
    EditorInterface.edit_script(script)
    await frames(10)
    var code: CodeEdit = editor.get_current_editor().get_base_editor()
    var original = code.text
    var checks = {}
    var fs = EditorInterface.get_resource_filesystem()
    while fs.is_scanning():
        await get_tree().process_frame
    # Request the real script category both through the filesystem and Inspector.
    fs.update_file("res://source.rs")
    await frames(8)
    EditorInterface.set_main_screen_editor("Script")
    var help_deadline = Time.get_ticks_msec() + 6000
    while Time.get_ticks_msec() < help_deadline and not help_has_description(editor):
        editor.goto_help("class_name:RustNavigationActor")
        await get_tree().create_timer(0.25).timeout
    checks["native-help-renders-rust-docs"] = help_has_description(editor)
    category = DocumentationCategory.new()
    EditorInterface.inspect_object(category)
    await frames(8)
    checks["native-inspector-uses-rust-doc-class"] = inspector_has_documentation_category()
    EditorInterface.edit_script(script)
    await frames(8)
    var call_line = edit_line(code, "self.navigation_target()")
    var definition = edit_line(code, "fn navigation_target(")
    code.set_caret_line(call_line)
    var column = code.get_line(call_line).find("navigation_target") + 3
    code.set_caret_column(column)
    code.symbol_lookup.emit("navigation_target", call_line, column)
    await frames(6)
    print("NATIVE_NAVIGATION_CARET ",code.get_caret_line()," expected ",definition)
    checks["native-definition-jump"] = code.get_caret_line() == definition
    checks["native-internal-editor-opens"] = editor.get_current_script() == script

    var branch = edit_line(code, "if head > 0")
    var condition = code.get_line(branch)
    if choose_highlighter(root, "Standard"):
        await frames(6)
        var colors = code.syntax_highlighter.get_line_syntax_highlighting(branch)
        var cfg = EditorInterface.get_editor_settings()
        var flow = cfg.get_setting("text_editor/theme/highlighting/control_flow_keyword_color")
        var line = edit_line(code, "let head")
        var other = code.syntax_highlighter.get_line_syntax_highlighting(line)
        var kw = cfg.get_setting("text_editor/theme/highlighting/keyword_color")
        checks["standard-rust-keyword-and-control-flow"] = colors.get(condition.find("if"), {}).get("color") == flow and \
                    other.get(code.get_line(line).find("let"), {}).get("color") == kw

    code.set_line(branch, condition.strip_edges())
    await frames(3)
    var auto = menu(root, "Auto Indent")
    if auto.is_empty():
        var submenu = menu(root, "Indentation")
        if not submenu.is_empty():
            var popup = submenu[0].get_item_submenu_node(submenu[1])
            if popup != null:
                auto = menu(popup, "Auto Indent")
    if tap(auto):
        await frames(4)
        checks["native-auto-indent-restores-rust-nesting"] = code.get_line(branch) == condition
    code.text = original
    code.text_changed.emit()

    EditorInterface.open_scene_from_path("res://attach_scene.tscn")
    await frames(10)
    var scene = EditorInterface.get_edited_scene_root()
    var dialog = await open_creation(root, scene.get_node("Embedded"))
    if dialog != null:
        for option in descendants(dialog):
            if option is CheckBox and option.is_visible_in_tree() and \
                    option.accessibility_name == "Built-in Script:":
                option.button_pressed = true
                option.pressed.emit()
                break
        if dialog.visible and not dialog.get_ok_button().disabled:
            dialog.get_ok_button().pressed.emit()
            await frames(10)
            var embedded = scene.get_node("Embedded").get_script()
            checks["native-attach-creates-embedded-rust"] = embedded is Script and embedded.is_built_in() and \
                    embedded.source_code.contains("// godot-rust-script")

    dialog = await open_creation(root, scene.get_node("Inherited"))
    if dialog != null:
        for option in descendants(dialog):
            if option is CheckBox and option.accessibility_name == "Built-in Script:" and option.button_pressed:
                option.button_pressed = false
                option.pressed.emit()
        await frames(4)
        var parent_edit: LineEdit
        for field in descendants(dialog):
            if field is LineEdit and field.accessibility_name == "Parent Name":
                parent_edit = field
        if parent_edit != null:
            parent_edit.text = '"res://source.rs"'
            parent_edit.text_changed.emit(parent_edit.text)
            await frames(12)
            if not dialog.get_ok_button().disabled:
                dialog.get_ok_button().pressed.emit()
                await frames(12)
                var inherited = scene.get_node("Inherited").get_script()
                checks["native-attach-accepts-rust-parent-file"] = inherited is Script and not inherited.is_built_in() and \
                    inherited.source_code.contains("// godot-rust-extends: res://source.rs")
        dialog.hide()

    # The edited source is a tool script; the file watcher should update the
    # live resource through Script::reload_from_file and its language hook.
    while fs.is_scanning():
        await get_tree().process_frame
    var file = FileAccess.open("res://source.rs", FileAccess.WRITE)
    file.store_string(original + "\n// external native reload proof\n")
    file.close()
    fs.scan_sources()
    var deadline = Time.get_ticks_msec() + 3500
    while Time.get_ticks_msec() < deadline and not script.source_code.contains("external native reload proof"):
        await get_tree().process_frame
    checks["native-file-change-reloads-tool-resource"] = script.source_code.contains("external native reload proof") and \
                ResourceLoader.get_cached_ref("res://source.rs") == script
    print("NATIVE_NAVIGATION_PROBE " + JSON.stringify(checks))
    get_tree().quit(0)
'''

LANGUAGE = {
    'lookup_code': 'native-definition-jump',
    'auto_indent_code': 'native-auto-indent-restores-rust-nesting',
    'get_reserved_words': 'standard-rust-keyword-and-control-flow',
    'is_control_flow_keyword': 'standard-rust-keyword-and-control-flow',
    'overrides_external_editor': 'native-internal-editor-opens',
    'supports_builtin_mode': 'native-attach-creates-embedded-rust',
    'can_inherit_from_file': 'native-attach-accepts-rust-parent-file',
    'supports_documentation': 'native-help-renders-rust-docs',
    'reload_tool_script': 'native-file-change-reloads-tool-resource',
}
SCRIPT = {
    'get_documentation': 'native-help-renders-rust-docs',
    'get_doc_class_name': 'native-inspector-uses-rust-doc-class',
    'editor_can_reload_from_file': 'native-file-change-reloads-tool-resource',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--xvfb')
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    local = fixture.root/'engine'
    local.mkdir()
    binary = local/'godot'
    shutil.copy2(fixture.godot, binary)
    (local/'_sc_').touch()
    fixture.godot = str(binary)
    fixture.env['GODOT_BIN'] = fixture.godot
    fixture.write('source.rs', SOURCE)
    fixture.write('attach_scene.tscn', '[gd_scene format=3]\n[node name="Scene" type="Node"]\n'
                  '[node name="Embedded" type="Node" parent="."]\n'
                  '[node name="Inherited" type="Node" parent="."]\n')
    parts = [('lib.rs', 'impl IScriptLanguageExtension for RustScriptLanguage {', LANGUAGE, 'ScriptLanguageExtension'),
             ('script.rs', 'impl IScriptExtension for RustScript {', SCRIPT, 'ScriptExtension')]
    patches = {path: instrument(fixture, path, start, hooks) for path, start, hooks, _ in parts}
    fixture.build()
    fixture.editor_probe(EDITOR)
    config = fixture.project/'project.godot'
    config.write_text(config.read_text(encoding='utf-8').replace('"res://addons/rust_scripting/plugin.cfg", ', ''), encoding='utf-8')
    with virtual_display(fixture.root, arguments.xvfb) as display:
        env = {**fixture.env, 'DISPLAY': display, 'LIBGL_ALWAYS_SOFTWARE': '1',
               '__GLX_VENDOR_LIBRARY_NAME': 'mesa'}
        output = fixture.run('native-navigation', [fixture.godot, '--display-driver', 'x11',
            '--rendering-method', 'gl_compatibility', '--language', 'en', '--editor',
            '--path', str(fixture.project)], timeout=90, env=env)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-7000:])
    checks = json.loads(next(line.removeprefix('NATIVE_NAVIGATION_PROBE ') for line in output.splitlines()
                             if line.startswith('NATIVE_NAVIGATION_PROBE ')))
    assertions, failures = [], {}
    for file, _, hooks, base in parts:
        for name, check in hooks.items():
            count = output.splitlines().count(f'EDITOR_NATIVE {file} {name}')
            if count and checks.get(check):
                assertions.append({'id': f'{base}._{name}', 'status': 'pass', 'delivery': 'engine',
                                   'checks': [check], 'observed_calls': count})
            else:
                failures[f'{base}._{name}'] = {'calls':count, 'check':check}
    if failures:
        raise RuntimeError(f'Native navigation checks missing: {failures}')
    write_json(fixture.root/'result.json', {'status':'pass', 'provenance':fixture.provenance, 'checks':checks,
        'contract_assertions':assertions, 'observation_patches':patches})
    print(f'Native script editor contracts observed: {len(assertions)}')


if __name__ == '__main__':
    main()
