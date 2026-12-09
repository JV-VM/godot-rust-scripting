#!/usr/bin/env python3
"""Native desktop runner evidence; partial coverage never becomes platform support."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import zipfile
from qualification_common import Fixture,write_json
from object_export_smoke import SOURCE,PROBE
from desktop_lifecycle import editor_staging,installation_upgrade


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--previous-install-zip',required=True,type=Path)
    p.add_argument('--engine-record',type=Path,help='Run the contracts-v2 Linux profile with its matching native templates')
    a=p.parse_args()
    f=Fixture(a.output);os_name={'win32':'windows','darwin':'macos'}.get(sys.platform,'linux');arch='arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'x86_64'
    checks={};artifacts=[]
    try:
        policy=json.loads((f.addon/'ci/release-policy.json').read_text(encoding='utf-8'))
        profile=os_name+'-'+arch
        if a.engine_record:
            if profile!='linux-x86_64':
                raise RuntimeError('The contracts-v2 desktop runner requires native Linux x86_64')
            sys.path.insert(0,str(f.addon/'tools'))
            from engine_profiles import engine_spec, check_build_record
            a.engine_record=a.engine_record.resolve()
            record=json.loads(a.engine_record.read_text(encoding='utf-8'))
            profile+='-contracts-v2'
            f.provenance.update(
                engine_profile=record.get('profile'),engine_source_commit=record.get('source_commit'),
                engine_patch_sha256=record.get('patch_sha256'),
                engine_sha256=hashlib.sha256(Path(f.godot).read_bytes()).hexdigest(),
            )
            if not check_build_record(engine_spec(policy,profile),f.provenance,record):
                raise RuntimeError('The optional Godot editor and pinned build record differ')
            if f.provenance['godot']!=record['version']:
                raise RuntimeError('Unexpected optional Godot version')
            for mode in ('debug','release'):
                f.env['GODOT_EXPORT_'+mode.upper()+'_TEMPLATE']=record['templates'][mode]['binary']
            f.env['RUST_CONTRACTS_ENGINE_RECORD']=str(a.engine_record)
            shutil.copyfile(a.engine_record,f.root/'engine-build.json')
        f.write('reference.rs',SOURCE.replace('BASE','RefCounted'));f.write('data.rs',SOURCE.replace('BASE','Resource'));f.write('invalid.rs',SOURCE.replace('BASE','MissingRustBase'))
        f.write('node.rs',SOURCE.replace('BASE','Node').replace('impl RustObjectScript for Script {','impl RustObjectScript for Script {\nfn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){self.value+=1;}'))
        f.write('probe.gd',PROBE);f.write('main.tscn','[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://probe.gd" id="1"]\n[node name="Probe" type="Node"]\nscript=ExtResource("1")\n')
        f.config+='run/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\ntextures/vram_compression/import_etc2_astc=true\n';f.write('project.godot',f.config)
        print('DESKTOP bootstrap',flush=True);f.build();checks['bootstrap']=True
        text=f.run('native-runtime',[f.godot,'--headless','--path',str(f.project)])
        if 'RUST_OBJECT_EXPORT_PASS' not in text:raise RuntimeError('Desktop runtime probe did not complete')
        checks['callbacks-resources']=True
        preset='[preset.0]\nname="Desktop"\nplatform='+json.dumps({'windows':'Windows Desktop','macos':'macOS','linux':'Linux'}[os_name])+'\nrunnable=true\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture='+json.dumps(arch)+'\n'
        for mode in ['debug','release']:preset+='custom_template/'+mode+'='+json.dumps(f.env['GODOT_EXPORT_'+mode.upper()+'_TEMPLATE'])+'\n'
        if os_name=='macos':preset+='export/distribution_type=0\napplication/bundle_identifier="org.godot.rustvalidation.desktop"\ncodesign/codesign=1\n'
        f.write('export_presets.cfg',preset)
        f.write('project.godot',f.config+'\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
        # Smoke on a rendered editor is explicit; an unavailable window server
        # does not get replaced with a headless success flag.
        f.editor_probe('''@tool
extends EditorPlugin
func _enter_tree():call_deferred("run")
func run():
    for i in range(16):await get_tree().process_frame
    if DisplayServer.get_name()=="headless":push_error("Rendered display unavailable");get_tree().quit(1);return
    print("DESKTOP_RENDERED_PASS");get_tree().quit(0)
''')
        text=f.run('rendered-editor',[f.godot,'--editor','--path',str(f.project),'--rendering-method','gl_compatibility','--audio-driver','Dummy'],timeout=120)
        if 'SCRIPT ERROR:' in text or '\nERROR:' in text or 'DESKTOP_RENDERED_PASS' not in text:raise RuntimeError('Rendered editor reported errors: '+text[-5000:])
        checks['rendered-editor']=True
        f.write('project.godot',f.config+'\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n')
        # Child fixtures consume the same canonical source ZIP, never a separate
        # checkout-derived snapshot. Each child keeps its own raw evidence.
        canonical_env={**f.env,'RUST_QUALIFICATION_ARCHIVE':str(f.archive),
                       'RUST_QUALIFICATION_ARCHIVE_SHA256':f.provenance['archive_sha256']}
        debugger = ('iteration_smoke.py', []) if a.engine_record else ('native_dap_smoke.py', ['--gui'])
        for name,script,extra in [('native-debugger',*debugger),('guarded-export','guarded_export_smoke.py',['--gui'])]:
            print('DESKTOP',name,flush=True)
            f.run(name,[sys.executable,str(Path(__file__).parent/script),'--output',str(f.root/name),*extra],
                  timeout=1200,env=canonical_env)
            report=json.loads((f.root/name/'result.json').read_text(encoding='utf-8'))
            if report.get('status')!='pass' or report.get('provenance',{}).get('archive_sha256')!=f.provenance['archive_sha256']:raise RuntimeError(name+': source-bound checks did not pass')
            if name=='native-debugger':checks[name]=True
            else:checks.update(report['checks'])
        if a.engine_record:
            for name,script,extra in [
                ('native-profile','native_profile_smoke.py',['--profile','contracts-v2','--export']),
                ('native-resource-edits','native_resource_edits_smoke.py',[]),
                ('workspace-operations','workspace_operations_smoke.py',[]),
                ('workspace-async','workspace_async_smoke.py',[]),
            ]:
                print('DESKTOP',name,flush=True)
                f.run(name,[sys.executable,str(Path(__file__).parent/script),'--output',str(f.root/name),
                            '--engine-record',str(a.engine_record),*extra],timeout=1200,env=canonical_env)
        for mode in ['debug','release']:
            print('DESKTOP export-'+mode,flush=True)
            bundle=f.root/(mode+'.zip')
            command=[sys.executable,str(f.addon/'tools/export_game.py'),'--godot',f.godot,'--project',str(f.project),'--os',os_name,'--arch',arch,'--preset','Desktop','--output',str(bundle),'--bundle']
            if mode=='debug':command.append('--debug')
            f.run(mode+'-export',command,timeout=900)
            target=f.root/(mode+'-unpacked');target.mkdir()
            with zipfile.ZipFile(bundle) as archive:
                archive.extractall(target)
                if os.name!='nt':
                    for info in archive.infolist():
                        path=target/info.filename
                        if path.is_file():path.chmod((info.external_attr>>16)&0o777 or 0o644)
            binary=next(target.glob('game.app/Contents/MacOS/*')) if os_name=='macos' else target/('game.exe' if os_name=='windows' else 'game.x86_64')
            text=f.run(mode+'-runtime',[str(binary),'--headless'],env={**f.env,'PATH':os.environ.get('SystemRoot','C:/Windows')+'/System32' if os_name=='windows' else '/usr/bin:/bin'},timeout=120)
            if 'RUST_OBJECT_EXPORT_PASS' not in text:raise RuntimeError('Exported game failed '+mode)
            checks['export-'+mode]=True
            artifacts.append({'name':bundle.name,'bytes':bundle.stat().st_size,'sha256':hashlib.sha256(bundle.read_bytes()).hexdigest()})
        print('DESKTOP live-build/upgrade/rollback',flush=True)
        lifecycle=editor_staging(f,(f.project/'node.rs').read_text(encoding='utf-8'))
        upgrade=installation_upgrade(f,a.previous_install_zip)
        checks['upgrade']=True;checks['rollback']=True
        required=policy['profiles'][profile]['required']
        missing=[name for name in required if checks.get(name) is not True]
        if missing:raise RuntimeError('Incomplete native profile: '+str(missing))
        result={'schema':1,'status':'pass','source_sha':os.environ.get('GITHUB_SHA','working-tree'),'archive_sha256':f.provenance['archive_sha256'],'godot':f.provenance['godot'],'rust':f.provenance['rust'],'target':{'os':os_name,'arch':arch},'execution':{'native':True,'os':os_name,'arch':arch,'platform':platform.platform(),'runner_image':os.environ.get('ImageVersion','local')},'checks':checks,'artifacts':artifacts,'lifecycle':lifecycle,'upgrade':upgrade,'missing':missing,'export_entrypoint':'Rust Tools guarded export; stock Project > Export cancellation remains unqualified'}
        result['provenance'] = f.provenance
        if profile in ('windows-x86_64', 'macos-arm64'):
            identity = f'feature.{os_name}-qualification'
            probes = json.loads((f.addon/'ci/contract-probes.json').read_text(encoding='utf-8'))
            contract_checks = probes['contracts'][identity]['checks']
            if any(checks.get(check) is not True for check in contract_checks):
                raise RuntimeError('Incomplete desktop contract: '+identity)
            result['contract_assertions'] = [
                {'id': identity, 'status': 'pass', 'delivery': 'workflow', 'checks': contract_checks},
            ]
        if a.engine_record:
            build_record=f.root/'engine-build.json'
            result['engine_evidence']={'file':build_record.name,
                                       'sha256':hashlib.sha256(build_record.read_bytes()).hexdigest()}
        write_json(f.root/'result.json',result)
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'checks':checks,'error':str(error)});raise

if __name__=='__main__':main()
