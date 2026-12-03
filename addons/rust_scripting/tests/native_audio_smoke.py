#!/usr/bin/env python3
"""Exercise native audio buffers through mix_audio and the real AudioServer thread."""
import argparse
import json
import re
from pathlib import Path
from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::{RustObjectScript,ScriptMethod};
use crate::native_audio::{self,Effect,Playback,Input,Output,StereoFrame};
use std::sync::{Arc,atomic::{AtomicBool,AtomicU64,AtomicUsize,Ordering}};
static CREATED:AtomicUsize=AtomicUsize::new(0);
static DROPPED:AtomicUsize=AtomicUsize::new(0);
static MIX:AtomicUsize=AtomicUsize::new(0);
static EFFECT:AtomicUsize=AtomicUsize::new(0);
static WORKER_MIX:AtomicBool=AtomicBool::new(false);
static WORKER_EFFECT:AtomicBool=AtomicBool::new(false);
static PANIC_MIX:AtomicBool=AtomicBool::new(false);
static PANIC_EFFECT:AtomicBool=AtomicBool::new(false);
static EFFECT_PANICS:AtomicUsize=AtomicUsize::new(0);
struct Tone{active:AtomicBool,position:AtomicU64}
impl Tone{fn new()->Self{CREATED.fetch_add(1,Ordering::SeqCst);Self{active:AtomicBool::new(false),position:AtomicU64::new(0)}}}
impl Drop for Tone{fn drop(&mut self){DROPPED.fetch_add(1,Ordering::SeqCst);}}
impl Playback for Tone{
 fn start(&self,from:f64){self.position.store(from.to_bits(),Ordering::SeqCst);self.active.store(true,Ordering::SeqCst);}
 fn stop(&self){self.active.store(false,Ordering::SeqCst);}
 fn is_playing(&self)->bool{self.active.load(Ordering::SeqCst)}
 fn position(&self)->f64{f64::from_bits(self.position.load(Ordering::SeqCst))}
 fn seek(&self,position:f64){self.position.store(position.to_bits(),Ordering::SeqCst);}
 fn mix(&self,rate:f64,out:&mut Output<'_>){
  MIX.fetch_add(1,Ordering::SeqCst);
  if !godot::init::is_main_thread(){WORKER_MIX.store(true,Ordering::SeqCst);}
  if PANIC_MIX.swap(false,Ordering::SeqCst){out.push(StereoFrame{left:9.0,right:9.0});panic!("audio fixture panic");}
  if !self.is_playing(){return;}
  let count=if rate==2.0{out.capacity().min(3)}else{out.capacity()};
  for _ in 0..count{assert!(out.push(StereoFrame{left:0.25,right:-0.125}));}
  if count==out.capacity(){assert!(!out.push(StereoFrame::default()));}
 }
}
struct Ramp;
impl Playback for Ramp {
 fn start(&self, _from:f64) {}
 fn stop(&self) {}
 fn is_playing(&self)->bool { true }
 fn position(&self)->f64 { 0.0 }
 fn mix(&self,_rate:f64,out:&mut Output<'_>) {
  for i in 0..out.capacity() {
   let value = i as f32 / 256.0;
   assert!(out.push(StereoFrame{left:value,right:-value}));
  }
 }
}
struct Gain;
impl Effect for Gain{
 fn process(&self,input:&Input<'_>,out:&mut Output<'_>){
  EFFECT.fetch_add(1,Ordering::SeqCst);
  if PANIC_EFFECT.swap(false,Ordering::SeqCst){EFFECT_PANICS.fetch_add(1,Ordering::SeqCst);out.push(StereoFrame{left:9.0,right:9.0});panic!("effect fixture panic");}
  if !godot::init::is_main_thread(){WORKER_EFFECT.store(true,Ordering::SeqCst);}
  assert_eq!(input.len(),out.capacity());assert!(input.read(input.len()).is_none());
  for i in 0..input.len(){let s=input.read(i).unwrap();assert!(out.push(StereoFrame{left:s.left*0.5,right:s.right*0.5}));}
  assert!(!out.push(StereoFrame::default()));
 }
}
#[derive(Default)]pub struct Script;
impl RustObjectScript for Script{
 fn methods(&self)->Vec<ScriptMethod>{vec![ScriptMethod{name:"stream",arguments:&[]},ScriptMethod{name:"resampled",arguments:&[]},ScriptMethod{name:"ramp",arguments:&[]},ScriptMethod{name:"effect",arguments:&[]},ScriptMethod{name:"stats",arguments:&[]},ScriptMethod{name:"panic_mix",arguments:&[]},ScriptMethod{name:"panic_effect",arguments:&[]}]}
 fn call_method(&mut self,_owner:&mut Gd<Object>,name:&str,_args:&[&Variant])->Option<Variant>{Some(match name{
  "stream"=>native_audio::stream_resource(||Arc::new(Tone::new()),None).unwrap().to_variant(),
  "resampled"=>native_audio::stream_resource(||Arc::new(Tone::new()),Some(24000.0)).unwrap().to_variant(),
  "ramp"=>native_audio::stream_resource(||Arc::new(Ramp),Some(24000.0)).unwrap().to_variant(),
  "effect"=>native_audio::effect_resource(||Arc::new(Gain)).to_variant(),
  "panic_effect"=>{PANIC_EFFECT.store(true,Ordering::SeqCst);true.to_variant()},
  "panic_mix"=>{PANIC_MIX.store(true,Ordering::SeqCst);true.to_variant()},
  "stats"=>{let mut d=Dictionary::<Variant,Variant>::new();d.set("created",CREATED.load(Ordering::SeqCst) as i64);d.set("dropped",DROPPED.load(Ordering::SeqCst) as i64);d.set("mix",MIX.load(Ordering::SeqCst) as i64);d.set("effect",EFFECT.load(Ordering::SeqCst) as i64);d.set("effect_panics",EFFECT_PANICS.load(Ordering::SeqCst) as i64);d.set("worker_mix",WORKER_MIX.load(Ordering::SeqCst));d.set("worker_effect",WORKER_EFFECT.load(Ordering::SeqCst));d.to_variant()},
  _=>return None})}
}
'''

PROBE = r'''extends SceneTree
var checks=[]
var failed=false
func check(value:bool,message:String):
 if value:checks.append(message)
 else:failed=true;push_error(message)
