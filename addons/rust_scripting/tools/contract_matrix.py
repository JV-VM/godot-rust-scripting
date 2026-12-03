#!/usr/bin/env python3
"""Inventory the pinned Godot script interfaces; absence/no-ops are not coverage."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ADDON = Path(__file__).resolve().parents[1]
SNAPSHOT = ADDON / 'ci/script-api.json'
MATRIX = ADDON / 'ci/script-contract-matrix.json'
DOC = ADDON / 'docs/SCRIPT_CONTRACT_MATRIX.md'
PROTOCOL = {
    'ScriptLanguageExtension': ('rust/src/lib.rs', 'IScriptLanguageExtension'),
    'ScriptExtension': ('rust/src/script.rs', 'IScriptExtension'),
    'ResourceFormatLoader': ('rust/src/format.rs', 'IResourceFormatLoader'),
    'ResourceFormatSaver': ('rust/src/format.rs', 'IResourceFormatSaver'),
    'EditorPlugin': ('plugin.gd', None),
}
ALIASES = {'_init': 'init_ext', '_debug_get_stack_level_instance': 'debug_get_stack_level_instance_rawptr',
           '_profiling_get_accumulated_data': 'profiling_get_accumulated_data_rawptr',
           '_profiling_get_frame_data': 'profiling_get_frame_data_rawptr',
           '_instance_create': 'instance_create_rawptr', '_placeholder_instance_create': 'placeholder_instance_create_rawptr'}
TYPED = {
    ('Node','_ready'): ('ready','tests/contracts_smoke.py'),
    ('Node','_process'): ('process','tests/batch_semantics_smoke.py'),
    ('Node','_physics_process'): ('physics_process','tests/runtime_campaign.py'),
    ('Node','_enter_tree'): ('enter_tree','tests/contracts_smoke.py'),
    ('Node','_exit_tree'): ('exit_tree','tests/contracts_smoke.py'),
    ('Node','_input'): ('input','tests/contracts_smoke.py'),
    ('Node','_unhandled_input'): ('unhandled_input','tests/contracts_smoke.py'),
    ('Node','_unhandled_key_input'): ('unhandled_key_input','tests/contracts_smoke.py'),
    ('CanvasItem','_draw'): ('draw','tests/runtime_contract_smoke.py'),
    ('Control','_gui_input'): ('gui_input','tests/contracts_smoke.py'),
    ('Control','_get_minimum_size'): ('get_minimum_size','tests/runtime_contract_smoke.py'),
    ('Control','_has_point'): ('has_point','tests/runtime_contract_smoke.py'),
    ('RigidBody2D','_integrate_forces'): ('integrate_forces_2d','tests/runtime_contract_smoke.py'),
    ('RigidBody3D','_integrate_forces'): ('integrate_forces_3d','tests/runtime_contract_smoke.py'),
    ('Node','_get_configuration_warnings'): ('get_configuration_warnings','tests/runtime_contract_smoke.py'),
    ('Resource','_setup_local_to_scene'): ('setup_local_to_scene','tests/runtime_contract_smoke.py'),
    ('CollisionObject2D','_input_event'): ('input_event_2d','tests/runtime_contract_smoke.py'),
    ('CollisionObject3D','_input_event'): ('input_event_3d','tests/runtime_contract_smoke.py'),
}
NATIVE_BUFFERS = {}
for dimension in [2, 3]:
    for method in ['intersect_ray', 'intersect_point', 'intersect_shape', 'cast_motion', 'collide_shape', 'rest_info']:
        NATIVE_BUFFERS[(f'PhysicsDirectSpaceState{dimension}DExtension', '_'+method)] = (
            'rust/src/native_spaces'+('_3d' if dimension == 3 else '')+'.rs', method+'_rawptr',
            'tests/native_space_smoke.py',
            f'Dedicated RustPhysicsSpace{dimension}D proxy with Arc<Send + Sync> query state, callback-scoped exclusion context, bounded initialized outputs and native real_t motion fractions. Attach scripts to this proxy base; generic Variant pointer declarations remain rejected. Collider pointer results require main. Native query, panic, detach/revision/destructor and inert-editor checks are separate from platform approval.')
for cls, method, api in [('AudioEffectInstance','_process','process_rawptr'), ('AudioStreamPlayback','_mix','mix_rawptr'), ('AudioStreamPlaybackResampled','_mix_resampled','mix_resampled_rawptr')]:
    NATIVE_BUFFERS[(cls,method)] = (
        'rust/src/native_audio.rs',api,'tests/native_audio_smoke.py',
        'Dedicated native instances/factory Resources own independent Send + Sync author state, without attached main-thread script instances. Callback-scoped input copies/bounded output initialize the silent tail, including panic. Actual AudioServer worker processing and native mix_audio/resampling are exercised. Resources are runtime configuration; reconstruct from separately persisted author settings. Generic Variant pointers remain rejected.')

SERVER_NOTE = ('Dedicated RustPhysicsServer{d}D proxy with an Arc<Send + Sync> ServerQueries{d}D endpoint and '
               'callback-scoped exclusion context. The proxy writes validated, bounded, fully initialized results; a null '
               'result pointer is accepted and invalid author answers report no travel. Every other server virtual stays on '
               'the attached script, with generated fallbacks that report a missing required method.')
for dimension, method, api in [(2, '_body_test_motion', 'test_motion'), (2, '_body_collide_shape', 'collide_body_shape'),
                               (2, '_shape_collide', 'collide_shapes'), (3, '_body_test_motion', 'test_motion')]:
    NATIVE_BUFFERS[(f'PhysicsServer{dimension}DExtension', method)] = (
        'rust/src/native_physics_server.rs', api, 'tests/native_cpp_contract_smoke.py', SERVER_NOTE.format(d=dimension))

NATIVE_BUFFERS[('MovieWriter', '_write_frame')] = (
    'rust/src/native_movie.rs', 'write_frame_rawptr', 'tests/native_movie_smoke.py',
    'Startup-registered MovieWriter with scoped initialized stereo PCM and native rendered Image. '
    'A failed author callback stops frame delivery and finalizes the capture at engine shutdown.')

ABI_METHODS = {'set_func':'set_property','get_func':'get_property','get_property_list_func':'get_property_list',
 'property_can_revert_func':'on_property_get_revert','property_get_revert_func':'on_property_get_revert',
 'get_owner_func':'get_owner','get_class_category_func':'get_class_category','get_property_state_func':'get_property_state','get_method_list_func':'get_method_list','get_property_type_func':'get_property_type',
 'has_method_func':'has_method','call_func':'call','notification_func':'on_notification','to_string_func':'to_string',
 'refcount_incremented_func':'on_refcount_incremented','refcount_decremented_func':'on_refcount_decremented',
 'get_script_func':'get_script','is_placeholder_func':'is_placeholder','get_language_func':'get_language',
 'get_fallback_func':'property_get_fallback','set_fallback_func':'property_set_fallback',
 'validate_property_func':'on_validate_property','get_method_argument_count_func':'get_method_argument_count'}

# Owner-accepted limits. They stay in the inventory with their original status
# and evidence plan, but no longer count as mandatory gaps. Each entry must name
# when and why the requirement was accepted as a limit; the release gate rejects
# any declared limit without that record and reports every limit it excludes.
TEXT_LIMIT = ('Text shaping returns a pointer to engine-retained glyph storage that must outlive the callback; a script-owned buffer cannot give that lifetime guarantee safely. Replacing the TextServer from script is out of scope; implement a TextServer as a GDExtension.')
DECLARED_LIMITS = {
    'EditorVCSInterface._get_line_diff': {
        'decided': '2026-12-02', 'decided_by': 'project owner',
        'reason': 'Godot 4.7.2 stock exposes no public caller: EditorVCSInterface lists only the _get_line_diff virtual, '
                  'with neither get_line_diff nor get_diff, so the editor diff path cannot be triggered or proven '
                  'without an engine change. The generic typed declaration remains available and unqualified.'},
    'feature.arbitrary-reentrancy': {
        'decided': '2026-12-02', 'decided_by': 'project owner',
        'reason': 'Synchronous GDScript-style reentrant mutation would need aliased mutable Rust state. The exclusive '
                  'behavior lease and the documented bounded/deferred reentrancy policy are the supported contract.'},
    'feature.native-default-arguments': {
        'decided': '2026-12-03', 'decided_by': 'project owner', 'scope': 'stock-engine',
        'reason': 'Official Godot 4.7.2 copies MethodInfo default arguments incorrectly, so native default metadata is '
                  'omitted. Defaults still apply through dispatch. The contracts-v1/v2 engine profiles implement and prove it.'},
    'feature.automatic-static-syntax': {
        'decided': '2026-12-03', 'decided_by': 'project owner', 'scope': 'stock-engine',
        'reason': 'Official Godot 4.7.2 has no ScriptExtension call_static hook for arbitrary names. Use '
                  'script.instantiate([...]) and script.invoke_static("name", [...]). The contracts-v1/v2 engine profiles '
                  'implement and prove Math.new() / Math.multiply(5) syntax.'},
    'feature.background-script-materialization': {
        'decided': '2026-12-03', 'decided_by': 'project owner',
        'reason': 'Rust behaviors own non-Send state, so attached behaviors and owners are created on the main thread. '
                  'Source loading and I/O run on bounded workers with a main-thread handoff; that is the supported contract.'},
    'TextServerExtension._shaped_text_get_glyphs': {'decided': '2026-12-03', 'decided_by': 'project owner', 'reason': TEXT_LIMIT},
    'TextServerExtension._shaped_text_get_ellipsis_glyphs': {'decided': '2026-12-03', 'decided_by': 'project owner', 'reason': TEXT_LIMIT},
    'TextServerExtension._shaped_text_sort_logical': {'decided': '2026-12-03', 'decided_by': 'project owner', 'reason': TEXT_LIMIT},
}
for _limit in DECLARED_LIMITS.values():
    _limit.setdefault('scope', 'all-profiles')


def methods(path: str, trait: str | None = None):
    source = (ADDON/path).read_text(encoding='utf-8')
    if trait:
        match = re.search(r'impl '+trait+r' for \w+\s*\{', source)
        if not match:return {}
        source = source[match.end():]
        next_impl = re.search(r'^impl |^#\[godot_api\]|^#\[derive', source, re.M)
        if next_impl:source = source[:next_impl.start()]
    pattern = r'^func (\w+)\(' if path.endswith('.gd') else r'^    (?:unsafe )?fn (\w+)\('
    return {m.group(1): path for m in re.finditer(pattern, source, re.M)}


def generate():
    snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    rows=[]
    for cls in snapshot['classes']:
        role = PROTOCOL.get(cls['name'])
        implemented = methods(*role) if role else {}
        for method in cls['methods']:
            name=method['name'];rust=ALIASES.get(name,name.lstrip('_'))
            key=f"{cls['name']}.{name}"
            row={'id':key,'signature':method,'engine_required':method.get('is_required',False),
                 'classification':'script_protocol' if role else 'native_virtual',
                 'requirement':'mandatory_protocol' if method.get('is_required') else 'optional_hook',
                 'status':'not_implemented','source':None,'rust_api':None,'tests':[],
                 'next_phase':'F04','note':'No audited typed/generic adapter is recorded; native forwarding is not claimed by inventory.'}
            if role:
                row['next_phase']='F02' if cls['name']=='EditorPlugin' else 'F03'
                if (name if role[0].endswith('.gd') else rust) in implemented:
                    row.update(status='implemented',source=role[0],rust_api=rust,
                               note='Source implementation exists; this inventory does not infer semantic validation from function presence.')
                if rust == 'debug_get_stack_level_instance_rawptr':
                    row.update(tests=['tests/debug_instance_smoke.py'],note='Exact SDK ScriptInstance pointer is associated with weak main-thread state and an owned serial/revision frame stamp. Detach, replacement, refresh, freed/queued owners and invalid levels resolve to null; actual self consumption is tested through the Godot TCP debugger.')
                if cls['name']=='ScriptLanguageExtension' and rust in {'init_ext','add_global_constant','add_named_global_constant','remove_named_global_constant','thread_enter','thread_exit','profiling_set_save_native_calls','debug_get_globals','get_public_functions','get_public_constants','get_public_annotations'}:
                    row.update(tests=['tests/language_contract_smoke.py'],note='Language services implement main-thread globals, balanced value-only thread context, bounded debugger globals and real catalogs. Native delivery is recorded separately; admin trait calls alone do not approve engine marshalling. Native-call profiling covers explicitly instrumented boundaries, not arbitrary Godot API calls.')
            if (cls['name'],name) in TYPED:
                hook,test=TYPED[(cls['name'],name)]
                row.update(status='implemented',source='rust/src/bridge.rs',rust_api=hook,tests=[test],next_phase='F04',
                           note='Typed hook exists. See SAFETY_WORKERS_CALLBACKS.md for actual engine-event versus direct-call evidence; no platform promotion inferred.')
            if not role and (cls['name'],name) not in TYPED:
                types=[a['type'] for a in method.get('arguments',[])]+[method.get('return_value',{}).get('type','void')]
                if any('*' in kind for kind in types):
                    row.update(status='blocked',note='Godot can marshal some native pointers as opaque integer Variants, but an address alone authenticates neither caller nor buffer lifetime. This plugin has no qualified buffer/thread/return-storage contract for this interface; generic safe Variant dispatch must reject it until a dedicated binding/engine path is implemented and tested.')
                else:
                    row.update(status='implemented',source='rust/src/native_virtuals.rs',rust_api='#[virtual_method]',note='Generic typed declaration validates the pinned native signature/base and uses existing guarded Variant dispatch. Actual native delivery, threading and instantiability must be qualified per class; this is not blanket callback validation.')
                if (cls['name'],name) in [('Control','_get_tooltip'),('Resource','_reset_state'),('AnimationNode','_process')]:row['tests']=['tests/native_runtime_smoke.py']
            if (cls['name'],name) in NATIVE_BUFFERS:
                source,api,test,note=NATIVE_BUFFERS[(cls['name'],name)]
                row.update(status='implemented',source=source,rust_api=api,tests=[test],note=note)
            rows.append(row)
    for member in snapshot['script_instance']['members']:
        name=member['name'];method=ABI_METHODS.get(name)
        row={'id':'ScriptInstanceInfo3.'+name,'signature':member,'engine_required':True,
             'classification':'script_instance_abi','requirement':'mandatory_protocol','status':'implemented',
             'source':'rust/src/script.rs' if method else 'godot-core =0.5.5 / obj/script.rs',
             'rust_api':method or 'framework-managed','tests':['tests/runtime_contract_smoke.py'],
             'next_phase':'F04','note':'ABI managed by pinned bindings; project policy is audited separately from low-level allocation callbacks.'}
        if method in ['get_owner','get_class_category']:
            row.update(tests=['tests/persistence_editor_smoke.py'],note='Weak owner ID resolution and owned script category metadata, guarded to main; native Inspector/scene lifetimes are exercised by the editor campaign.')
        if method=='on_refcount_incremented':row['note']='Intentional empty increment hook; decremented/free own release policy. Requires lifecycle evidence, not a no-op coverage claim.'
        rows.append(row)
    features=[
      ('native-default-arguments','blocked','F03','Godot 4.7 MethodInfo ABI limitation; dictionary metadata + dispatch fallback is not native default metadata parity.'),
      ('automatic-static-syntax','blocked','F03','ScriptExtension has no call_static hook for arbitrary names; explicit invoke_static and typed static declarations exist. Native named-class syntax requires an engine/binding contract.'),
      ('embedded-rust-scripts','implemented','F03','Built-in Rust sources persist in text/binary containers, are discovered in fresh binary-only installations by bounded non-executing readers, and compile into keyed/source factories. Embedded author buffers have original-source LSP mapping, completion/diagnostics/navigation/refactors, undo and native scene saving. Binary decoding is limited to pinned formats 3–6 and 64 MiB; native changes still require a new process.'),
      ('native-debug-locals','implemented','F07','Linux/GDB stacks, scopes, structs/enums/containers and workers use iteration_smoke. Owned LLDB DAP adds Windows/macOS source breakpoints, locals, read-only field reads, worker selection and dock/shutdown probes. Every backend requires source-bound native evidence; snapshots remain fallback.'),
      ('thread-group-dispatch','implemented','F04','Opt-in Arc<ParallelScript: Send + Sync> endpoints run process/physics in actual SceneTree sub-thread groups with owned scalar main-thread commands, exact generation cancellation and individual fallback when batching is enabled. Legacy behavior/methods and owner materialization remain main-thread-bound; arbitrary threaded ScriptInstance parity is not claimed. Scope closed 2026-12-03 by the project owner: the opt-in ParallelScript endpoint contract is the supported workflow; legacy behaviors stay main-thread.'),
      ('background-script-materialization','blocked','F05','Source-only resources/previews and bounded WorkerThreadPool I/O with main handoff are implemented. Attached behavior/owner creation still requires main; arbitrary native threaded object materialization remains blocked.'),
      ('arbitrary-reentrancy','blocked','F04','Exclusive Rust behavior lease; documented bounded/deferred policy differs from synchronous GDScript mutation.'),
      ('native-hot-reload','not_implemented','R1','Text reload does not replace machine code; restart workflow remains supported.'),
      ('web-export','not_implemented','R2','Separate upstream and browser viability; no support claim.'),
      ('guarded-export-bundles','implemented','F09','Public Rust Tools export uses staged output, atomic bundle publication and recoverable multi-file CLI publication. The stock EditorExportPlugin hook cannot cancel the engine exporter and remains a separate, unqualified path.'),
      ('stable-release-gate','implemented','F10','Source-bound platform, contract and independent human acceptance policy. A gate implementation is not stable release approval; open mandatory gaps block promotion.'),
      ('windows-qualification','implemented','F09','Native Windows x86_64 qualification of the canonical ZIP, including rendered editor, live staging, upgrade/rollback, debugger and guarded exports.'),
      ('macos-qualification','implemented','F09','Native macOS ARM64 qualification runner. macOS support is deferred and requires an independent campaign when announced.'),
      ('signal-handler-generation','implemented','F03','Native Signals dock generates rust_handlers blocks for typed adapters; a new build supplies direct typed dispatch. Legacy adapters can connect existing reflected methods.'),
      ('resource-operation-edits','implemented','F06','Previewed LSP create/rename/delete and ordered text edits use recoverable source transactions and native editor undo/redo. Official/v1 profiles still guard attached/UID-bearing moves. Optional contracts-v2 prepares cancellable ordered moves/permutations, cyclic .rustgraph dependency rewrites, bounded unreferenced deletions, autoload and GDScript/Rust-parent/shader reference edits off-thread, revalidates sources/UIDs/references/settings/buffers before publication, and journals native dependencies/cache identities for exact undo/redo. Live/referenced deletions, arbitrary dynamic references/custom loaders and unsaved affected buffers remain guarded. Scope closed 2026-12-03 by the project owner: the official profile supports guarded create/rename/delete and ordered text edits with native undo/redo; contracts-v2 adds the bounded native moves above. Guarded cases are documented limits, not pending work.'),
      ('uid-resource-moves','implemented','F05','Atomic source/UID sidecar writes, native FileSystem rename/dependency updates, cold loaded-path reconciliation and compiled UID mapping. Pure modules remain Cargo files.'),
      ('typed-authoring','implemented','F03','Typed fields/methods/defaults/signals/constants/constructors and checked owner injection; legacy traits retained. Type errors retain author-source line/script-map correspondence.'),
      ('signal-futures','implemented','F04','Main-thread weak-provider signal future with emission/freed/cancel/owner-shutdown cleanup; no live Gd crosses workers.'),
      ('inert-editor-storage','implemented','F05','Non-tool/placeholder field storage avoids user getters/setters/constructors; metadata/default/conversion providers must be pure.'),
      ('async-source-handoff','implemented','F05','Bounded, cancellable Godot worker I/O returns owned UTF-8. Main materializes cold source or reuses matching cached identity; conflicting source is rejected and native object creation is separate.'),
      ('cyclic-resource-persistence','implemented','F05','Explicit .rustgraph native saver/loader preserves mixed plain/scripted Resource identity, root/back references, dynamic Resource metadata and typed/shared/self-cyclic containers by two-phase allocation/linking. Rejects orphan nodes and unsupported live runtime values; publication preserves old bytes on write failure. Native .tres/.res remain limited. Embedded UIDs persist across saves and resolve after editor import. Selected-resource export includes the graph loader and codec. Editor FileSystem renames update dependencies and preserve the UID. The duplicate operation assigns a fresh UID, with explicit cycle release in the fixture. Inspector/undo, scene-local duplication and threaded materialization remain open. Scope closed 2026-12-03 by the project owner: .rustgraph persistence is the supported cyclic workflow. Native .tres/.res cycles share the engine limitation with GDScript; Inspector undo, scene-local duplication and threaded materialization are documented limits.'),
      ('safe-workspace-edits','implemented','F02','Guarded text edits use pre-request snapshots, multi-file preview and native grouped undo. Resource operations add disk snapshots, recoverable source journals, conflict refusal and source-file undo/redo; attached moves/removals remain in native FileSystem.'),
      ('native-export-platform','implemented','F09','Rust (transactional) registers a public EditorExportPlatformExtension in Project > Export and delegates an ordinary native preset through guarded ZIP publication. Unmodified stock presets remain a separate unqualified cancellation path.'),
      ('async-editor-actions','implemented','F02','Ticket/poll/cancel for definition, hover, references, rename and code actions; bounded retry of ContentModified and nonblocking analyzer restart.'),
    ]
    desktop_profiles = {'windows-qualification': 'windows-x86_64', 'macos-qualification': 'macos-arm64'}
    for name,status,phase,note in features:
        row = {'id':'feature.'+name,'classification':'feature','requirement':'research' if phase.startswith('R') else 'mandatory_workflow',
               'status':status,'source':'docs/NATIVE_INTEGRATION_PLAN.md','rust_api':None,'tests':[], 'next_phase':phase,'note':note}
        if name in desktop_profiles:
            row['required_profiles'] = [desktop_profiles[name]]
        rows.append(row)
    for row in rows:
        row['implementation_owner']=row['source'] or (PROTOCOL.get(row['id'].split('.')[0],('rust/src/class_callbacks.rs',None))[0])
        row['verification_plan']={
            'case_id':'contract.'+row['id'],
            'phase':row['next_phase'],
            'steps':['Trigger the actual engine/editor event for this interface; direct invocation alone does not prove native delivery.',
                     'Check signature, result/state/ordering and wrong-type/lifetime failure paths in a disposable project.',
                     'Record profile, source hash and probe result before setting validated status.'],
            'existing_probes':row['tests']}
        if row['id'] in ['feature.safe-workspace-edits','feature.async-editor-actions']:
            row.update(source='rust_editor_actions.gd',tests=['tests/editor_actions_smoke.py'])
            row['verification_plan']['existing_probes']=row['tests']
    desktop_probes = ['tests/desktop_campaign.py', 'tests/native_dap_smoke.py', 'tests/guarded_export_smoke.py']
    probes={'windows-qualification':desktop_probes,'macos-qualification':desktop_probes,'native-debug-locals':['tests/iteration_smoke.py','tests/native_dap_smoke.py'],'typed-authoring':['tests/authoring_smoke.py'],'signal-handler-generation':['tests/persistence_editor_smoke.py'],'uid-resource-moves':['tests/persistence_editor_smoke.py'],'inert-editor-storage':['tests/persistence_editor_smoke.py'],'async-source-handoff':['tests/persistence_smoke.py'],'cyclic-resource-persistence':['tests/persistence_smoke.py','tests/resource_graph_smoke.py'],'signal-futures':['tests/native_runtime_smoke.py'],'thread-group-dispatch':['tests/parallel_group_smoke.py']}
    probes.update({'embedded-rust-scripts':['tests/language_contract_smoke.py','tests/embedded_binary_smoke.py','tests/embedded_editor_smoke.py'],'resource-operation-edits':['tests/resource_edits_smoke.py','tests/native_resource_edits_smoke.py','tests/test_native_workspace_transaction.py'],'native-export-platform':['tests/native_export_smoke.py']})
    for row in rows:
        feature=row['id'].removeprefix('feature.')
        if feature in probes:
            row['tests']=probes[feature];row['verification_plan']['existing_probes']=row['tests']
        if row['classification']=='script_instance_abi':
            row['tests']=sorted(set(row['tests']+['tests/core_contract_smoke.py']+(['tests/core_remaining_smoke.py'] if row['id'] in ['ScriptInstanceInfo3.get_owner_func','ScriptInstanceInfo3.get_property_type_func','ScriptInstanceInfo3.get_language_func'] else [])))
            row['verification_plan']['existing_probes']=row['tests']
        if row['classification']=='native_virtual' and row['status']=='blocked' and row['engine_required']:
            row['tests']=sorted(set(row['tests']+['tests/native_buffer_guard_smoke.py']))
            row['verification_plan']['existing_probes']=row['tests']
            row['note']+=' The guard probe reproduces native 2D/3D opaque-integer delivery and checks individual signature refusals; refusal is not typed buffer implementation or approval.'
    by_id={row['id']:row for row in rows}
    for identity,limit in DECLARED_LIMITS.items():
        row=by_id[identity]
        row.update(requirement='declared_limit',limit={**limit,'requirement':row['requirement']})
        where=' on the official engine' if limit['scope']=='stock-engine' else ''
        row['note']+=' Declared limit'+where+' ('+limit['decided']+'): '+limit['reason']
    return {'schema':1,'engine':snapshot['engine'],'snapshot_sha256':hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest(),
            'evidence_policy':'Presence is implemented, never automatically validated. Each release needs source-bound evidence. Platform approval comes only from that candidate source/ZIP-bound readiness reports.',
            'rows':rows}


def render(value):
    rows=value['rows'];counts=Counter(r['status'] for r in rows)
    out=['# Script contract matrix — Godot 4.7.2','',
         'Generated by `python3 addons/rust_scripting/tools/contract_matrix.py`. The [machine-readable matrix](../ci/script-contract-matrix.json) contains every signature and classification. The [pinned API](../ci/script-api.json) comes from the qualified Godot executable and the pinned binding ABI; its hashes detect drift.','',
         '**An implementation is not validation.** No new platform or complete-parity claim follows from this inventory. `not_implemented` includes hooks without an audited adapter; optional hooks are distinct from mandatory protocol/workflow gaps. Native class forwarding still needs F04 evidence.','',
         f"Inventory: {len(rows)} rows; "+', '.join(f'{k}: {v}' for k,v in sorted(counts.items()))+'.','',
         '## Protocol interfaces','', '| ID | State | Source / API | Next |','| --- | --- | --- | --- |']
    for row in rows:
        if row['classification'] not in ['script_protocol','script_instance_abi']:continue
        out.append(f"| `{row['id']}` | {row['status']} | {row['source'] or '—'} / {row['rust_api'] or '—'} | {row['next_phase']} |")
    out += ['', '## Functional gaps and decisions','', '| ID | State | Phase | Decision / limit |','| --- | --- | --- | --- |']
    for row in rows:
        if row['classification']=='feature':out.append(f"| `{row['id']}` | {row['status']} | {row['next_phase']} | {row['note']} |")
    limits=[row for row in rows if row['requirement']=='declared_limit']
    out += ['', '## Declared limits','', 'Accepted by the project owner. These rows are excluded from mandatory coverage, never validated, and listed by the release gate.','', '`stock-engine` limits apply only to official Godot; an engine profile that implements the contract restores it as mandatory there.','', '| ID | Scope | Decided | Limit |','| --- | --- | --- | --- |']
    for row in limits:out.append(f"| `{row['id']}` | {row['limit']['scope']} | {row['limit']['decided']} | {row['limit']['reason']} |")
    out += ['', '## Required decisions','',
      '- Plug-in-owned adaptations must use public, version-matched APIs. Unsafe ABI fabrication is not a remedy for native defaults.',
      '- Any mandatory feature needing an engine/binding correction remains blocked until fixed and tested. A custom-engine profile must be declared separately.',
      '- Keep snapshots/deferred writes/main-thread guards documented rather than claiming unrestricted GDScript semantics.',
      '- Opt-in synchronized parallel endpoints have a separate thread-group contract. Legacy behavior still requires main; experimental batching falls back to native individual callbacks for parallel endpoints.',
      '- The full native virtual inventory is in JSON, including all unimplemented optional hooks, rather than silently excluding class families from the goal.',
      '', 'See the [execution plan](NATIVE_INTEGRATION_PLAN.md), [runtime contracts](SAFETY_WORKERS_CALLBACKS.md), [Inspector/debugger](INSPECTOR_DEBUGGER.md), and [release profile](../ci/release-profile.json).','']
    return '\n'.join(out)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');args=parser.parse_args()
    value=generate();text=json.dumps(value,indent=2,sort_keys=True)+'\n';doc=render(value)
    ids=[r['id'] for r in value['rows']]
    if len(ids)!=len(set(ids)):raise SystemExit('duplicate contract IDs')
    for row in value['rows']:
        for test in row['tests']:
            if not (ADDON/test).is_file():raise SystemExit('missing probe '+test)
    if args.check:
        if not MATRIX.exists() or MATRIX.read_text(encoding='utf-8')!=text or not DOC.exists() or DOC.read_text(encoding='utf-8')!=doc:raise SystemExit('contract inventory is stale; regenerate and review it')
    else:MATRIX.write_text(text, encoding='utf-8');DOC.write_text(doc, encoding='utf-8')
    print(len(ids),'contracts classified; source/ABI snapshot',value['snapshot_sha256'])


if __name__=='__main__':main()
