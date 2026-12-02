//! Cold-path validation for explicitly declared native virtuals on the pinned engine.
//! Invocation uses the existing script method dispatcher, not another frame scheduler.
use crate::bridge::RustObjectScript;
use godot::{classes::ClassDb, prelude::*, register::info::PropertyInfo};
use serde_json::Value;
use std::{collections::HashMap, sync::OnceLock};

struct Class {
    parent: String,
    methods: HashMap<String, Value>,
}
fn catalog() -> &'static HashMap<String, Class> {
    static API: OnceLock<HashMap<String, Class>> = OnceLock::new();
    API.get_or_init(|| {
        let api: Value = serde_json::from_str(include_str!("../../ci/script-api.json"))
            .expect("pinned script API");
        api["classes"]
            .as_array()
            .expect("classes")
            .iter()
            .map(|class| {
                let methods = class["methods"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|m| (m["name"].as_str().unwrap().to_owned(), m.clone()))
                    .collect();
                (
                    class["name"].as_str().unwrap().to_owned(),
                    Class {
                        parent: class["inherits"].as_str().unwrap_or("Object").into(),
                        methods,
                    },
                )
            })
            .collect()
    })
}
fn signature(base: &str, name: &str) -> Option<&'static Value> {
    let api = catalog();
    let mut current = base.to_owned();
    for _ in 0..128 {
        if let Some(class) = api.get(&current) {
            if let Some(method) = class.methods.get(name) {
                return Some(method);
            }
            current = class.parent.clone();
        } else {
            let parent = ClassDb::singleton()
                .get_parent_class(&StringName::from(current.as_str()))
                .to_string();
            if parent.is_empty() || parent == current {
                return None;
            }
            current = parent;
        }
        if current.is_empty() {
            return None;
        }
    }
    None
}
fn kind(name: &str) -> Option<VariantType> {
    use VariantType as V;
    Some(match name {
        "void" | "Variant" => V::NIL,
        "bool" => V::BOOL,
        "int" => V::INT,
        "float" => V::FLOAT,
        "String" => V::STRING,
        "Vector2" => V::VECTOR2,
        "Vector2i" => V::VECTOR2I,
        "Rect2" => V::RECT2,
        "Rect2i" => V::RECT2I,
        "Vector3" => V::VECTOR3,
        "Vector3i" => V::VECTOR3I,
        "Transform2D" => V::TRANSFORM2D,
        "Vector4" => V::VECTOR4,
        "Vector4i" => V::VECTOR4I,
        "Plane" => V::PLANE,
        "Quaternion" => V::QUATERNION,
        "AABB" => V::AABB,
        "Basis" => V::BASIS,
        "Transform3D" => V::TRANSFORM3D,
        "Projection" => V::PROJECTION,
        "Color" => V::COLOR,
        "StringName" => V::STRING_NAME,
        "NodePath" => V::NODE_PATH,
        "RID" => V::RID,
        "Callable" => V::CALLABLE,
        "Signal" => V::SIGNAL,
        "Dictionary" => V::DICTIONARY,
        "Array" => V::ARRAY,
        "PackedByteArray" => V::PACKED_BYTE_ARRAY,
        "PackedInt32Array" => V::PACKED_INT32_ARRAY,
        "PackedInt64Array" => V::PACKED_INT64_ARRAY,
        "PackedFloat32Array" => V::PACKED_FLOAT32_ARRAY,
        "PackedFloat64Array" => V::PACKED_FLOAT64_ARRAY,
        "PackedStringArray" => V::PACKED_STRING_ARRAY,
        "PackedVector2Array" => V::PACKED_VECTOR2_ARRAY,
        "PackedVector3Array" => V::PACKED_VECTOR3_ARRAY,
        "PackedColorArray" => V::PACKED_COLOR_ARRAY,
        "PackedVector4Array" => V::PACKED_VECTOR4_ARRAY,
        n if n.starts_with("enum::") || n.starts_with("bitfield::") => V::INT,
        n if n.starts_with("typedarray::") => V::ARRAY,
        n if n.starts_with("typeddictionary::") => V::DICTIONARY,
        n if n.contains('*') => return None,
        _ => V::OBJECT,
    })
}
fn compatible(expected: &str, actual: &PropertyInfo, output: bool) -> bool {
    if expected == "Variant" && output {
        return true;
    }
    if kind(expected) != Some(actual.variant_type) {
        return false;
    }
    if actual.variant_type != VariantType::OBJECT {
        return true;
    }
    let actual = if actual.class_name.is_empty() {
        StringName::from("Object")
    } else {
        actual.class_name.clone()
    };
    let expected = StringName::from(expected);
    if output {
        ClassDb::singleton().is_parent_class(&actual, &expected)
    } else {
        ClassDb::singleton().is_parent_class(&expected, &actual)
    }
}
/// These go through ScriptInstance's dedicated ABI/fast path, not dynamic methods.
const DEDICATED: &[&str] = &[
    "_init",
    "_ready",
    "_process",
    "_physics_process",
    "_enter_tree",
    "_exit_tree",
    "_input",
    "_unhandled_input",
    "_unhandled_key_input",
    "_gui_input",
    "_notification",
    "_get",
    "_set",
    "_get_property_list",
    "_property_can_revert",
    "_property_get_revert",
    "_validate_property",
    "_to_string",
];

