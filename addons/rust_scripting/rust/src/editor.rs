use proc_macro2::Span;
use quote::ToTokens;
use std::collections::HashMap;
use syn::spanned::Spanned;

pub struct ScriptMetadata {
    pub global_name: Option<String>,
    pub base_type: String,
    pub parent_script: Option<String>,
}

pub fn has_script_marker(source: &str) -> bool {
    source
        .lines()
        .next()
        .is_some_and(|line| line.trim() == "// godot-rust-script")
}

pub fn metadata(source: &str) -> ScriptMetadata {
    let mut result = ScriptMetadata {
        global_name: None,
        base_type: "Node".into(),
        parent_script: None,
    };
    if !has_script_marker(source) {
        return result;
    }
    for line in source.lines().take(32).skip(1) {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        if !line.starts_with("//") {
            break;
        }
        if let Some(name) = line.strip_prefix("// godot-rust-class:") {
            let name = name.trim();
            if valid_identifier(name) {
                result.global_name = Some(name.into());
            }
        }
        if let Some(name) = line.strip_prefix("// godot-rust-base:") {
            let name = name.trim();
            if valid_identifier(name) {
                result.base_type = name.into();
            }
        }
        if let Some(path) = line.strip_prefix("// godot-rust-extends:") {
            let path = path.trim();
            if valid_script_path(path) {
                result.parent_script = Some(path.into());
            }
        }
    }
    result
}

fn valid_script_path(path: &str) -> bool {
    path.starts_with("res://")
        && path.ends_with(".rs")
        && !path.contains("..")
        && !path.contains('\\')
        && !path.chars().any(char::is_control)
}

/// Returns ancestor paths from oldest base to direct parent.
pub fn script_ancestors(
    current_path: &str,
    source: &str,
    mut read: impl FnMut(&str) -> Option<String>,
) -> Result<Vec<String>, String> {
    if let Some(error) = header_errors(source).into_iter().next() {
        return Err(error.2);
    }
    let mut seen = std::collections::HashSet::from([current_path.to_owned()]);
    let mut ancestors = Vec::new();
    let mut next = metadata(source).parent_script;
    while let Some(path) = next {
        if !seen.insert(path.clone()) {
            return Err(format!("Rust script inheritance cycle at {path}"));
        }
        let ancestor = read(&path).ok_or_else(|| format!("Rust base script missing: {path}"))?;
        if !has_script_marker(&ancestor) {
            return Err(format!(
                "Rust base script must start with // godot-rust-script: {path}"
            ));
        }
        if let Some(error) = header_errors(&ancestor).into_iter().next() {
            return Err(format!("{path}: {}", error.2));
        }
        next = metadata(&ancestor).parent_script;
        ancestors.push(path);
        if ancestors.len() > 64 {
            return Err("Rust script inheritance chain exceeds 64 files".into());
        }
    }
    ancestors.reverse();
    Ok(ancestors)
}

fn header_errors(source: &str) -> Vec<(i32, i32, String)> {
    let mut errors = Vec::new();
    for (index, line) in source.lines().take(32).enumerate() {
        if let Some(path) = line.trim().strip_prefix("// godot-rust-extends:") {
            if !valid_script_path(path.trim()) {
                errors.push((
                    index as i32 + 1,
                    1,
                    "Rust base script must be a res:// path to a .rs file without '..'.".into(),
                ));
            }
        }
    }
    errors
}

fn valid_identifier(name: &str) -> bool {
    !name.is_empty()
        && name
            .chars()
            .next()
            .is_some_and(|ch| ch.is_ascii_alphabetic() || ch == '_')
        && name
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || ch == '_')
}

pub struct Symbol {
    pub name: String,
    pub line: i32,
    pub kind: i32,
}

pub struct ScriptDocs {
    pub description: String,
    pub members: HashMap<String, String>,
}

#[derive(Clone, Copy, Default, Debug, PartialEq, Eq)]
pub struct CallbackMethods {
    pub enter_tree: bool,
    pub exit_tree: bool,
    pub input: bool,
    pub unhandled_input: bool,
    pub unhandled_key_input: bool,
    pub gui_input: bool,
    pub notification: bool,
    pub draw: bool,
    pub get_minimum_size: bool,
    pub has_point: bool,
    pub integrate_forces_2d: bool,
    pub integrate_forces_3d: bool,
    pub get_configuration_warnings: bool,
    pub setup_local_to_scene: bool,
    pub input_event_2d: bool,
    pub input_event_3d: bool,

