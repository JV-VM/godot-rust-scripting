//! Portable Script resource APIs; no game paths or project-specific types.
use crate::{
    bridge::{RustObjectScript, ScriptMethod},
    script::RustScript,
};
use godot::builtin::{AnyDictionary, Array, VarArray};
use godot::classes::{ClassDb, Engine, IScriptExtension, Object, Script};
use godot::prelude::*;
use std::panic::{AssertUnwindSafe, catch_unwind};

thread_local! {static EXPLICIT_CONSTRUCTION:std::cell::RefCell<std::collections::HashSet<InstanceId>>=std::cell::RefCell::new(std::collections::HashSet::new());}
struct Construction(InstanceId);
impl Construction {
    fn new(id: InstanceId) -> Self {
        EXPLICIT_CONSTRUCTION.with(|set| set.borrow_mut().insert(id));
        Self(id)
    }
}
impl Drop for Construction {
    fn drop(&mut self) {
        EXPLICIT_CONSTRUCTION.with(|set| set.borrow_mut().remove(&self.0));
    }
}
pub(crate) fn explicit_construction(id: InstanceId) -> bool {
    EXPLICIT_CONSTRUCTION.with(|set| set.borrow().contains(&id))
}

pub(crate) const INITIALIZE: &str = "__rust_initialize_once";

pub(crate) fn arguments(
    behavior: &dyn RustObjectScript,
    method: &ScriptMethod,
    input: &[Variant],
) -> Result<Vec<Variant>, GString> {
    let count = method.arguments.len();
    // Legacy providers can ignore the name and return the defaults of their
    // sole exported method. A zero-argument constructor/method has no default
    // slots, so it must not consult that unrelated provider.
    let defaults = if count == 0 {
        Vec::new()
    } else {
        behavior.method_default_arguments(method.name)
    };
    if defaults.len() > count || input.len() > count || input.len() + defaults.len() < count {
        return Err(format!(
            "{} expects {}..{} arguments; got {}",
            method.name,
            count.saturating_sub(defaults.len()),
            count,
            input.len()
        )
        .as_str()
        .into());
    }
    let mut values = input.to_vec();
    let missing = count - values.len();
    values.extend(defaults[defaults.len() - missing..].iter().cloned());
    if values.is_empty() {
        return Ok(values);
    }
    let types = behavior.method_argument_types(method.name);
    for (index, value) in values.iter_mut().enumerate() {
        let expected = types.get(index).copied().unwrap_or(VariantType::NIL);
        if expected == VariantType::NIL || expected == value.get_type() {
            continue;
        }
        if expected == VariantType::FLOAT && value.get_type() == VariantType::INT {
            *value = (value.to::<i64>() as f64).to_variant();
            continue;
        }
        return Err(format!(
            "{} argument {} has type {:?}; expected {:?}",
            method.name,
            index + 1,
            value.get_type(),
            expected
        )
        .as_str()
        .into());
    }
    Ok(values)
}

struct Candidate(Option<Gd<Object>>);
impl Drop for Candidate {
    fn drop(&mut self) {
        if let Some(owner) = self.0.take() {
            if owner.is_instance_valid() && !owner.is_class("RefCounted") {
                owner.free();
            }
        }
    }
}

