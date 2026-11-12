//! Ordered, owned Inspector metadata, shared by reflection, serialization and snapshots.
use crate::bridge::RustObjectScript;
use godot::{
    prelude::*,
    register::info::{PropertyInfo, PropertyUsageFlags},
};
use std::collections::HashMap;

pub(crate) fn is_value(info: &PropertyInfo) -> bool {
    let separators = PropertyUsageFlags::CATEGORY.ord()
        | PropertyUsageFlags::GROUP.ord()
        | PropertyUsageFlags::SUBGROUP.ord();
    info.usage.ord() & separators == 0
}

pub(crate) fn list(behavior: &(impl RustObjectScript + ?Sized)) -> Vec<PropertyInfo> {
    let mut properties = Vec::new();
    for property in behavior.exported_properties() {
        let mut info = behavior.property_info(property.name).unwrap_or_else(|| {
            let mut info = PropertyInfo::new_var::<Variant>(property.name);
            info.variant_type = behavior
                .property_type(property.name)
                .unwrap_or_else(|| property.default.get_type());
            info.usage = PropertyUsageFlags::DEFAULT;
            info
        });
        info.property_name = property.name.into();
        properties.push(info);
    }
    for property in behavior.dynamic_properties() {
        if let Some(index) = properties.iter().position(|old| {
            is_value(old) && is_value(&property) && old.property_name == property.property_name
        }) {
            properties[index] = property;
        } else {
            properties.push(property);
        }
    }
    properties
}
pub(crate) fn defaults(
    behavior: &(impl RustObjectScript + ?Sized),
    properties: &[PropertyInfo],
) -> HashMap<StringName, Variant> {
    properties
        .iter()
        .filter(|info| is_value(info))
        .filter_map(|info| {
            behavior
                .property_revert(&info.property_name.to_string())
                .map(|value| (info.property_name.clone(), value))
        })
        .collect()
}
pub(crate) fn values(
    behavior: &(impl RustObjectScript + ?Sized),
    properties: &[PropertyInfo],
    storage_only: bool,
) -> Vec<(StringName, Variant)> {
    properties
        .iter()
        .filter(|info| is_value(info))
        .filter(|info| !storage_only || (info.usage.ord() & PropertyUsageFlags::STORAGE.ord()) != 0)
        .filter_map(|info| {
            behavior
                .get_property(&info.property_name.to_string())
                .or_else(|| behavior.property_revert(&info.property_name.to_string()))
                .map(|value| (info.property_name.clone(), value))
        })
        .collect()
}