    pub ready: bool,
    pub process: bool,
    pub physics_process: bool,
}

impl CallbackMethods {
    pub fn requires_node(&self) -> bool {
        self.ready
            || self.process
            || self.physics_process
            || self.enter_tree
            || self.exit_tree
            || self.input
            || self.unhandled_input
            || self.unhandled_key_input
            || self.gui_input
    }

    pub fn merge(&mut self, other: Self) {
        self.enter_tree |= other.enter_tree;
        self.exit_tree |= other.exit_tree;
        self.input |= other.input;
        self.unhandled_input |= other.unhandled_input;
        self.unhandled_key_input |= other.unhandled_key_input;
        self.gui_input |= other.gui_input;
        self.notification |= other.notification;
        self.draw |= other.draw;
        self.get_minimum_size |= other.get_minimum_size;
        self.has_point |= other.has_point;
        self.integrate_forces_2d |= other.integrate_forces_2d;
        self.integrate_forces_3d |= other.integrate_forces_3d;
        self.get_configuration_warnings |= other.get_configuration_warnings;
        self.setup_local_to_scene |= other.setup_local_to_scene;
        self.input_event_2d |= other.input_event_2d;
        self.input_event_3d |= other.input_event_3d;

        self.ready |= other.ready;
        self.process |= other.process;
        self.physics_process |= other.physics_process;
    }
}

pub fn typed_script_impl(value: &syn::ItemImpl) -> bool {
    value.trait_.is_none()
        && value.attrs.iter().any(|a| {
            a.path()
                .segments
                .last()
                .is_some_and(|p| p.ident == "rust_script")
        })
}
fn script_trait_impl(file: &syn::File) -> Option<&syn::ItemImpl> {
    file.items.iter().find_map(|item| {
        let syn::Item::Impl(value) = item else {
            return None;
        };
        let syn::Type::Path(self_type) = value.self_ty.as_ref() else {
            return None;
        };
        let is_script = self_type
            .path
            .segments
            .last()
            .is_some_and(|segment| segment.ident == "Script");
        let is_trait = value
            .trait_
            .as_ref()
            .and_then(|(_, path, _)| path.segments.last())
            .is_some_and(|segment| {
                segment.ident == "RustNodeScript" || segment.ident == "RustObjectScript"
            });
        (is_script && (is_trait || typed_script_impl(value))).then_some(value)
    })
}

pub fn callback_methods(source: &str) -> CallbackMethods {
    let Ok(file) = syn::parse_file(source) else {
        return CallbackMethods::default();
    };
    let Some(script_impl) = script_trait_impl(&file) else {
        return CallbackMethods::default();
    };
    let mut callbacks = CallbackMethods::default();
    for item in &script_impl.items {
        let syn::ImplItem::Fn(method) = item else {
            continue;
        };
        if typed_script_impl(script_impl)
            && !method.attrs.iter().any(|a| a.path().is_ident("callback"))
        {
            continue;
        }
        match method.sig.ident.to_string().as_str() {
            "ready" => callbacks.ready = true,
            "enter_tree" => callbacks.enter_tree = true,
            "exit_tree" => callbacks.exit_tree = true,
            "input" => callbacks.input = true,
            "unhandled_input" => callbacks.unhandled_input = true,
            "unhandled_key_input" => callbacks.unhandled_key_input = true,
            "gui_input" => callbacks.gui_input = true,
            "notification" => callbacks.notification = true,
            "draw" => callbacks.draw = true,
            "get_minimum_size" => callbacks.get_minimum_size = true,
            "has_point" => callbacks.has_point = true,
            "integrate_forces_2d" => callbacks.integrate_forces_2d = true,
            "integrate_forces_3d" => callbacks.integrate_forces_3d = true,
            "get_configuration_warnings" => callbacks.get_configuration_warnings = true,
            "setup_local_to_scene" => callbacks.setup_local_to_scene = true,
            "input_event_2d" => callbacks.input_event_2d = true,
            "input_event_3d" => callbacks.input_event_3d = true,

            "process" => callbacks.process = true,
            "physics_process" => callbacks.physics_process = true,
            _ => {}
        }
    }
    callbacks
}

