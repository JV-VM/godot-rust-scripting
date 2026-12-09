use godot::classes::{Object, Script, ScriptLanguage};
use godot::prelude::*;
use godot::sys::{self, GodotFfi};

unsafe extern "C" {
    fn probe_packet(peer: sys::GDExtensionObjectPtr) -> i32;
    fn probe_multiplayer_size(peer: sys::GDExtensionObjectPtr) -> i32;
    fn probe_multiplayer_server(peer: sys::GDExtensionObjectPtr) -> bool;
    fn probe_webrtc(peer: sys::GDExtensionObjectPtr) -> i32;
    fn probe_rename_blend_shape(
        mesh: sys::GDExtensionObjectPtr,
        index: i32,
        name: sys::GDExtensionConstTypePtr,
    );
    fn probe_openxr_bytes(
        modifier: sys::GDExtensionObjectPtr,
        out: sys::GDExtensionUninitializedTypePtr,
    );
    fn probe_import_active(query: sys::GDExtensionObjectPtr) -> bool;
    fn probe_import_query(query: sys::GDExtensionObjectPtr) -> bool;
    fn probe_import_extensions(
        query: sys::GDExtensionObjectPtr,
        out: sys::GDExtensionUninitializedTypePtr,
    );
    fn probe_2d_bias(server: sys::GDExtensionObjectPtr, shape: sys::GDExtensionConstTypePtr)
    -> f32;
    fn probe_2d_get_depth(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
    ) -> f32;
    fn probe_2d_set_depth(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
        value: f32,
    );
    fn probe_3d_bias(server: sys::GDExtensionObjectPtr, shape: sys::GDExtensionConstTypePtr)
    -> f32;
    fn probe_3d_get_depth(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
    ) -> f32;
    fn probe_3d_set_depth(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
        value: f32,
    );
    fn probe_3d_get_flags(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
    ) -> u32;
    fn probe_3d_set_flags(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
        value: u32,
    );
    fn probe_3d_simple_hinge(
        server: sys::GDExtensionObjectPtr,
        joint: sys::GDExtensionConstTypePtr,
        a: sys::GDExtensionConstTypePtr,
        b: sys::GDExtensionConstTypePtr,
    );
    fn probe_2d_body_collide_shape(
        server: sys::GDExtensionObjectPtr,
        body: sys::GDExtensionConstTypePtr,
        shape: sys::GDExtensionConstTypePtr,
        pairs: *mut f32,
        max: i32,
    ) -> i32;
    fn probe_2d_shape_collide(
        server: sys::GDExtensionObjectPtr,
        a: sys::GDExtensionConstTypePtr,
        b: sys::GDExtensionConstTypePtr,
        pairs: *mut f32,
        max: i32,
    ) -> i32;
    fn probe_has_placeholder(owner: sys::GDExtensionObjectPtr) -> i32;
    fn probe_placeholder_fallback(script: sys::GDExtensionObjectPtr) -> bool;
    fn probe_external_editor(
        language: sys::GDExtensionObjectPtr,
        script: sys::GDExtensionObjectPtr,
        setter: unsafe extern "C" fn(sys::GDExtensionRefPtr, sys::GDExtensionObjectPtr),
        line: i32,
        col: i32,
    ) -> i32;
}

#[derive(GodotClass)]
#[class(base = RefCounted, tool, init)]
struct RustNativeContractClient;

fn native(object: &Gd<Object>, name: &str) -> sys::GDExtensionObjectPtr {
    assert!(object.is_class(name));
    object.obj_sys()
}

#[godot_api]
impl RustNativeContractClient {
    #[func]
    fn packet(&self, object: Gd<Object>) -> i64 {
        i64::from(unsafe { probe_packet(native(&object, "PacketPeerExtension")) })
    }

    #[func]
    fn multiplayer_size(&self, object: Gd<Object>) -> i64 {
        i64::from(unsafe { probe_multiplayer_size(native(&object, "MultiplayerPeerExtension")) })
    }

    #[func]
    fn multiplayer_server(&self, object: Gd<Object>) -> bool {
        unsafe { probe_multiplayer_server(native(&object, "MultiplayerPeerExtension")) }
    }

    #[func]
    fn webrtc(&self, object: Gd<Object>) -> i64 {
        i64::from(unsafe { probe_webrtc(native(&object, "WebRTCDataChannelExtension")) })
    }

    #[func]
    fn rename_mesh(&self, object: Gd<Object>, index: i32, name: StringName) {
        unsafe { probe_rename_blend_shape(native(&object, "Mesh"), index, name.sys()) }
    }

    #[func]
    fn openxr_bytes(&self, object: Gd<Object>) -> PackedByteArray {
        let modifier = native(&object, "OpenXRBindingModifier");
        unsafe { PackedByteArray::new_with_uninit(|out| probe_openxr_bytes(modifier, out)) }
    }

