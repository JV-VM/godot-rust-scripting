#!/usr/bin/env python3
"""Physical ARM64 debug/release campaign. Installs/removes only its own test package."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile
from object_export_smoke import PROBE
from worker_contract_sources import SOURCE as WORKER

PACKAGE='org.godot.rustvalidation.f09'


def load_prepared(root,source_sha,archive_sha):
    ready=json.loads((root/'device-prepared.json').read_text(encoding='utf-8'))
    if ready.get('schema')!=1 or ready.get('status')!='prepared-not-executed':raise RuntimeError('Invalid prepared campaign receipt')
    if ready.get('source_sha')!=source_sha or ready.get('archive_sha256')!=archive_sha:raise RuntimeError('Prepared APKs belong to a different source/archive')
    rows=ready.get('apks',[])
    if len(rows)!=2 or {row.get('mode') for row in rows}!={'debug','release'}:raise RuntimeError('Both prepared profiles are required')
    for item in rows:
        expected='physical-'+item['mode']+'/validation.apk'
        if item.get('path')!=expected:raise RuntimeError('Unexpected prepared APK path')
        path=root/expected
        if not path.resolve().is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise RuntimeError('Prepared APK changed; prepare both again')
        if not re.fullmatch('DEVICE_'+item['mode']+'_[0-9]+',str(item.get('marker',''))):raise RuntimeError('Invalid prepared runtime marker')
    return ready


def validate_tool_output(label,code,text):
    plain=re.sub(r'\x1b\[[0-9;]*m','',text)
    preparation=label.endswith('-export') or label in ['physical-editor-build','physical-editor-import']
    if code or (preparation and re.search(r'(?m)^(?:SCRIPT )?ERROR:',plain)):
        raise RuntimeError(label+': '+plain[-4000:])


def inspect_device(adb):
    def prop(name):return subprocess.check_output([*adb,'shell','getprop',name],text=True).strip()
    abi=prop('ro.product.cpu.abi');physical=prop('ro.kernel.qemu') not in ['1','true']
    if abi!='arm64-v8a' or not physical:raise RuntimeError('This campaign requires a physical ARM64 device, not an emulator companion')
    device={'model':prop('ro.product.model'),'manufacturer':prop('ro.product.manufacturer'),'os_version':prop('ro.build.version.release'),'api':prop('ro.build.version.sdk'),'abi':abi}
    existing=subprocess.check_output([*adb,'shell','pm','list','packages',PACKAGE],text=True)
    if PACKAGE in existing:raise RuntimeError('Test package already exists; refusing to replace an existing installation')
    return device


def phase_device(prepare_only,serial,sdk):
    if prepare_only:return [],{}
    if not serial:raise ValueError('--serial is required for physical execution; preparation alone needs no connected device')
    adb=[str(sdk/'platform-tools/adb'),'-s',serial]
    return adb,{**inspect_device(adb),'serial_sha256':hashlib.sha256(serial.encode()).hexdigest()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixture',type=Path,required=True);p.add_argument('--sdk',type=Path,required=True)
    p.add_argument('--godot',type=Path,required=True);p.add_argument('--templates',type=Path,required=True)
    p.add_argument('--serial');p.add_argument('--source-sha',required=True)
    phase=p.add_mutually_exclusive_group();phase.add_argument('--prepare-only',action='store_true');phase.add_argument('--run-prepared',action='store_true')
    a=p.parse_args();root=a.fixture.resolve();project=root/'project';sdk=a.sdk.resolve()
    if not re.fullmatch('[a-f0-9]{40}',a.source_sha):p.error('Use the immutable full source commit SHA')
    archive=next((root/'release').glob('*-godot.zip'))
    archive_sha=hashlib.sha256(archive.read_bytes()).hexdigest()
    ready=load_prepared(root,a.source_sha,archive_sha) if a.run_prepared else None
    adb,device=phase_device(a.prepare_only,a.serial,sdk)
    java=Path(os.environ['JAVA_HOME']) if os.environ.get('JAVA_HOME') else Path(shutil.which('java') or '/missing-java').resolve().parents[1]
    env={**os.environ,'ANDROID_HOME':str(sdk),'ANDROID_SDK_ROOT':str(sdk),'ANDROID_NDK_HOME':str(sdk/'ndk/27.1.12297006'),'JAVA_HOME':str(java)}
    def run(label,args,timeout=600):
        result=subprocess.run(list(map(str,args)),env=env,capture_output=True,text=True,timeout=timeout)
        text=result.stdout+result.stderr;(root/(label+'.log')).write_text(text, encoding='utf-8')
        validate_tool_output(label,result.returncode,text)
        return text
    tools=root/'physical-tools';tools.mkdir(exist_ok=True);godot=tools/'godot';shutil.copy2(a.godot,godot);(tools/'_sc_').touch()
    settings=tools/'editor_data';settings.mkdir(exist_ok=True)
    (settings/'editor_settings-4.7.tres').write_text('[gd_resource type="EditorSettings" format=3]\n[resource]\nexport/android/android_sdk_path="'+str(sdk)+'"\nexport/android/java_sdk_path="'+env['JAVA_HOME']+'"\n', encoding='utf-8')
    key=root/'physical-test.keystore'
    if not key.exists():run('test-signing-key',[env['JAVA_HOME']+'/bin/keytool','-genkeypair','-keystore',key,'-alias','test','-storepass','android','-keypass','android','-dname','CN=Rust Device Validation','-keyalg','RSA','-validity','365'])
    (project/'worker.rs').write_text(WORKER, encoding='utf-8')
    config=project/'project.godot'
    text=config.read_text(encoding='utf-8')
    if '[rendering]' not in text:text+='\n[rendering]\n'
    text='\n'.join(line for line in text.split('\n') if not line.startswith('textures/vram_compression/import_etc2_astc='))
    text='\n'.join(line for line in text.split('\n') if not line.startswith(('renderer/rendering_method=','renderer/rendering_method.mobile=')))
    text=text.replace('[rendering]','[rendering]\ntextures/vram_compression/import_etc2_astc=true\nrenderer/rendering_method="gl_compatibility"\nrenderer/rendering_method.mobile="gl_compatibility"',1)
    if 'config/icon=' not in text:text=text.replace('[application]','[application]\nconfig/icon="res://addons/rust_scripting/gd-rust.svg"',1)
    config.write_text(text, encoding='utf-8')
    original=PROBE.replace('func _notification(what):','var seen_pause=false\nvar seen_resume=false\nfunc _notification(what):').replace('        print("RUST_ANDROID_PAUSED")','        seen_pause=true\n        print("RUST_ANDROID_PAUSED")').replace('        print("RUST_ANDROID_RESUMED")','        if seen_pause:seen_resume=true\n        print("RUST_ANDROID_RESUMED")')
    worker='''var worker=Node.new();worker.set_script(load("res://worker.rs"));add_child(worker)
    worker.call("map")
    var deadline=Time.get_ticks_msec()+5000
    while worker.get("result")!=338350 and Time.get_ticks_msec()<deadline:await get_tree().process_frame
    if not require(worker.get("result")==338350,"Godot WorkerThreadPool result failed"):return
    worker.queue_free()
    if not require(OS.has_feature("android") and not Engine.is_editor_hint(),"Wrong runtime target"):return
    print("RUST_DEVICE_READY")
    deadline=Time.get_ticks_msec()+60000
    while not seen_resume and Time.get_ticks_msec()<deadline:await get_tree().process_frame
    if not require(seen_pause and seen_resume,"Physical pause/resume not delivered"):return'''
    original=original.replace('# ANDROID_LIFECYCLE_WAIT',worker)
    base=(project/'export_presets.cfg').read_text(encoding='utf-8').split('[preset.1]')[0];records=[];artifacts=[];installed=False
    archive=next((root/'release').glob('*-godot.zip'))
    archive_sha=hashlib.sha256(archive.read_bytes()).hexdigest()
    prepared_path=root/'device-prepared.json';prepared=[]
    if a.run_prepared:
        ready=load_prepared(root,a.source_sha,archive_sha)
    else:
        # A fresh source-only fixture has no host GDExtension yet. The export
        # editor must load its own validated host library, separate from ARM64.
        run('physical-editor-build',[sys.executable,project/'addons/rust_scripting/rust/build_editor.py','--godot',a.godot,'--activate'])
        run('physical-editor-import',[godot,'--headless','--editor','--path',project,'--import'])
    try:
        for mode in ['debug','release']:
            apk=root/f'physical-{mode}/validation.apk'
            if a.run_prepared:
                item=next(row for row in ready['apks'] if row['mode']==mode);marker=item['marker']
            else:
                marker='DEVICE_'+mode+'_'+str(time.time_ns())
                source=original.replace('func _ready():','func _ready():\n    OS.set_environment("PATH", "")\n    print("'+marker+'")')
                (project/'probe.gd').write_text(source, encoding='utf-8')
                options=f'''\n[preset.1]
    name="Android physical"
    platform="Android"
    runnable=true
    export_filter="all_resources"
    include_filter="*.rs"
    exclude_filter="addons/rust_scripting/rust/src/*,addons/rust_scripting/tests/*"
    [preset.1.options]
    custom_template/{mode}="{a.templates/('android_'+mode+'.apk')}"
    gradle_build/use_gradle_build=false
    architectures/armeabi-v7a=false
    architectures/arm64-v8a=true
    architectures/x86=false
    architectures/x86_64=false
    package/unique_name="{PACKAGE}"
    package/name="Rust validation F09"
    version/code=1
    keystore/debug="{key}"
    keystore/debug_user="test"
    keystore/debug_password="android"
    keystore/release="{key}"
    keystore/release_user="test"
    keystore/release_password="android"
    '''
                (project/'export_presets.cfg').write_text(base+options, encoding='utf-8')
                apk=root/f'physical-{mode}/validation.apk'
                args=[sys.executable,project/'addons/rust_scripting/tools/export_game.py','--godot',godot,'--project',project,'--os','android','--arch','arm64','--preset','Android physical','--output',apk]
                if mode=='debug':args.append('--debug')
                run(mode+'-export',args,timeout=1200)
            with zipfile.ZipFile(apk) as archive:
                library=archive.read('lib/arm64-v8a/libgodot_rust_scripting.so')
                if library[:4]!=b'\x7fELF' or int.from_bytes(library[18:20],'little')!=183:raise RuntimeError('Wrong ELF payload')
                if any(Path(name).name in ['rustc','cargo','python3','rust-analyzer'] for name in archive.namelist()):raise RuntimeError('Desktop toolchain shipped in APK')
            run(mode+'-signature',[sdk/'build-tools/35.0.0/apksigner','verify',apk])
            prepared.append({'mode':mode,'marker':marker,'path':str(apk.relative_to(root)),'sha256':hashlib.sha256(apk.read_bytes()).hexdigest()})
            if a.prepare_only:continue
            run(mode+'-install',[*adb,'install','--no-incremental','-r',apk]);installed=True
            component=run(mode+'-activity',[*adb,'shell','cmd','package','resolve-activity','--brief',PACKAGE]).strip().splitlines()[-1]
            if not component.startswith(PACKAGE+'/'):raise RuntimeError('Unexpected launcher')
            uid_text=run(mode+'-uid',[*adb,'shell','cmd','package','list','packages','-U',PACKAGE])
            uid=re.search(r'uid:(\d+)',uid_text)
            if not uid:raise RuntimeError('Could not isolate validation app UID')
            app_uid=uid.group(1)
            run(mode+'-launch',[*adb,'shell','am','start','-n',component])
            def wait(token,timeout=90):
                end=time.monotonic()+timeout
                while time.monotonic()<end:
                    # Only this test application's log stream; no global logcat clearing.
                    text=subprocess.check_output([*adb,'logcat','-d','--uid='+app_uid,'-v','brief'],text=True,errors='replace')
                    (root/(mode+'-runtime.log')).write_text(text, encoding='utf-8')
                    if marker in text:
                        tail=text[text.rfind(marker):]
                        if 'FATAL EXCEPTION' in tail or 'SCRIPT ERROR:' in tail or 'ERROR:' in tail:raise RuntimeError(tail[-5000:])
                        if token in tail:return
                    time.sleep(.2)
                raise RuntimeError('Device timeout: '+token)
            wait('RUST_DEVICE_READY')
            run(mode+'-pause',[*adb,'shell','input','keyevent','KEYCODE_HOME']);wait('RUST_ANDROID_PAUSED')
            run(mode+'-resume',[*adb,'shell','am','start','-n',component]);wait('RUST_OBJECT_EXPORT_PASS')
            artifacts.append({'path':str(apk),'sha256':hashlib.sha256(apk.read_bytes()).hexdigest(),'bytes':apk.stat().st_size})
            records.append({'mode':mode,'callbacks':True,'resources':True,'workers':True,'pause_resume':True,'no_desktop_toolchain':True})
            print('PHYSICAL_ANDROID',mode,'PASS',flush=True)
        if a.prepare_only:
            temp=prepared_path.with_suffix('.tmp');temp.write_text(json.dumps({'schema':1,'status':'prepared-not-executed','source_sha':a.source_sha,'archive_sha256':archive_sha,'apks':prepared},indent=2)+'\n', encoding='utf-8');temp.replace(prepared_path)
            print('ANDROID_APKS_PREPARED (not runtime qualification)',flush=True);return
        receipt=project/'addons/rust_scripting/.package-manifest.json'
        archive=next((root/'release').glob('*-godot.zip'))
        report={'schema':1,'status':'pass','source_sha':a.source_sha,'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'godot':subprocess.check_output([str(a.godot),'--version'],text=True).strip(),'rust':subprocess.check_output(['rustc','--version'],text=True).strip(),'target':{'os':'android','arch':'arm64'},'execution':{'native':True,'physical':True,'os':'android','arch':'arm64',**device},'checks':{k:True for k in ['signed-payload','export-debug','export-release','callbacks','resources','workers','pause-resume','no-desktop-toolchain']},'records':records,'artifacts':artifacts,'renderer':'gl_compatibility (desktop and mobile override)','signing':'test-only generated key, not store distribution'}
        (root/'device-result.json').write_text(json.dumps(report,indent=2)+'\n', encoding='utf-8')
    except Exception as error:
        (root/'device-result.json').write_text(json.dumps({'status':'fail','source_sha':a.source_sha,'device':device,'error':str(error),'records':records},indent=2)+'\n', encoding='utf-8');raise
    finally:
        if installed:run('test-app-uninstall',[*adb,'uninstall',PACKAGE])

if __name__=='__main__':main()