pub fn script_docs(source: &str) -> ScriptDocs {
    let mut result = ScriptDocs {
        description: String::new(),
        members: HashMap::new(),
    };
    let Ok(file) = syn::parse_file(source) else {
        return result;
    };
    for item in file.items {
        match item {
            syn::Item::Struct(item) if item.ident == "Script" => {
                result.description = doc_comments(&item.attrs);
                if let syn::Fields::Named(fields) = item.fields {
                    for field in fields.named {
                        if let Some(name) = field.ident {
                            result
                                .members
                                .insert(name.to_string(), doc_comments(&field.attrs));
                        }
                    }
                }
            }
            syn::Item::Impl(item) => {
                for member in item.items {
                    if let syn::ImplItem::Fn(method) = member {
                        result
                            .members
                            .insert(method.sig.ident.to_string(), doc_comments(&method.attrs));
                    }
                }
            }
            _ => {}
        }
    }
    result
}

fn doc_comments(attrs: &[syn::Attribute]) -> String {
    attrs
        .iter()
        .filter_map(|attr| {
            if !attr.path().is_ident("doc") {
                return None;
            }
            let syn::Meta::NameValue(value) = &attr.meta else {
                return None;
            };
            let syn::Expr::Lit(value) = &value.value else {
                return None;
            };
            let syn::Lit::Str(value) = &value.lit else {
                return None;
            };
            Some(value.value().trim().to_owned())
        })
        .collect::<Vec<_>>()
        .join("\n")
}

pub fn symbols(source: &str) -> Vec<Symbol> {
    let Ok(file) = syn::parse_file(source) else {
        return loose_symbols(source);
    };
    let mut result = Vec::new();
    for item in file.items {
        match item {
            syn::Item::Fn(item) => push(
                &mut result,
                &item.sig.ident.to_string(),
                item.sig.ident.span(),
                1,
            ),
            syn::Item::Struct(item) => {
                push(&mut result, &item.ident.to_string(), item.ident.span(), 0)
            }
            syn::Item::Enum(item) => push(&mut result, &item.ident.to_string(), item.span(), 5),
            syn::Item::Const(item) => push(&mut result, &item.ident.to_string(), item.span(), 6),
            syn::Item::Impl(item) => {
                for member in item.items {
                    if let syn::ImplItem::Fn(method) = member {
                        push(
                            &mut result,
                            &method.sig.ident.to_string(),
                            method.sig.ident.span(),
                            1,
                        );
                    }
                }
            }
            _ => {}
        }
    }
    result
}

fn push(result: &mut Vec<Symbol>, name: &str, span: Span, kind: i32) {
    result.push(Symbol {
        name: name.trim_start_matches("r#").into(),
        line: span.start().line as i32,
        kind,
    });
}

fn loose_symbols(source: &str) -> Vec<Symbol> {
    let mut result = Vec::new();
    for (index, line) in source.lines().enumerate() {
        let words: Vec<_> = line.split_whitespace().collect();
        for (key, kind) in [
            ("fn", 1),
            ("struct", 0),
            ("enum", 5),
            ("const", 6),
            ("let", 3),
        ] {
            if let Some(position) = words.iter().position(|word| *word == key) {
                if let Some(name) = words.get(position + 1) {
                    let name = name.trim_end_matches(|ch: char| !ch.is_alphanumeric() && ch != '_');
                    if !name.is_empty() {
                        result.push(Symbol {
                            name: name.into(),
                            line: index as i32 + 1,
                            kind,
                        });
                    }
                }
            }
        }
    }
    result
}

pub fn syntax_error(source: &str) -> Option<(i32, i32, String)> {
    syn::parse_file(source).err().map(|error| {
        let location = error.span().start();
        let message = error.to_string();
        if message.contains("unexpected end of input") && location.line == 1 {
            let last = source.lines().last().unwrap_or("");
            return (
                source.lines().count() as i32,
                last.chars().count() as i32 + 1,
                message,
            );
        }
        (location.line as i32, location.column as i32 + 1, message)
    })
}