/// Construct a detached engine object, attach this script and initialize once.
/// Errors return nil and are reported in Godot; no failed Node is retained.
pub(crate) fn instantiate(script: Gd<RustScript>, arguments: VarArray) -> Variant {
    let result = catch_unwind(AssertUnwindSafe(|| -> Result<Variant, GString> {
        let (base, args) = {
            let source = script.bind();
            if !source.is_valid() {
                return Err("Invalid Rust script".into());
            }
            let behavior = source
                .compiled_behavior()
                .ok_or_else(|| GString::from("Build Rust before instantiating"))?;
            if Engine::singleton().is_editor_hint() && !behavior.is_editor_tool() {
                return Err("Non-tool Rust scripts cannot execute in the editor".into());
            }
            let input = arguments.iter_shared().collect::<Vec<_>>();
            (
                source.get_instance_base_type(),
                self::arguments(behavior.as_ref(), &behavior.constructor(), &input)?,
            )
        };
        let variant = ClassDb::singleton().instantiate(&base);
        let owner = variant
            .try_to::<Gd<Object>>()
            .map_err(|_| GString::from("Godot base cannot be constructed"))?;
        let mut candidate = Candidate(Some(owner));
        let owner = candidate.0.as_mut().expect("candidate present");
        let _construction = Construction::new(owner.instance_id());
        owner.set_script(&script.clone().upcast::<Script>());
        let initialized = owner.try_call(INITIALIZE, &args);
        if !matches!(initialized, Ok(ref value) if matches!(value.try_to::<bool>(), Ok(true))) {
            return Err("Rust initialization failed; object discarded".into());
        }
        let value = owner.to_variant();
        candidate.0.take();
        Ok(value)
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            godot_error!("Rust instantiate: {}", error);
            Variant::nil()
        }
        Err(error) => {
            godot_error!(
                "Rust instantiate panicked: {}",
                crate::runtime::panic_text(error.as_ref())
            );
            Variant::nil()
        }
    }
}

/// Explicit static dispatch, since ScriptExtension has no call_static virtual.
pub(crate) fn invoke_static(
    source: &RustScript,
    method: StringName,
    arguments: VarArray,
) -> Variant {
    let result = catch_unwind(AssertUnwindSafe(|| {
        checked_static(source, method, arguments)
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            godot_error!("Rust static call: {}", error);
            Variant::nil()
        }
        Err(error) => {
            godot_error!(
                "Rust static call panicked: {}",
                crate::runtime::panic_text(error.as_ref())
            );
            Variant::nil()
        }
    }
}

fn checked_static(
    source: &RustScript,
    method: StringName,
    arguments: VarArray,
) -> Result<Variant, GString> {
    if !source.is_valid() {
        return Err("Invalid Rust script".into());
    }
    let behavior = source
        .compiled_behavior()
        .ok_or_else(|| GString::from("Build Rust first"))?;
    if Engine::singleton().is_editor_hint() && !behavior.is_editor_tool() {
        return Err("Non-tool Rust statics cannot execute in the editor".into());
    }
    let name = method.to_string();
    let declaration = behavior
        .static_methods()
        .into_iter()
        .find(|item| item.name == name)
        .ok_or_else(|| GString::from("Undeclared Rust static method"))?;
    let input = arguments.iter_shared().collect::<Vec<_>>();
    let args = self::arguments(behavior.as_ref(), &declaration, &input)?;
    let refs = args.iter().collect::<Vec<_>>();
    behavior
        .call_static(&name, &refs)
        .ok_or_else(|| GString::from("Rust static method returned no result"))
}

/// Ordinary extension-class bridge consumed only by the optional engine ABI.
/// The engine declares success/error separately from a legitimate nil result.
pub(crate) fn native_static_bridge(
    source: &RustScript,
    method: StringName,
    arguments: VarArray,
) -> godot::builtin::VarDictionary {
    let mut result = godot::builtin::VarDictionary::new();
    result.set("error", 1_i64);
    if !crate::native_profile::statics() || !godot::init::is_main_thread() {
        return result;
    }
    let value = catch_unwind(AssertUnwindSafe(|| {
        if method == StringName::from("new") {
            let value = instantiate(source.to_gd(), arguments);
            if value.is_nil() {
                Err(GString::from("Rust construction failed"))
            } else {
                Ok(value)
            }
        } else {
            checked_static(source, method, arguments)
        }
    }));
    match value {
        Ok(Ok(value)) => {
            result.set("error", 0_i64);
            result.set("value", &value);
        }
        Ok(Err(error)) => {
            result.set("error", 2_i64);
            godot_error!("Rust static call: {}", error);
        }
        Err(error) => {
            godot_error!(
                "Rust static call panicked: {}",
                crate::debug::panic_text(error.as_ref())
            );
        }
    }
    result
}

pub(crate) fn get_static_method_list(source: &RustScript) -> Array<AnyDictionary> {
    let mut result = Array::new();
    if let Some(behavior) = source.compiled_behavior() {
        for method in behavior.static_methods() {
            let mut info = crate::script::describe_method(behavior.as_ref(), &method)
                .try_cast_var_dictionary()
                .expect("untyped metadata");
            info.set(
                "flags",
                godot::register::info::MethodFlags::STATIC.ord() as i64,
            );
            result.push(info.upcast_any_dictionary());
        }
    }
    result
}

#[cfg(test)]
mod constructor_compatibility {
    use super::*;
    struct Legacy;
    impl RustObjectScript for Legacy {
        fn method_argument_types(&self, _name: &str) -> Vec<VariantType> {
            panic!("Unrelated legacy types must not be queried");
        }
        fn method_default_arguments(&self, _name: &str) -> Vec<Variant> {
            panic!("Unrelated legacy defaults must not be queried");
        }
    }
    #[test]
    fn zero_argument_initialization_does_not_query_unrelated_defaults() {
        assert!(
            arguments(
                &Legacy,
                &ScriptMethod {
                    name: "_init",
                    arguments: &[]
                },
                &[]
            )
            .unwrap()
            .is_empty()
        );
    }
}
