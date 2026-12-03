#!/usr/bin/env python3
"""Prepare or execute a frozen-source Android campaign in an unrelated fixture."""
from __future__ import annotations
import argparse,hashlib,json,os,re,shutil,subprocess,sys,zipfile
from pathlib import Path
from release_evidence import audit_archive

ADDON=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',type=Path,required=True);p.add_argument('--source-sha',required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--sdk',type=Path,required=True)
    p.add_argument('--godot',type=Path,required=True);p.add_argument('--templates',type=Path,required=True)
    p.add_argument('--serial');p.add_argument('--run-prepared',action='store_true')
    a=p.parse_args();root=a.output.resolve();archive=a.archive.resolve()
    if not re.fullmatch('[a-f0-9]{40}',a.source_sha):p.error('Immutable full commit SHA required')
    if root.is_relative_to(ADDON.parents[1]):p.error('Use an external disposable fixture, not the source/game project')
    if not a.run_prepared and root.exists():p.error('Preparation requires a new output directory')
    audit=audit_archive(archive)
    if audit['status']!='pass':p.error('Source archive audit failed: '+str(audit['errors']))
    if a.run_prepared:
        if not a.serial:p.error('--serial is required for physical execution')
        frozen=json.loads((root/'android-fixture.json').read_text(encoding='utf-8'))
        if frozen['source_sha']!=a.source_sha or frozen['archive_sha256']!=audit['sha256']:p.error('Foreign prepared source/archive')
    else:
        root.mkdir(parents=True)
        with zipfile.ZipFile(archive) as package:
            policy=json.loads(package.read('addons/rust_scripting/ci/release-policy.json'))
            if subprocess.check_output([str(a.godot),'--version'],text=True).strip()!=policy['godot']:p.error('Unpinned Godot')
            if not subprocess.check_output(['rustc','--version'],text=True).startswith(policy['rust_prefix']):p.error('Unpinned Rust')
            package.extractall(root/'project')
        release=root/'release';release.mkdir();shutil.copy2(archive,release/archive.name)
        addon=root/'project/addons/rust_scripting'
        shutil.copy2(addon/'ci/validation.Cargo.lock',addon/'rust/Cargo.lock')
        sys.path.insert(0,str(addon/'tests'))
        from object_export_smoke import SOURCE,PROBE
        project=root/'project'
        (project/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Rust validation F09"\nrun/main_scene="res://main.tscn"\n[editor_plugins]\nenabled=PackedStringArray("res://addons/rust_scripting/plugin.cfg")\n', encoding='utf-8')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://probe.gd" id="1"]\n[node name="Probe" type="Node"]\nscript=ExtResource("1")\n', encoding='utf-8')
        (project/'probe.gd').write_text(PROBE, encoding='utf-8')
        (project/'export_presets.cfg').write_text('[preset.0]\nname="Unused desktop"\nplatform="Linux"\nrunnable=false\nexport_filter="all_resources"\ninclude_filter="*.rs"\nexclude_filter=""\n[preset.0.options]\nbinary_format/architecture="x86_64"\n', encoding='utf-8')
        for name,base in [('reference','RefCounted'),('data','Resource'),('invalid','MissingRustBase')]:
            (project/(name+'.rs')).write_text(SOURCE.replace('BASE',base), encoding='utf-8')
        (project/'node.rs').write_text(SOURCE.replace('BASE','Node').replace('impl RustObjectScript for Script {','impl RustObjectScript for Script {\nfn process(&mut self,_owner:&mut Gd<Object>,_delta:f64){self.value+=1;}'), encoding='utf-8')
        (root/'android-fixture.json').write_text(json.dumps({'schema':1,'source_sha':a.source_sha,'archive_sha256':audit['sha256'],'status':'preparing-not-qualified'},indent=2)+'\n', encoding='utf-8')
    command=[sys.executable,str(root/'project/addons/rust_scripting/tests/android_device_campaign.py'),
             '--fixture',str(root),'--sdk',str(a.sdk.resolve()),'--godot',str(a.godot.resolve()),
             '--templates',str(a.templates.resolve()),'--source-sha',a.source_sha,
             '--run-prepared' if a.run_prepared else '--prepare-only']
    if a.serial:command+=['--serial',a.serial]
    # The build/device helper owns detailed logs. Only run-prepared issues
    # physical validation/install commands; Godot may discover ADB devices while exporting.
    return subprocess.call(command,env=os.environ.copy())

if __name__=='__main__':raise SystemExit(main())