pub fn contract_errors(source: &str) -> Vec<(i32, i32, String)> {
    let Ok(file) = syn::parse_file(source) else {
        return Vec::new();
    };
    let mut errors = header_errors(source);
    let has_script = file
        .items
        .iter()
        .any(|item| matches!(item, syn::Item::Struct(value) if value.ident == "Script"));
    if !has_script {
        errors.push((
            1,
            1,
            "Define `pub struct Script` (the compiled loader constructs `Script::default()`)."
                .into(),
        ));
    }
    let script_impl = script_trait_impl(&file);
    let Some(script_impl) = script_impl else {
        errors.push((
            1,
            1,
            "Implement `RustObjectScript for Script` (or `RustNodeScript`) so Godot can run this file.".into(),
        ));
        return errors;
    };
    if !typed_script_impl(script_impl) && file.items.iter().any(|item|matches!(item,syn::Item::Impl(value) if value.attrs.iter().any(|a|a.path().segments.last().is_some_and(|p|p.ident=="rust_handlers")))) {
        errors.push((1,1,"Automatic handlers require #[crate::rust_script] on the primary inherent impl; legacy call_method declarations remain supported.".into()));
    }
    let mut has_ready = false;
    let mut has_enter = false;
    for item in &script_impl.items {
        let syn::ImplItem::Fn(method) = item else {
            continue;
        };
        if typed_script_impl(script_impl)
            && !method.attrs.iter().any(|a| a.path().is_ident("callback"))
        {
            continue;
        }
        let name = method.sig.ident.to_string();
        if name == "ready" {
            has_ready = true;
        }
        if name == "enter" {
            has_enter = true;
        }
        let expected = match name.as_str() {
            "ready" | "enter_tree" | "exit_tree" => Some((2, false)),
            "process" | "physics_process" => Some((3, true)),
            _ => None,
        };
        if let Some((count, delta)) = expected {
            let owner_ok = method.sig.inputs.iter().nth(1).is_some_and(|arg| {
                let syn::FnArg::Typed(arg) = arg else {
                    return false;
                };
                arg.ty.to_token_stream().to_string().replace(' ', "") == "&mutGd<Object>"
            });
            let delta_ok = !delta
                || method.sig.inputs.iter().nth(2).is_some_and(|arg| {
                    let syn::FnArg::Typed(arg) = arg else {
                        return false;
                    };
                    arg.ty.to_token_stream().to_string() == "f64"
                });
            if method.sig.inputs.len() != count || !owner_ok || !delta_ok {
                let location = method.sig.ident.span().start();
                let signature = if delta {
                    "(&mut self, owner: &mut Gd<Object>, delta: f64)"
                } else {
                    "(&mut self, owner: &mut Gd<Object>)"
                };
                errors.push((
                    location.line as i32,
                    location.column as i32 + 1,
                    format!("`{name}` must have signature `fn {name}{signature}`."),
                ));
            }
        }
    }
    if has_enter && !has_ready {
        errors.push((script_impl.span().start().line as i32, 1,
            "`enter` is a custom method, not a RustNodeScript callback. Move it to `impl Script`, then call `self.enter(owner)` from `ready`.".into()));
    }
    errors
}

pub fn completion_prefix(source: &str) -> String {
    let before_caret = source.split('\u{ffff}').next().unwrap_or(source);
    before_caret
        .chars()
        .rev()
        .take_while(|ch| ch.is_alphanumeric() || *ch == '_')
        .collect::<String>()
        .chars()
        .rev()
        .collect()
}

