#!/usr/bin/env python3
"""Measure real Rust editor behavior with thousands of modules and server failures."""
from pathlib import Path
import argparse
import json
from qualification_common import ADDON, Fixture, write_json, display_args, driver_args, DISPLAY_NAME

ADAPTER='''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustNodeScript;
#[derive(Default)]pub struct Script;
impl RustNodeScript for Script {fn ready(&mut self,_owner:&mut Gd<Object>) {}}
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--files',type=int,default=4096)
    parser.add_argument('--samples',type=int,default=64)
    parser.add_argument('--burst',type=int,default=512)
    parser.add_argument('--recoveries',type=int,default=3)
    parser.add_argument('--gui',action='store_true',help='Use an existing isolated X11 display instead of headless')
    args=parser.parse_args()
    if min(args.files,args.samples,args.burst,args.recoveries)<1:parser.error('counts must be positive')
    fixture=Fixture(args.output)
    try:
        fixture.write('adapter.rs',ADAPTER)
        fixture.write('pure_core/Cargo.toml','[package]\nname="scale_core"\nversion="0.1.0"\nedition="2024"\n')
        for i in range(args.files):fixture.write(f'pure_core/src/mod_{i:04d}.rs',f'pub const VALUE:usize={i};\n')
        fixture.write('pure_core/src/lib.rs',''.join(f'pub mod mod_{i:04d};\n' for i in range(args.files)))
        config={'files':args.files,'samples':args.samples,'burst':args.burst,'recoveries':args.recoveries}
        fixture.write('scale.json',json.dumps(config))
        fixture.build()
        fixture.editor_probe((ADDON/'tests/editor_scale_probe.gd').read_text(encoding='utf-8'))
        prefix=[*display_args(), '--rendering-method','gl_compatibility',*driver_args(), '--audio-driver','Dummy'] if args.gui else ['--headless']
        output=fixture.run('editor',[fixture.godot,*prefix,'--editor','--path',str(fixture.project)],timeout=600)
        lines=[line.split(':',1)[1] for line in output.splitlines() if line.startswith('EDITOR_SCALE_JSON:')]
        if len(lines)!=1:raise RuntimeError('Missing scale result: '+output[-5000:])
        metrics=json.loads(lines[0])
        if 'SCRIPT ERROR:' in output:raise RuntimeError(output[-5000:])
        if metrics['duplicate_requests']>4:raise RuntimeError('Redundant completion calls escaped coalescing')
        for key,limit in [('pending',64),('peak_pending',64)]:
            if metrics['after_burst']['requests'][key]>limit:raise RuntimeError('Unbounded analyzer requests')
        if metrics['after_burst']['completion_contexts']>32:raise RuntimeError('Unbounded completion cache')
        if min(metrics['rss_before_burst_kib'],metrics['rss_after_burst_kib'])<=0:raise RuntimeError('Missing Linux RSS evidence')
        write_json(fixture.root/'result.json',{'status':'pass','provenance':fixture.provenance,'display':DISPLAY_NAME if args.gui else 'headless','metrics':metrics})
        print(json.dumps(metrics,indent=2),flush=True)
    except Exception as error:
        write_json(fixture.root/'result.json',{'status':'fail','error':str(error)})
        raise

if __name__=='__main__':main()