func constant(samples:PackedVector2Array,value:Vector2)->bool:
 if samples.is_empty():return false
 for sample in samples:
  if not sample.is_equal_approx(value):return false
 return true
func _initialize():run.call_deferred()
func run():
 var factory=Resource.new();factory.set_script(load("res://audio.rs"))
 var stream=factory.call("stream")
 var resampled=factory.call("resampled")
 var effect=factory.call("effect")
 check(stream.get_script()==null and resampled.get_script()==null and effect.get_script()==null,"native-config-without-main-script")
 var playback=stream.instantiate_playback()
 var second=stream.instantiate_playback()
 playback.start(1.25)
 check(playback is AudioStreamPlayback and second is AudioStreamPlayback and playback!=second,"native-stream-instantiation")
 check(playback.is_playing() and not second.is_playing() and playback.get_playback_position()==1.25,"independent-playback-state")
 playback.seek(2.5);check(playback.get_playback_position()==2.5,"native-seek")
 for size in [1,7,1024]:
  var samples=playback.mix_audio(1.0,size)
  check(samples.size()==size and constant(samples,Vector2(0.25,-0.125)),"native-mix-capacity-"+str(size))
 var partial=playback.mix_audio(2.0,7)
 check(partial.size()==3 and constant(partial,Vector2(0.25,-0.125)),"native-partial-frame-count")
 playback.stop();check(not playback.is_playing() and playback.mix_audio(1.0,7).is_empty(),"native-stop-silent-tail")
 playback.start();factory.call("panic_mix")
 check(playback.mix_audio(1.0,7).is_empty(),"native-mix-panic-contained")
 check(constant(playback.mix_audio(1.0,7),Vector2(0.25,-0.125)),"native-mix-recovers")
 var interpolated=resampled.instantiate_playback();interpolated.start()
 var first=interpolated.mix_audio(1.0,1024)
 check(first.size()==1024 and constant(first.slice(16),Vector2(0.25,-0.125)),"native-resampled-buffer")
 factory.call("panic_mix");interpolated.start()
 check(constant(interpolated.mix_audio(1.0,128),Vector2.ZERO),"native-resampled-panic-silence")
 interpolated.mix_audio(1.0,1024)
 check(constant(interpolated.mix_audio(1.0,1024),Vector2(0.25,-0.125)),"native-resampled-recovers")
 interpolated.stop();interpolated=null;playback=null;second=null
 # Away from the cubic interpolation history, a linear ramp has a slope
 # proportional to the source rate that the engine actually requested.
 var ramp=factory.call("ramp").instantiate_playback();ramp.start()
 var wave=ramp.mix_audio(1.0,96)
 var expected_slope=32.0 * (24000.0 / AudioServer.get_mix_rate()) / 256.0
 check(wave.size()==96 and is_equal_approx(wave[64].x-wave[32].x,expected_slope) and
       is_equal_approx(wave[64].y-wave[32].y,-expected_slope),"native-24000hz-resampled-waveform")
 ramp.stop();ramp=null
 # The audio server retains only native resources, never the factory's main script.
 factory.call("panic_effect");factory=null
 AudioServer.add_bus();var bus=AudioServer.bus_count-1;AudioServer.set_bus_name(bus,"RustProof")
 var capture=AudioEffectCapture.new();capture.buffer_length=1.0
 AudioServer.add_bus_effect(bus,effect);AudioServer.add_bus_effect(bus,capture)
 check(AudioServer.get_bus_effect_instance(bus,0) is RustAudioEffectInstance,"native-effect-instantiation")
 var player=AudioStreamPlayer.new();player.bus="RustProof";player.stream=stream;root.add_child(player);player.play()
 await create_timer(0.25).timeout
 capture.clear_buffer();await create_timer(0.15).timeout
 var captured=capture.get_buffer(capture.get_frames_available())
 check(captured.size()>256 and constant(captured,Vector2(0.125,-0.0625)),"audio-thread-native-effect-samples")
 player.stop();player.stream=resampled;player.play()
 await create_timer(0.2).timeout
 capture.clear_buffer();await create_timer(0.15).timeout
 captured=capture.get_buffer(capture.get_frames_available())
 check(captured.size()>256 and constant(captured,Vector2(0.125,-0.0625)),"audio-thread-native-resampled-samples")
 player.stop();player.stream=null;player.free();AudioServer.remove_bus(bus)
 stream=null;resampled=null;effect=null;capture=null
 await create_timer(0.15).timeout
 factory=Resource.new();factory.set_script(load("res://audio.rs"));var stats=factory.call("stats")
 check(stats.mix>0 and stats.effect>0 and stats.worker_mix and stats.worker_effect,"real-audio-worker-callbacks")
 check(stats.effect_panics==1,"native-effect-panic-recovers")
 check(stats.created>=5 and stats.created==stats.dropped,"audio-state-drop-balance")
 factory=null
 print("AUDIO_STATS "+JSON.stringify(stats));print("AUDIO_CHECKS "+JSON.stringify(checks))
 if not failed:print("NATIVE_AUDIO_PASS")
 quit(1 if failed else 0)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    f=Fixture(parser.parse_args().output)
    try:
        f.write('audio.rs',SOURCE);f.write('probe.gd',PROBE);f.build()
        output=f.run('runtime',[f.godot,'--headless','--audio-driver','Dummy','--path',str(f.project),'--script','res://probe.gd'],timeout=30)
        errors=[line for line in output.splitlines() if line.startswith(('ERROR:','SCRIPT ERROR:'))]
        hooks=[line for line in errors if re.fullmatch(r'ERROR: \[panic src[/\\]bridge[/\\]scripts[/\\]source_[a-f0-9]+\.rs:\d+\]',line)]
        expected=['ERROR: Rust native audio mix panicked: audio fixture panic']*2+['ERROR: Rust native audio effect panicked: effect fixture panic']
        if 'NATIVE_AUDIO_PASS' not in output or len(hooks)!=3 or sorted(line for line in errors if line not in hooks)!=sorted(expected):
            raise RuntimeError(output[-12000:])
        checks=json.loads(next(line.removeprefix('AUDIO_CHECKS ') for line in output.splitlines() if line.startswith('AUDIO_CHECKS ')))
        stats=json.loads(next(line.removeprefix('AUDIO_STATS ') for line in output.splitlines() if line.startswith('AUDIO_STATS ')))
        cases={
            'AudioEffect._instantiate':['native-effect-instantiation', 'audio-thread-native-effect-samples'],
            'AudioStream._instantiate_playback':['native-stream-instantiation', 'independent-playback-state'],
            'AudioStreamPlayback._start':['independent-playback-state', 'native-mix-capacity-1'],
            'AudioStreamPlayback._stop':['native-stop-silent-tail'],
            'AudioStreamPlayback._is_playing':['independent-playback-state', 'native-stop-silent-tail'],
            'AudioStreamPlayback._get_playback_position':['independent-playback-state', 'native-seek'],
            'AudioStreamPlayback._mix':['independent-playback-state','native-seek','native-mix-capacity-1','native-mix-capacity-7','native-mix-capacity-1024','native-partial-frame-count','native-stop-silent-tail','native-mix-panic-contained','native-mix-recovers'],
            'AudioStreamPlaybackResampled._get_stream_sampling_rate':['native-24000hz-resampled-waveform'],
            'AudioStreamPlaybackResampled._mix_resampled':['native-resampled-buffer','native-resampled-panic-silence','native-resampled-recovers','audio-thread-native-resampled-samples'],
            'AudioEffectInstance._process':['audio-thread-native-effect-samples','native-effect-panic-recovers'],
        }
        assertions=[{'id':identity,'status':'pass','delivery':'engine','checks':names+['native-config-without-main-script','real-audio-worker-callbacks','audio-state-drop-balance']} for identity,names in cases.items()]
        write_json(f.root/'result.json',{'status':'pass','provenance':f.provenance,'checks':checks,'stats':stats,'contract_assertions':assertions})
        print('Typed native audio mix/effect/resampling with actual audio thread PASS')
    except Exception as error:
        write_json(f.root/'result.json',{'status':'fail','provenance':f.provenance,'error':str(error)})
        raise

if __name__=='__main__':main()
