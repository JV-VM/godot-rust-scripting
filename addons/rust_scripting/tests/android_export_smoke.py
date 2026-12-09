#!/usr/bin/env python3
"""Export ARM64 APK, inspect native payload, and run the fixture on an adb device.

Requires the retained project from object_export_smoke.py (RUST_EXPORT_TEST_DIR).
An x86_64 device gets a separate companion APK; this does not validate ARM64 execution.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile
from object_export_smoke import PROBE


def command(args, env, log=None, timeout=600):
    result = subprocess.run([str(x) for x in args], env=env, capture_output=True, text=True, timeout=timeout)
    output = result.stdout + result.stderr
    if log:
        Path(log).write_text(output, encoding='utf-8')
    if result.returncode:
        raise RuntimeError(output[-8000:])
    return output


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixture',required=True,type=Path)
    p.add_argument('--godot',required=True,type=Path)
    p.add_argument('--template',required=True,type=Path)
    p.add_argument('--sdk',required=True,type=Path)
    p.add_argument('--java',required=True,type=Path)
    p.add_argument('--serial')
    a=p.parse_args()
    root=a.fixture.resolve()
    project=root/'project'
    if not (project/'node.rs').exists():
        p.error('Run object_export_smoke.py with RUST_EXPORT_TEST_DIR first')
    env={**os.environ,'ANDROID_HOME':str(a.sdk),'ANDROID_SDK_ROOT':str(a.sdk),'JAVA_HOME':str(a.java)}
    tools=root/'android-tools';tools.mkdir(exist_ok=True)
    godot=tools/'godot'
    shutil.copy2(a.godot,godot)
    (tools/'_sc_').touch()
    settings=tools/'editor_data'
    settings.mkdir(exist_ok=True)
    (settings/'editor_settings-4.7.tres').write_text('[gd_resource type="EditorSettings" format=3]\n[resource]\nexport/android/android_sdk_path = "'+str(a.sdk)+'"\nexport/android/java_sdk_path = "'+str(a.java)+'"\n', encoding='utf-8')
    keystore=root/'validation-debug.keystore'
    if not keystore.exists():
        command([a.java/'bin/keytool','-genkeypair','-keystore',keystore,'-alias','androiddebugkey','-storepass','android','-keypass','android','-dname','CN=Rust Integration Validation','-keyalg','RSA','-keysize','2048','-validity','365'],env)
    run_marker='RUST_ANDROID_RUN_'+str(time.time_ns())
    probe=PROBE.replace('func _ready():', 'func _ready():\n    print("'+run_marker+'")').replace('# ANDROID_LIFECYCLE_WAIT','print("RUST_ANDROID_READY")\n    await get_tree().create_timer(12).timeout')
    (project/'probe.gd').write_text(probe, encoding='utf-8')
    config=project/'project.godot'
    text=config.read_text(encoding='utf-8')
    if 'textures/vram_compression/import_etc2_astc' not in text:
        config.write_text(text.replace('renderer/rendering_method="gl_compatibility"', 'renderer/rendering_method="gl_compatibility"\ntextures/vram_compression/import_etc2_astc=true'), encoding='utf-8')
    base=(project/'export_presets.cfg').read_text(encoding='utf-8').split('[preset.1]')[0]
    def export(arch,index):
        apk=root/f'android-{arch}/rust-validation.apk'
        options=f'''\n[preset.{index}]
name="Android {arch}"
platform="Android"
runnable=true
export_filter="all_resources"
include_filter="*.rs"
exclude_filter="addons/rust_scripting/rust/src/*,addons/rust_scripting/tests/*"
[preset.{index}.options]
custom_template/debug="{a.template}"
gradle_build/use_gradle_build=false
architectures/armeabi-v7a=false
architectures/arm64-v8a={'true' if arch=='arm64' else 'false'}
architectures/x86=false
architectures/x86_64={'true' if arch=='x86_64' else 'false'}
package/unique_name="org.godot.rustvalidation"
package/name="Rust Integration Validation"
version/code=1
keystore/debug="{keystore}"
keystore/debug_user="androiddebugkey"
keystore/debug_password="android"
'''
        with (project/'export_presets.cfg').open('a', encoding='utf-8') as stream: stream.write(options)
        command([sys.executable, project/'addons/rust_scripting/tools/export_game.py','--godot',godot,'--project',project,'--os','android','--arch',arch,'--debug','--preset',f'Android {arch}','--output',apk],env,root/f'android-{arch}-export.log')
        abi='arm64-v8a' if arch=='arm64' else arch
        with zipfile.ZipFile(apk) as z:
            expected=f'lib/{abi}/libgodot_rust_scripting.so'
            if expected not in z.namelist():raise RuntimeError('APK missing '+expected)
            header=z.read(expected)[:20]
            machine=183 if arch=='arm64' else 62
            if header[:4] != b'\x7fELF' or int.from_bytes(header[18:20], 'little') != machine:
                raise RuntimeError('Wrong native ELF architecture in APK')
        signers=sorted(a.sdk.glob('build-tools/*/apksigner'))
        if not signers:raise RuntimeError('Android apksigner missing')
        command([signers[-1], 'verify', apk],env,root/f'android-{arch}-signature.log')
        print('Signed APK and native payload: '+arch+' OK',flush=True)
        return apk
    (project/'export_presets.cfg').write_text(base, encoding='utf-8')
    arm_apk=export('arm64',1)
    adb=[a.sdk/'platform-tools/adb']
    if a.serial:adb += ['-s',a.serial]
    devices=command([a.sdk/'platform-tools/adb','devices'],env)
    if not any(line.endswith('\tdevice') for line in devices.splitlines()):
        raise RuntimeError('ARM64 APK created; no authorized adb device available for execution')
    abi=command([*adb,'shell','getprop','ro.product.cpu.abi'],env).strip()
    apk=arm_apk if abi=='arm64-v8a' else export('x86_64',2) if abi=='x86_64' else None
    if apk is None:raise RuntimeError('Unsupported adb device ABI: '+abi)
    command([*adb,'install','-r',apk],env,root/'android-install.log')
    resolved=command([*adb,'shell','cmd','package','resolve-activity','--brief','-a','android.intent.action.MAIN','-c','android.intent.category.LAUNCHER','org.godot.rustvalidation'],env)
    component=resolved.strip().splitlines()[-1]
    if not component.startswith('org.godot.rustvalidation/'):
        raise RuntimeError('Could not resolve launcher: '+resolved)
    command([*adb,'shell','am','start','-n',component],env)
    def wait_for(marker,timeout=60):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            output=command([*adb,'logcat','-d','-v','brief','godot:V','Godot:V','AndroidRuntime:E','*:S'],env)
            (root/'android-runtime.log').write_text(output, encoding='utf-8')
            if run_marker in output and marker in output[output.rfind(run_marker):]:return output[output.rfind(run_marker):]
            if run_marker in output and 'FATAL EXCEPTION' in output[output.rfind(run_marker):]:
                raise RuntimeError(output[-8000:])
            time.sleep(0.5)
        raise RuntimeError('Timed out waiting for '+marker+'; inspect android-runtime.log')
    wait_for('RUST_ANDROID_READY')
    command([*adb,'shell','input','keyevent','KEYCODE_HOME'],env)
    wait_for('RUST_ANDROID_PAUSED')
    command([*adb,'shell','am','start','-n',component],env)
    output=wait_for('RUST_OBJECT_EXPORT_PASS',90)
    paused=output.index('RUST_ANDROID_PAUSED')
    if 'RUST_ANDROID_RESUMED' not in output[paused:]:raise RuntimeError('Resume notification missing')
    print('Android runtime callbacks, objects, persistence and pause/resume: '+abi+' OK',flush=True)

if __name__=='__main__':
    main()