pub(crate) fn errors(behavior: &dyn RustObjectScript, base: &StringName) -> Vec<String> {
    let names = behavior.native_virtuals();
    if names.is_empty() {
        return vec![];
    }
    let mut errors = vec![];
    for name in names {
        // Physics servers have a real native _init in addition to the script
        // constructor. The native engine invokes it after it chooses a server.
        let physics_init = name == "_init"
            && ["PhysicsServer2DExtension", "PhysicsServer3DExtension"]
                .iter()
                .any(|parent| ClassDb::singleton().is_parent_class(base, *parent));
        if !physics_init
            && DEDICATED.contains(&name)
            && (matches!(
                name,
                "_init"
                    | "_notification"
                    | "_get"
                    | "_set"
                    | "_get_property_list"
                    | "_property_can_revert"
                    | "_property_get_revert"
                    | "_validate_property"
                    | "_to_string"
            ) || ClassDb::singleton().is_parent_class(base, "Node"))
        {
            errors.push(format!("{name} has a dedicated RustObjectScript hook; use #[callback] and its documented trait signature"));
            continue;
        }
        let Some(native) = signature(&base.to_string(), name) else {
            errors.push(format!(
                "{name} is not a native virtual on {base} in Godot 4.7.2"
            ));
            continue;
        };
        let Some(args) = behavior.method_argument_info(name) else {
            errors.push(format!("{name} needs typed argument metadata"));
            continue;
        };
        let expected = native["arguments"].as_array().cloned().unwrap_or_default();
        if expected.len() != args.len() {
            errors.push(format!(
                "{name} expects {} native arguments, got {}",
                expected.len(),
                args.len()
            ));
            continue;
        }
        for (index, (native, arg)) in expected.iter().zip(&args).enumerate() {
            let ty = native["type"].as_str().unwrap_or("Variant");
            if !compatible(ty, arg, false) {
                errors.push(format!(
                    "{name} argument {} requires native {ty}",
                    index + 1
                ));
            }
        }
        if let Some(result) = behavior.method_return_info(name) {
            let expected = native["return_value"]["type"].as_str().unwrap_or("void");
            if !compatible(expected, &result, true) {
                errors.push(format!("{name} must return native {expected}"));
            }
        } else {
            errors.push(format!("{name} needs typed return metadata"))
        }
    }
    errors
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pinned_catalog_is_complete_and_not_a_handpicked_callback_subset() {
        let count: usize = catalog().values().map(|c| c.methods.len()).sum();
        assert_eq!(count, 1437);
        assert!(catalog()["Control"].methods.contains_key("_get_tooltip"));
        assert!(catalog()["Resource"].methods.contains_key("_reset_state"));
    }
}