pub fn indent(source: &str, from_line: i32, to_line: i32) -> String {
    let mut depth = 0usize;
    let mut output = Vec::new();
    for (index, line) in source.lines().enumerate() {
        let trimmed = line.trim_start();
        let closing = usize::from(trimmed.starts_with('}'));
        if index as i32 >= from_line && index as i32 <= to_line && !trimmed.is_empty() {
            output.push(format!(
                "{}{}",
                "    ".repeat(depth.saturating_sub(closing)),
                trimmed
            ));
        } else {
            output.push(line.to_string());
        }
        let code = trimmed.split("//").next().unwrap_or("");
        let opens = code.chars().filter(|ch| *ch == '{').count();
        let closes = code.chars().filter(|ch| *ch == '}').count();
        depth = depth.saturating_add(opens).saturating_sub(closes);
    }
    let mut result = output.join("\n");
    if source.ends_with('\n') {
        result.push('\n');
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn locates_impl_methods() {
        let source = "struct Script;\nimpl Script {\n fn ready(&self) {}\n}\n";
        assert_eq!(
            symbols(source)
                .iter()
                .find(|item| item.name == "ready")
                .unwrap()
                .line,
            3
        );
    }

    #[test]
    fn callbacks_only_include_methods_on_the_script_trait_impl() {
        let source = "struct Script;\nimpl Script { fn process(&self) {} }\n\
            impl RustNodeScript for Script { fn ready(&mut self, owner: &mut Gd<Object>) {} }";
        assert_eq!(
            callback_methods(source),
            CallbackMethods {
                ready: true,
                process: false,
                physics_process: false,
                ..Default::default()
            }
        );
        let source = "struct Script;\nimpl RustNodeScript for Script {\n\
            fn process(&mut self, owner: &mut Gd<Object>, delta: f64) {}\n\
            fn physics_process(&mut self, owner: &mut Gd<Object>, delta: f64) {}\n}";
        assert_eq!(
            callback_methods(source),
            CallbackMethods {
                ready: false,
                process: true,
                physics_process: true,
                ..Default::default()
            }
        );
    }

    #[test]
    fn reports_syntax_line() {
        assert!(syntax_error("fn broken( {").is_some());
        assert_eq!(syntax_error("struct Script;\nimpl Script").unwrap().0, 2);
    }

    #[test]
    fn recognizes_only_the_exact_first_line_marker() {
        assert!(has_script_marker("// godot-rust-script\nstruct Script;"));
        assert!(has_script_marker(
            "  // godot-rust-script  \r\nstruct Script;"
        ));
        assert!(!has_script_marker("pub fn ordinary() {}"));
        assert!(!has_script_marker(
            "// godot-rust-script-example\nstruct Script;"
        ));
        assert!(!has_script_marker(
            "// note\n// godot-rust-script\nstruct Script;"
        ));
    }

    #[test]
    fn bundled_templates_have_distinct_script_roles() {
        let attached = include_str!("../../templates/godot_node.rs.template");
        let pure = include_str!("../../templates/pure_module.rs.template");
        assert!(has_script_marker(attached));
        let attached = attached.replace("{{INHERITANCE}}", "// godot-rust-base: Node");
        assert!(contract_errors(&attached).is_empty());
        assert!(callback_methods(&attached).ready);
        assert!(!has_script_marker(pure));
        assert!(!pure.contains("RustNodeScript"));
    }

    #[test]
    fn parses_script_class_header() {
        let source = "// godot-rust-script\n// godot-rust-class: RustActor\n// godot-rust-base: Node3D\nuse godot::prelude::*;\n";
        let metadata = metadata(source);
        assert_eq!(metadata.global_name.as_deref(), Some("RustActor"));
        assert_eq!(metadata.base_type, "Node3D");
    }

    #[test]
    fn walks_inheritance_oldest_first_and_rejects_cycles() {
        let root = "// godot-rust-script\n// godot-rust-extends: res://parent.rs\n";
        let parents = |path: &str| match path {
            "res://parent.rs" => {
                Some("// godot-rust-script\n// godot-rust-extends: res://grand.rs\n".into())
            }
            "res://grand.rs" => Some("// godot-rust-script\n".into()),
            _ => None,
        };
        assert_eq!(
            script_ancestors("res://child.rs", root, parents).unwrap(),
            ["res://grand.rs", "res://parent.rs"]
        );
        let cyclic =
            |_: &str| Some("// godot-rust-script\n// godot-rust-extends: res://child.rs\n".into());
        assert!(
            script_ancestors("res://child.rs", root, cyclic)
                .unwrap_err()
                .contains("cycle")
        );
    }

    #[test]
    fn rejects_unsafe_inheritance_path() {
        let source = "// godot-rust-script\n// godot-rust-extends: res://../outside.rs\nstruct Script; impl RustNodeScript for Script {}";
        assert!(
            contract_errors(source)
                .iter()
                .any(|error| error.2.contains("base script"))
        );
        assert!(script_ancestors("res://child.rs", source, |_| None).is_err());
    }

    #[test]
    fn collects_rustdoc_for_godot_class_help() {
        let source = "/// Actor summary.\n/// More detail.\npub struct Script { /// Speed per second.\n speed: f64 }\nimpl Script { /// Reset the actor.\n fn reset(&mut self) {} }";
        let docs = script_docs(source);
        assert!(docs.description.contains("Actor summary."));
        assert_eq!(
            docs.members.get("speed").map(String::as_str),
            Some("Speed per second.")
        );
        assert_eq!(
            docs.members.get("reset").map(String::as_str),
            Some("Reset the actor.")
        );
    }

    #[test]
    fn explains_missing_script_contract() {
        let source = "// godot-rust-script\nstruct FSM;\n";
        let messages = contract_errors(source);
        assert!(
            messages
                .iter()
                .any(|item| item.2.contains("pub struct Script"))
        );
        assert!(
            messages
                .iter()
                .any(|item| item.2.contains("RustObjectScript for Script"))
        );
    }

    #[test]
    fn explains_callback_owner_type() {
        let source = "struct Script; impl RustNodeScript for Script { fn ready(&mut self, owner: &mut Gd<Node>) {} }";
        assert!(
            contract_errors(source)
                .iter()
                .any(|item| item.2.contains("Gd<Object>"))
        );
    }
}

/// Native Signals dock appends an inherent handler block. build.rs feeds its
/// signature to the typed primary adapter without changing original line numbers.
pub fn make_handler(name: &str, args: &[String]) -> Result<String, String> {
    fn identifier(value: &str) -> Result<String, String> {
        if syn::parse_str::<syn::Ident>(value).is_ok() {
            return Ok(value.to_owned());
        }
        let raw = format!("r#{value}");
        if syn::parse_str::<syn::Ident>(&raw).is_ok() {
            return Ok(raw);
        }
        Err("Signal handler names/arguments must be Rust identifiers".into())
    }
    let name = identifier(name)?;
    let mut parameters = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for (index, arg) in args.iter().enumerate() {
        let (label, kind) = arg.split_once(':').unwrap_or((arg, "Variant"));
        let label = if label.trim().is_empty() {
            format!("argument_{index}")
        } else {
            label.trim().to_owned()
        };
        let label = identifier(&label)?;
        if !seen.insert(label.clone()) {
            return Err("Signal argument names must be unique".into());
        }
        let ty = match kind.trim() {
            "int" => "i64",
            "float" => "f64",
            "bool" => "bool",
            "String" => "godot::prelude::GString",
            "StringName" => "godot::prelude::StringName",
            "Vector2" => "godot::prelude::Vector2",
            "Vector3" => "godot::prelude::Vector3",
            "Color" => "godot::prelude::Color",
            _ => "godot::prelude::Variant",
        };
        parameters.push(format!(", {label}: {ty}"));
    }
    Ok(format!(
        "#[crate::rust_handlers]\nimpl Script {{\n    #[func]\n    fn {name}(&mut self{}) {{\n        // Handle the signal here.\n    }}\n}}\n",
        parameters.join("")
    ))
}

#[cfg(test)]
mod typed_authoring_tests {
    use super::*;
    #[test]
    fn callbacks_are_only_explicit_on_typed_adapters() {
        let source = "struct Script;#[crate::rust_script]impl Script{#[callback]fn ready(&mut self,owner:&mut Gd<Object>){}fn process(&mut self,delta:f64){}}";
        assert!(contract_errors(source).is_empty());
        let flags = callback_methods(source);
        assert!(flags.ready);
        assert!(!flags.process);
    }
    #[test]
    fn attributed_methods_report_the_function_line_not_the_attribute() {
        let source = "struct Script;\n#[crate::rust_script]\nimpl Script {\n #[func]\n fn handler(&self) {}\n}\n";
        let handler = symbols(source)
            .into_iter()
            .find(|item| item.name == "handler")
            .unwrap();
        assert_eq!(handler.line, 5);
    }

    #[test]
    fn handler_generation_rejects_invalid_names_and_retains_types() {
        let value =
            make_handler("_on_changed", &["value:int".into(), "name:String".into()]).unwrap();
        assert!(value.contains("value: i64") && value.contains("name: godot::prelude::GString"));
        assert!(syn::parse_file(&value).is_ok());
        assert!(make_handler("bad-name", &[]).is_err());
        assert!(make_handler("ok", &["x:int".into(), "x:int".into()]).is_err());
        assert!(syn::parse_file(&make_handler("type", &[]).unwrap()).is_ok());
    }
}
