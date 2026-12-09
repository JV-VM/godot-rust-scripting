#!/usr/bin/env python3
"""Drive Rust EditorVCSInterface virtuals through Godot's built-in VCS editor."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from qualification_common import Fixture, write_json, isolated_godot


AUTH_SETTINGS_OBSERVATION = 'auth-settings-forwarded'
AUTH_SETTINGS_CHECK = 'credentials-applied'


HOST = r'''use godot::builtin::AnyDictionary;
use godot::classes::{EditorVcsInterface, IEditorVcsInterface, ResourceLoader, Script};
use godot::classes::notify::ObjectNotification;
use godot::prelude::*;

#[derive(GodotClass)]
#[class(base=EditorVcsInterface, tool)]
struct RustVcsContractHost {
    base: Base<EditorVcsInterface>,
}

#[godot_api]
impl IEditorVcsInterface for RustVcsContractHost {
    fn init(base: Base<EditorVcsInterface>) -> Self { Self { base } }

    fn on_notification(&mut self, what: ObjectNotification) {
        if what == ObjectNotification::POSTINITIALIZE {
            let script = ResourceLoader::singleton().load("res://vcs_backend.rs").unwrap().cast::<Script>();
            self.base_mut().set_script(&script);
            let id = self.base().instance_id().to_i64();
            godot::classes::Engine::singleton().set_meta("vcs_fixture_host", &id.to_variant());
        }
    }

    // The fixture only supplies the ClassDB constructor. If Godot reaches
    // one of these instead of its script virtual, the probe must fail.
    fn initialize(&mut self, _: GString) -> bool { unreachable!("native placeholder initialize") }
    fn set_credentials(&mut self, _: GString, _: GString, _: GString, _: GString, _: GString) { unreachable!() }
    fn get_modified_files_data(&mut self) -> Array<AnyDictionary> { unreachable!() }
    fn stage_file(&mut self, _: GString) { unreachable!() }
    fn unstage_file(&mut self, _: GString) { unreachable!() }
    fn discard_file(&mut self, _: GString) { unreachable!() }
    fn get_diff(&mut self, _: GString, _: i32) -> Array<AnyDictionary> { unreachable!() }
    fn shut_down(&mut self) -> bool { unreachable!() }
    fn get_vcs_name(&mut self) -> GString { unreachable!() }
    fn get_previous_commits(&mut self, _: i32) -> Array<AnyDictionary> { unreachable!() }
    fn get_branch_list(&mut self) -> Array<GString> { unreachable!() }
    fn get_remotes(&mut self) -> Array<GString> { unreachable!() }
    fn create_branch(&mut self, _: GString) { unreachable!() }
    fn remove_branch(&mut self, _: GString) { unreachable!() }
    fn create_remote(&mut self, _: GString, _: GString) { unreachable!() }
    fn remove_remote(&mut self, _: GString) { unreachable!() }
    fn get_current_branch_name(&mut self) -> GString { unreachable!() }
    fn checkout_branch(&mut self, _: GString) -> bool { unreachable!() }
    fn pull(&mut self, _: GString) { unreachable!() }
    fn push(&mut self, _: GString, _: bool) { unreachable!() }
    fn fetch(&mut self, _: GString) { unreachable!() }
    fn get_line_diff(&mut self, _: GString, _: GString) -> Array<AnyDictionary> { unreachable!() }
}
'''

BACKEND = r'''// godot-rust-script
// godot-rust-base: EditorVCSInterface
use godot::builtin::VarDictionary;
use godot::classes::ProjectSettings;
use godot::prelude::*;

#[derive(Default)]
pub struct Script {
    staged: bool,
    discarded: bool,
    branch: GString,
    created_branch: GString,
    remote: GString,
}

fn strings(values: &[&str]) -> Array<GString> {
    let values: Vec<_> = values.iter().map(|value| GString::from(*value)).collect();
    Array::from(values.as_slice())
}

#[crate::rust_script(tool)]
impl Script {
    #[virtual_method]
    fn _initialize(&mut self, path: GString) -> bool {
        let valid = path == ProjectSettings::singleton().globalize_path("res://").to_string().trim_end_matches('/');
        if valid { godot_print!("VCS_CONTRACT initialize"); }
        self.branch = "primary".into();
        self.remote = "fixture-origin".into();
        valid
    }

    #[virtual_method]
    fn _set_credentials(&mut self, user: GString, password: GString, public: GString,
                        private: GString, passphrase: GString) {
        if user == "fixture-user" && password.is_empty() &&
            public == "/fixture/public" && private == "/fixture/private" && passphrase.is_empty() {
            godot_print!("VCS_CONTRACT auth-settings-forwarded");
        }
    }

    #[virtual_method]
    fn _get_modified_files_data(&mut self) -> Array<VarDictionary> {
        if self.discarded { return Array::new(); }
        let mut entry = VarDictionary::new();
        entry.set("file_path", "tracked.gd");
        entry.set("change_type", 1_i64);
        entry.set("area", if self.staged { 1_i64 } else { 2_i64 });
        godot_print!("VCS_CONTRACT modified");
        Array::from(&[entry][..])
    }

    #[virtual_method]
    fn _stage_file(&mut self, path: GString) {
        if path == "tracked.gd" && !self.staged { self.staged = true; godot_print!("VCS_CONTRACT stage"); }
    }

    #[virtual_method]
    fn _unstage_file(&mut self, path: GString) {
        if path == "tracked.gd" && self.staged { self.staged = false; godot_print!("VCS_CONTRACT unstage"); }
    }

    #[virtual_method]
    fn _discard_file(&mut self, path: GString) {
        if path == "tracked.gd" && !self.staged { self.discarded = true; godot_print!("VCS_CONTRACT discard"); }
    }

    #[virtual_method]
    fn _get_diff(&mut self, identifier: GString, area: i64) -> Array<VarDictionary> {
        if identifier != "tracked.gd" || ![1, 2].contains(&area) { return Array::new(); }
        let mut line = VarDictionary::new();
        line.set("new_line_no", 3_i64);
        line.set("old_line_no", -1_i64);
        line.set("content", "native diff row");
        line.set("status", "+");
        let mut hunk = VarDictionary::new();
        hunk.set("new_start", 3_i64);
        hunk.set("old_start", 3_i64);
        hunk.set("new_lines", 1_i64);
        hunk.set("old_lines", 0_i64);
        hunk.set("diff_lines", &Array::from(&[line][..]));
        let mut file = VarDictionary::new();
        file.set("new_file", "tracked.gd");
        file.set("old_file", "tracked.gd");
        file.set("diff_hunks", &Array::from(&[hunk][..]));
        godot_print!("VCS_CONTRACT diff {area}");
        Array::from(&[file][..])
    }

    #[virtual_method]
    fn _shut_down(&mut self) -> bool {
        godot_print!("VCS_CONTRACT shutdown");
        true
    }

    #[virtual_method]
    fn _get_vcs_name(&mut self) -> GString {
        godot_print!("VCS_CONTRACT vcs-name");
        "Rust VCS Proof".into()
    }

    #[virtual_method]
    fn _get_previous_commits(&mut self, limit: i64) -> Array<VarDictionary> {
        if !(1..=30).contains(&limit) { return Array::new(); }
        let mut entry = VarDictionary::new();
        entry.set("message", "Rust commit from native history\nfixture body");
        entry.set("author", "Rust proof author");
        entry.set("id", "cafe42");
        entry.set("unix_timestamp", 1_600_000_000_i64);
        entry.set("offset_minutes", 0_i64);
        godot_print!("VCS_CONTRACT history");
        Array::from(&[entry][..])
    }

    #[virtual_method]
    fn _get_branch_list(&mut self) -> Array<GString> {
        godot_print!("VCS_CONTRACT branches");
        if self.created_branch.is_empty() { return strings(&["primary", "topic"]); }
        strings(&["primary", "topic", &self.created_branch.to_string()])
    }

    #[virtual_method]
    fn _get_remotes(&mut self) -> Array<GString> {
        godot_print!("VCS_CONTRACT remotes");
        if self.remote.is_empty() { return Array::new(); }
        Array::from(&[self.remote.clone()][..])
    }

    #[virtual_method]
    fn _create_branch(&mut self, name: GString) {
        if name == "fixture-new-branch" {
            self.created_branch = name;
            godot_print!("VCS_CONTRACT create-branch");
        }
    }

    #[virtual_method]
    fn _remove_branch(&mut self, name: GString) {
        if name == "fixture-new-branch" {
            self.created_branch = GString::new();
            self.branch = "primary".into();
            godot_print!("VCS_CONTRACT remove-branch");
        }
    }

    #[virtual_method]
    fn _create_remote(&mut self, name: GString, url: GString) {
        if name == "fixture-new-remote" && url == "file:///fixture/remote.git" {
            self.remote = name;
            godot_print!("VCS_CONTRACT create-remote");
        }
    }

    #[virtual_method]
    fn _remove_remote(&mut self, name: GString) {
        if name == "fixture-new-remote" {
            self.remote = GString::new();
            godot_print!("VCS_CONTRACT remove-remote");
        }
    }

    #[virtual_method]
    fn _get_current_branch_name(&mut self) -> GString {
        godot_print!("VCS_CONTRACT current-branch");
        self.branch.clone()
    }

    #[virtual_method]
    fn _checkout_branch(&mut self, name: GString) -> bool {
        if name == "topic" || name == "fixture-new-branch" {
            self.branch = name.clone();
            godot_print!("VCS_CONTRACT checkout {name}");
            return true;
        }
        false
    }

    #[virtual_method]
    fn _pull(&mut self, remote: GString) {
        if remote == "fixture-origin" { godot_print!("VCS_CONTRACT pull"); }
    }

    #[virtual_method]
    fn _push(&mut self, remote: GString, force: bool) {
        if remote == "fixture-origin" { godot_print!("VCS_CONTRACT push {force}"); }
    }

    #[virtual_method]
    fn _fetch(&mut self, remote: GString) {
        if remote == "fixture-origin" { godot_print!("VCS_CONTRACT fetch"); }
    }


}
'''

EDITOR = r'''@tool
extends EditorPlugin

func _enter_tree():
    run.call_deferred()

func children(node):
    var all = [node]
    for item in node.get_children(true):
        all.append_array(children(item))
    return all

func find_item(item, label):
    if item == null:
        return null
    if item.get_text(0).contains(label):
        return item
    for child in item.get_children():
        var found = find_item(child, label)
        if found != null:
            return found
    return null

func tree_item(all, label):
    for node in all:
        if node is Tree:
            var item = find_item(node.get_root(), label)
            if item != null:
                return [node, item]
    return []

func option_with(all, label):
    for node in all:
        if node is OptionButton:
            for idx in node.item_count:
                if node.get_item_text(idx) == label:
                    return [node, idx]
    return []

func click(all, tooltip):
    for node in all:
        if node is Button and node.tooltip_text == tooltip:
            node.pressed.emit()
            return true
    return false

func popup_item(all, label):
    for node in all:
        if node is PopupMenu:
            for idx in node.item_count:
                if node.get_item_text(idx) == label:
                    node.id_pressed.emit(node.get_item_id(idx))
                    return true
    return false

func dialog_named(all, title):
    for node in all:
        if node is AcceptDialog and node.title == title and node.visible:
            return node
    return null

func set_dialog(all, title, values):
    var dialog = dialog_named(all, title)
    if dialog == null:
        return false
    var fields = children(dialog).filter(func(node): return node is LineEdit and node.is_visible_in_tree())
    if fields.size() != values.size():
        return false
    for index in fields.size():
        fields[index].text = values[index]
        fields[index].text_changed.emit(fields[index].text)
    dialog.get_ok_button().pressed.emit()
    dialog.hide()
    return true

func has_diff_label(all, label):
    for node in all:
        if node is Label and node.text.contains(label):
            return true
        if node is RichTextLabel and node.get_parsed_text().contains(label):
            return true
        if node is Tree and find_item(node.get_root(), label) != null:
            return true
    return false

func press_submenu(all, label, value):
    for node in all:
        if node is MenuButton and node.accessibility_name == "Extra options":
            var menu = node.get_popup()
            menu.about_to_popup.emit()
            for item in menu.item_count:
                if menu.get_item_text(item) != label:
                    continue
                var child = menu.get_item_submenu_node(item)
                return child != null and popup_item([child], value)
            return false
    return false

func run():
    for step in range(25):
        await get_tree().process_frame
    var all = children(get_tree().root)
    var file = tree_item(all, "tracked.gd (Modified)")
    var commit = tree_item(all, "Rust commit from native history")
    var branch = option_with(all, "topic")
    var remote = option_with(all, "fixture-origin")
    var checks = {
        "modified-file-displayed": not file.is_empty(),
        "history-displayed": not commit.is_empty() and commit[1].get_text(1) == "Rust proof author",
        "branch-options-displayed": not branch.is_empty(),
        "current-branch-selected": not branch.is_empty() and branch[0].get_item_text(branch[0].selected) == "primary",
        "remote-options-displayed": not remote.is_empty(),
    }
    if not file.is_empty():
        file[1].select(0)
        file[0].item_selected.emit()
        checks["diff-input-and-native-render"] = has_diff_label(all, "native diff row")
        var stage_result = click(all, "Stage all changes")
        var staged = tree_item(all, "tracked.gd (Modified)")
        checks["moves-file-to-stage"] = stage_result and not staged.is_empty() and staged[0] != file[0]
        var unstage_result = click(all, "Unstage all changes")
        var unstaged = tree_item(all, "tracked.gd (Modified)")
        checks["moves-file-to-unstaged"] = unstage_result and not unstaged.is_empty() and unstaged[0] == file[0]
        if click(all, "Discard all changes"):
            var discard = dialog_named(all, "Discard all changes")
            if discard != null:
                discard.get_ok_button().pressed.emit()
                discard.hide()
                checks["discard-removes-file"] = tree_item(all, "tracked.gd (Modified)").is_empty()
    if not branch.is_empty():
        branch[0].select(branch[1])
        branch[0].item_selected.emit(branch[1])
        checks["checkout-selects-topic"] = branch[0].get_item_text(branch[0].selected) == "topic"
    if not remote.is_empty():
        remote[0].select(remote[1])
        checks["remote-control-buttons"] = click(all, "Fetch") and click(all, "Pull") and click(all, "Push") and popup_item(all, "Force Push")
    if popup_item(all, "Create New Branch"):
        checks["created-branch-visible"] = set_dialog(all, "Create New Branch", ["fixture-new-branch"]) and not option_with(all, "fixture-new-branch").is_empty()
    if press_submenu(all, "Remove Branch", "fixture-new-branch"):
        checks["removed-branch-disappears"] = set_dialog(all, "Remove Branch", []) and option_with(all, "fixture-new-branch").is_empty()
    if popup_item(all, "Create New Remote"):
        checks["created-remote-visible"] = set_dialog(all, "Create New Remote", ["fixture-new-remote", "file:///fixture/remote.git"]) and not option_with(all, "fixture-new-remote").is_empty()
    if press_submenu(all, "Remove Remote", "fixture-new-remote"):
        checks["removed-remote-disappears"] = set_dialog(all, "Remove Remote", []) and option_with(all, "fixture-new-remote").is_empty()
    var host = instance_from_id(Engine.get_meta("vcs_fixture_host", 0))
    if host != null:
        host.popup_error("Native Rust fixture message")
        await get_tree().process_frame
        all = children(get_tree().root)
        var error_dialog = dialog_named(all, "Rust VCS Proof Error")
        checks["native-dialog-uses-backend-name"] = error_dialog != null
        if error_dialog != null:
            error_dialog.hide()
    print("VCS_PROBE " + JSON.stringify(checks))
    get_tree().quit(0)
'''

HOOK_CHECKS = {
    '_initialize': ('initialize', 'modified-file-displayed'),
    '_get_modified_files_data': ('modified', 'modified-file-displayed'),
    '_get_previous_commits': ('history', 'history-displayed'),
    '_get_branch_list': ('branches', 'branch-options-displayed'),
    '_get_current_branch_name': ('current-branch', 'current-branch-selected'),
    '_get_remotes': ('remotes', 'remote-options-displayed'),
    '_checkout_branch': ('checkout topic', 'checkout-selects-topic'),
    '_stage_file': ('stage', 'moves-file-to-stage'),
    '_unstage_file': ('unstage', 'moves-file-to-unstaged'),
    '_discard_file': ('discard', 'discard-removes-file'),
    '_get_diff': ('diff 2', 'diff-input-and-native-render'),
    '_get_vcs_name': ('vcs-name', 'native-dialog-uses-backend-name'),
    '_set_credentials': (AUTH_SETTINGS_OBSERVATION, AUTH_SETTINGS_CHECK),
    '_create_branch': ('create-branch', 'created-branch-visible'),
    '_remove_branch': ('remove-branch', 'removed-branch-disappears'),
    '_create_remote': ('create-remote', 'created-remote-visible'),
    '_remove_remote': ('remove-remote', 'removed-remote-disappears'),
    '_fetch': ('fetch', 'remote-control-buttons'),
    '_pull': ('pull', 'remote-control-buttons'),
    '_push': ('push false', 'remote-control-buttons'),
    '_shut_down': ('shutdown', 'modified-file-displayed'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    arguments = parser.parse_args()
    fixture = Fixture(arguments.output)
    isolated = fixture.root/'engine'
    fixture.godot = isolated_godot(fixture.godot, isolated)
    fixture.env['GODOT_BIN'] = fixture.godot
    fixture.write('vcs_backend.rs', BACKEND)
    fixture.write('tracked.gd', 'extends Node\nconst TRACKED_SOURCE = 5\n')
    fixture.write('addons/rust_scripting/rust/src/vcs_fixture.rs', HOST)
    library = fixture.addon/'rust/src/lib.rs'
    with library.open('a', encoding='utf-8') as file:
        file.write('\nmod vcs_fixture;\n')
    fixture.build()
    settings = isolated/'editor_data/editor_settings-4.7.tres'
    settings.write_text('[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
                        'version_control/username = "fixture-user"\n'
                        'version_control/ssh_public_key_path = "/fixture/public"\n'
                        'version_control/ssh_private_key_path = "/fixture/private"\n', encoding='utf-8')
    fixture.config += '\n[editor]\nversion_control/plugin_name="RustVcsContractHost"\nversion_control/autoload_on_startup=true\n'
    fixture.editor_probe(EDITOR)
    config = fixture.project/'project.godot'
    config.write_text(config.read_text(encoding='utf-8').replace('"res://addons/rust_scripting/plugin.cfg", ', ''), encoding='utf-8')
    output = fixture.run('editor', [fixture.godot, '--headless', '--language', 'en', '--editor',
                                   '--path', str(fixture.project)], timeout=100)
    checks = json.loads(next(line.removeprefix('VCS_PROBE ') for line in output.splitlines()
                           if line.startswith('VCS_PROBE ')))
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-8000:])
    checks[AUTH_SETTINGS_CHECK] = f'VCS_CONTRACT {AUTH_SETTINGS_OBSERVATION}' in output.splitlines()
    checks['remote-control-buttons'] = checks.get('remote-control-buttons', False) and 'VCS_CONTRACT push true' in output
    assertions = []
    failures = {}
    for hook, (observation, check) in HOOK_CHECKS.items():
        count = output.splitlines().count('VCS_CONTRACT ' + observation)
        if count and checks.get(check):
            assertions.append({'id': 'EditorVCSInterface.' + hook, 'status': 'pass',
                               'delivery': 'engine', 'checks': [check], 'observed_calls': count})
        else:
            failures[hook] = {'check': check, 'calls': count}
    if failures:
        raise RuntimeError(f'Native VCS evidence missing: {failures}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance,
        'checks': checks, 'contract_assertions': assertions, 'discovery_failures': failures,
        'registration_fixture_sha256': hashlib.sha256(HOST.encode()).hexdigest()})
    print(f'Native version control contracts observed: {len(assertions)}. Missing: {failures}')


if __name__ == '__main__':
    main()