    #[func]
    fn import_active(&self, object: Gd<Object>) -> bool {
        unsafe { probe_import_active(native(&object, "EditorFileSystemImportFormatSupportQuery")) }
    }

    #[func]
    fn import_query(&self, object: Gd<Object>) -> bool {
        unsafe { probe_import_query(native(&object, "EditorFileSystemImportFormatSupportQuery")) }
    }

    #[func]
    fn import_extensions(&self, object: Gd<Object>) -> PackedStringArray {
        let ptr = native(&object, "EditorFileSystemImportFormatSupportQuery");
        unsafe { PackedStringArray::new_with_uninit(|out| probe_import_extensions(ptr, out)) }
    }

    #[func]
    fn bias_2d(&self, object: Gd<Object>, shape: Rid) -> f32 {
        unsafe { probe_2d_bias(native(&object, "PhysicsServer2DExtension"), shape.sys()) }
    }

    #[func]
    fn depth_2d(&self, object: Gd<Object>, body: Rid) -> f32 {
        unsafe { probe_2d_get_depth(native(&object, "PhysicsServer2DExtension"), body.sys()) }
    }

    #[func]
    fn set_depth_2d(&self, object: Gd<Object>, body: Rid, value: f32) {
        unsafe {
            probe_2d_set_depth(
                native(&object, "PhysicsServer2DExtension"),
                body.sys(),
                value,
            )
        }
    }

    #[func]
    fn bias_3d(&self, object: Gd<Object>, shape: Rid) -> f32 {
        unsafe { probe_3d_bias(native(&object, "PhysicsServer3DExtension"), shape.sys()) }
    }

    #[func]
    fn depth_3d(&self, object: Gd<Object>, body: Rid) -> f32 {
        unsafe { probe_3d_get_depth(native(&object, "PhysicsServer3DExtension"), body.sys()) }
    }

    #[func]
    fn set_depth_3d(&self, object: Gd<Object>, body: Rid, value: f32) {
        unsafe {
            probe_3d_set_depth(
                native(&object, "PhysicsServer3DExtension"),
                body.sys(),
                value,
            )
        }
    }

    #[func]
    fn flags_3d(&self, object: Gd<Object>, body: Rid) -> i64 {
        i64::from(unsafe {
            probe_3d_get_flags(native(&object, "PhysicsServer3DExtension"), body.sys())
        })
    }

    #[func]
    fn set_flags_3d(&self, object: Gd<Object>, body: Rid, value: u32) {
        unsafe {
            probe_3d_set_flags(
                native(&object, "PhysicsServer3DExtension"),
                body.sys(),
                value,
            )
        }
    }

    #[func]
    fn hinge_3d(&self, object: Gd<Object>, joint: Rid, a: Rid, b: Rid) {
        unsafe {
            probe_3d_simple_hinge(
                native(&object, "PhysicsServer3DExtension"),
                joint.sys(),
                a.sys(),
                b.sys(),
            )
        }
    }

    /// Returns [count, pair floats...] using a 2-pair capacity; count < 0 means no hit.
    #[func]
    fn body_collide_shape_2d(&self, object: Gd<Object>, body: Rid, shape: Rid) -> PackedFloat32Array {
        let mut pairs = [f32::NAN; 8];
        let count = unsafe {
            probe_2d_body_collide_shape(
                native(&object, "RustPhysicsServer2D"),
                body.sys(),
                shape.sys(),
                pairs.as_mut_ptr(),
                2,
            )
        };
        std::iter::once(count as f32).chain(pairs).collect()
    }

    #[func]
    fn shape_collide_2d(&self, object: Gd<Object>, a: Rid, b: Rid) -> PackedFloat32Array {
        let mut pairs = [f32::NAN; 8];
        let count = unsafe {
            probe_2d_shape_collide(native(&object, "RustPhysicsServer2D"), a.sys(), b.sys(), pairs.as_mut_ptr(), 2)
        };
        std::iter::once(count as f32).chain(pairs).collect()
    }

    #[func]
    fn instance_kind(&self, owner: Gd<Object>) -> i32 {
        unsafe { probe_has_placeholder(owner.obj_sys()) }
    }

    #[func]
    fn permits_fallback(&self, script: Gd<Script>) -> bool {
        unsafe { probe_placeholder_fallback(script.obj_sys()) }
    }

    #[func]
    fn external_editor(
        &self,
        language: Gd<ScriptLanguage>,
        script: Gd<Script>,
        line: i32,
        col: i32,
    ) -> i32 {
        unsafe {
            probe_external_editor(
                language.obj_sys(),
                script.obj_sys(),
                sys::interface_fn!(ref_set_object),
                line,
                col,
            )
        }
    }
}
