#!/usr/bin/env python3
"""Capture real rendered frames with the engine's native MovieWriter ptrcall."""
import argparse
import difflib
import hashlib
import re
import sys
from pathlib import Path

from qualification_common import ADDON, Fixture, write_json
sys.path.insert(0, str(ADDON/'tools'))
from qualification_display import virtual_display

SOURCE = '''// godot-rust-script
use godot::prelude::*;
use godot::global::Error;
use godot::classes::{AudioServer, Image};
use std::{fs::File, io::Write};
#[derive(Default)] pub struct Script;
impl crate::bridge::RustObjectScript for Script {
 fn movie_writer(&self)->Option<(&'static str,Box<dyn crate::native_movie::Writer>)>{
  Some(("rgbtest",Box::new(Capture::default())))
 }
}
#[derive(Default)] struct Capture { output:Option<File>, fail:bool }
impl crate::native_movie::Writer for Capture {
 fn begin(&mut self,size:Vector2i,fps:u32,path:&str)->Error {
  self.fail=path.contains("failed-frame");
  let mut file=File::create(path).unwrap();
  let audio = AudioServer::singleton();
  writeln!(file,"begin {} {} {} {} {}",size.x,size.y,fps,audio.get_mix_rate(),audio.get_speaker_mode().ord()).unwrap();
  self.output=Some(file); Error::OK
 }
 fn frame(&mut self,image:Gd<Image>,audio:&[i32])->Error {
  let pixel=image.get_pixel(12,12);
  writeln!(self.output.as_mut().unwrap(),"frame {} {} {} {}",image.get_width(),image.get_height(),audio.len(),pixel.r>0.8 && pixel.g<0.2).unwrap();
  if self.fail { return Error::FAILED; }
  Error::OK
 }
 fn end(&mut self) { writeln!(self.output.take().unwrap(),"end").unwrap(); }
}
'''


EDITOR = r'''@tool
extends EditorPlugin

func _enter_tree():
    probe.call_deferred()

func probe():
    for step in range(12):
        await get_tree().process_frame
    for property in ProjectSettings.get_property_list():
        if property.name == "editor/movie_writer/movie_file":
            var filters = property.hint_string.split(",")
            if filters.has("*.rgbtest") and filters.size() > 1:
                print("MOVIE_NATIVE_EDITOR_FILTER")
                get_tree().quit()
                return
    push_error("Native Movie Writer filter did not include the registered Rust extension")
    get_tree().quit(1)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--xvfb')
    args = parser.parse_args()
    f = Fixture(args.output)
    f.write('capture.rs', SOURCE)
    f.write('scene.tscn', '[gd_scene format=3]\n[node name="Red" type="ColorRect"]\noffset_right=96.0\noffset_bottom=64.0\ncolor=Color(1,0,0,1)\n')
    f.config += '''run/main_scene="res://scene.tscn"
[display]
window/size/viewport_width=96
window/size/viewport_height=64
[rendering]
renderer/rendering_method="gl_compatibility"
[rust_scripting]
movie_writer/script="res://capture.rs"
'''
    f.write('project.godot', f.config)
    try:
        writer = f.addon/'rust/src/native_movie.rs'
        original = writer.read_text(encoding='utf-8')
        observed = original
        for hook in ('get_audio_mix_rate', 'get_audio_speaker_mode', 'get_supported_extensions'):
            observed, count = re.subn(
                rf'(    fn {hook}\(&self\) -> \w+ \{{\n)',
                rf'\1        godot::prelude::godot_print!("MOVIE_NATIVE {hook}");\n', observed)
            if count != 1:
                raise RuntimeError(f'Missing unique MovieWriter callback: {hook}')
        writer.write_text(observed, encoding='utf-8')
        patch = ''.join(difflib.unified_diff(original.splitlines(True), observed.splitlines(True),
                                             'archive/native_movie.rs', 'fixture/native_movie.rs'))
        (f.root/'audio-observation.patch').write_text(patch, encoding='utf-8')
        f.build()
        checks = ['rendered-image', 'bounded-stereo-pcm', 'failed-frame-stops-delivery',
                  'finalization', 'native-write-begin-parameters', 'case-insensitive-writer-selection',
                  'native-dummy-mix-rate-48000', 'native-dummy-speaker-mode-stereo']
        with virtual_display(f.root, args.xvfb) as display:
            env = {**f.env, 'DISPLAY':display, 'LIBGL_ALWAYS_SOFTWARE':'1'}
            for case in ['normal', 'failed-frame']:
                path = f.root/(case+'.RGBTEST')
                log = f.run(case,[f.godot,'--display-driver','x11','--rendering-method','gl_compatibility',
                            '--path',str(f.project),'--fixed-fps','59','--quit-after','6',
                            '--write-movie',str(path)],env=env,timeout=90)
                lines = path.read_text(encoding='utf-8').splitlines()
                frames = lines[1:-1]
                if lines[0] != 'begin 96 64 59 48000 0' or lines[-1] != 'end':
                    raise RuntimeError(f'{case}: invalid movie lifecycle: {lines}')
                for hook in ('get_audio_mix_rate', 'get_audio_speaker_mode'):
                    if log.splitlines().count('MOVIE_NATIVE ' + hook) != 1:
                        raise RuntimeError(f'{case}: movie driver did not call {hook} once')
                if not frames or any(line != 'frame 96 64 1626 true' for line in frames):
                    raise RuntimeError(f'{case}: unexpected frame data: {frames}')
                if case == 'normal' and len(frames) < 2 or case == 'failed-frame' and len(frames) != 1:
                    raise RuntimeError(f'{case}: unexpected delivery count {len(frames)}')
            f.editor_probe(EDITOR)
            editor_output = f.run('movie-editor', [f.godot, '--display-driver','x11',
                '--rendering-method','gl_compatibility','--editor','--path',str(f.project),
                '--write-movie',str(f.root/'editor.rgbtest'),'--fixed-fps','59'],
                env=env,timeout=90)
            if ('MOVIE_NATIVE_EDITOR_FILTER' not in editor_output
                    or 'MOVIE_NATIVE get_supported_extensions' not in editor_output
                    or any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in editor_output.splitlines())):
                raise RuntimeError(editor_output[-6000:])
        checks.append('native-editor-offers-rust-movie-extension')
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,
                   'observation_patch_sha256':hashlib.sha256(patch.encode()).hexdigest(),
                   'contract_assertions':[{'id':'MovieWriter._write_frame','delivery':'engine','status':'pass',
                                           'observed_calls':len((f.root/'normal.RGBTEST').read_text(encoding='utf-8').splitlines())-2,
                                           'checks':['rendered-image','bounded-stereo-pcm','failed-frame-stops-delivery','finalization']},
                       *[{'id':'MovieWriter.'+hook,'delivery':'engine','status':'pass','checks':[check]}
                         for hook,check in {
                             '_handles_file':'case-insensitive-writer-selection',
                             '_write_begin':'native-write-begin-parameters',
                             '_write_end':'finalization',
                             '_get_audio_mix_rate':'native-dummy-mix-rate-48000',
                             '_get_audio_speaker_mode':'native-dummy-speaker-mode-stereo',
                             '_get_supported_extensions':'native-editor-offers-rust-movie-extension',
                         }.items()]]})
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(error)})
        raise


if __name__ == '__main__':
    main()
