#include "core/io/packet_peer.h"
#include "core/object/script_instance.h"
#include "core/object/script_language.h"
#include "editor/file_system/editor_file_system.h"
#include "modules/openxr/action_map/openxr_binding_modifier.h"
#include "modules/webrtc/webrtc_data_channel.h"
#include "scene/main/multiplayer_peer.h"
#include "scene/resources/mesh.h"
#include "servers/physics_2d/physics_server_2d.h"
#include "servers/physics_3d/physics_server_3d.h"

#include <new>
// These types cross the disposable fixture's C ABI as Godot builtin pointers.
static_assert(sizeof(real_t) == 4);
static_assert(sizeof(RID) == 8);
static_assert(sizeof(StringName) == 8);
static_assert(sizeof(PackedStringArray) == 16);
static_assert(sizeof(PackedByteArray) == 16);

extern "C" {
int probe_packet(const PacketPeer *peer) { return peer->get_max_packet_size(); }
int probe_multiplayer_size(const MultiplayerPeer *peer) { return peer->get_max_packet_size(); }
bool probe_multiplayer_server(const MultiplayerPeer *peer) { return peer->is_server(); }
int probe_webrtc(const WebRTCDataChannel *peer) { return peer->get_max_packet_size(); }
void probe_rename_blend_shape(Mesh *mesh, int index, const StringName *name) {
    mesh->set_blend_shape_name(index, *name);
}
bool probe_import_active(const EditorFileSystemImportFormatSupportQuery *query) {
    return query->is_active();
}
bool probe_import_query(EditorFileSystemImportFormatSupportQuery *query) {
    return query->query();
}
void probe_import_extensions(const EditorFileSystemImportFormatSupportQuery *query, void *out) {
    new (out) Vector<String>(query->get_file_extensions());
}
float probe_2d_bias(const PhysicsServer2D *server, const RID *shape) {
    return server->shape_get_custom_solver_bias(*shape);
}
float probe_2d_get_depth(const PhysicsServer2D *server, const RID *body) {
    return server->body_get_contacts_reported_depth_threshold(*body);
}
void probe_2d_set_depth(PhysicsServer2D *server, const RID *body, float value) {
    server->body_set_contacts_reported_depth_threshold(*body, value);
}
float probe_3d_bias(const PhysicsServer3D *server, const RID *shape) {
    return server->shape_get_custom_solver_bias(*shape);
}
float probe_3d_get_depth(const PhysicsServer3D *server, const RID *body) {
    return server->body_get_contacts_reported_depth_threshold(*body);
}
void probe_3d_set_depth(PhysicsServer3D *server, const RID *body, float value) {
    server->body_set_contacts_reported_depth_threshold(*body, value);
}
uint32_t probe_3d_get_flags(const PhysicsServer3D *server, const RID *body) {
    return server->body_get_user_flags(*body);
}
void probe_3d_set_flags(PhysicsServer3D *server, const RID *body, uint32_t value) {
    server->body_set_user_flags(*body, value);
}
void probe_3d_simple_hinge(PhysicsServer3D *server, const RID *joint, const RID *a, const RID *b) {
    server->joint_make_hinge_simple(*joint, *a, Vector3(1, 2, 3), Vector3(0, 1, 0),
            *b, Vector3(4, 5, 6), Vector3(0, 0, 1));
}
// Contact-buffer callbacks of a script-backed physics server. These server
// methods are C++-only; the virtual call needs no engine symbols. Only
// constexpr transform constructors are used so the fixture stays self-contained.
int probe_2d_body_collide_shape(PhysicsServer2D *server, const RID *body, const RID *shape, real_t *pairs, int max) {
    int count = -1;
    bool hit = server->body_collide_shape(*body, 1, *shape, Transform2D(1, 0, 0, 1, 4, 0), Vector2(3, 0),
            reinterpret_cast<Vector2 *>(pairs), max, count);
    return hit ? count : -1 - count;
}
int probe_2d_shape_collide(PhysicsServer2D *server, const RID *a, const RID *b, real_t *pairs, int max) {
    int count = -1;
    bool hit = server->shape_collide(*a, Transform2D(1, 0, 0, 1, 0, 0), Vector2(1, 0), *b, Transform2D(1, 0, 0, 1, 2, 0),
            Vector2(), reinterpret_cast<Vector2 *>(pairs), max, count);
    return hit ? count : -1 - count;
}
int probe_has_placeholder(const Object *object) {
    ScriptInstance *instance = object->get_script_instance();
    return instance ? (instance->is_placeholder() ? 2 : 1) : 0;
}
bool probe_placeholder_fallback(const Script *script) {
    return script->is_placeholder_fallback_enabled();
}
int probe_external_editor(ScriptLanguage *language, Script *resource,
        void (*ref_set)(void *, void *), int line, int column) {
    alignas(Ref<Script>) unsigned char storage[sizeof(Ref<Script>)];
    Ref<Script> *borrow = new (storage) Ref<Script>();
    ref_set(borrow, resource);
    Error result = language->open_in_external_editor(*borrow, line, column);
    ref_set(borrow, nullptr);
    return result;
}
void probe_openxr_bytes(OpenXRBindingModifier *modifier, void *out) {
    new (out) PackedByteArray(modifier->get_ip_modification());
}
}
