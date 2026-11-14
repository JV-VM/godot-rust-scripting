//! Audio-thread native instances with independent Send + Sync Rust state.
//! Factories return native objects, without an attached main-thread script
//! instance. Input/output access is callback-scoped and never aliases Rust
//! slices, including when a native caller processes a buffer in place.
use godot::classes::{
    AudioEffect, AudioEffectInstance, AudioStream, AudioStreamPlayback,
    AudioStreamPlaybackResampled, IAudioEffect, IAudioEffectInstance, IAudioStream,
    IAudioStreamPlayback, IAudioStreamPlaybackResampled, native::AudioFrame,
};
use godot::meta::conv::RawPtr;
use godot::prelude::*;
use std::ffi::c_void;
use std::marker::PhantomData;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::rc::Rc;
use std::sync::Arc;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct StereoFrame {
    pub left: f32,
    pub right: f32,
}

pub struct Input<'a> {
    pointer: *const AudioFrame,
    length: usize,
    scope: PhantomData<&'a ()>,
    local: PhantomData<Rc<()>>,
}
impl Input<'_> {
    pub fn len(&self) -> usize {
        self.length
    }
    pub fn is_empty(&self) -> bool {
        self.length == 0
    }
    pub fn read(&self, index: usize) -> Option<StereoFrame> {
        if index >= self.length {
            return None;
        }
        // SAFETY: native callback owns length initialized input frames. No
        // reference into this allocation is created or returned.
        let frame = unsafe { self.pointer.add(index).read() };
        Some(StereoFrame {
            left: frame.left,
            right: frame.right,
        })
    }
}

pub struct Output<'a> {
    pointer: *mut AudioFrame,
    length: usize,
    written: usize,
    scope: PhantomData<&'a mut ()>,
    local: PhantomData<Rc<()>>,
}
impl Output<'_> {
    pub fn capacity(&self) -> usize {
        self.length
    }
    pub fn written(&self) -> usize {
        self.written
    }
    /// Writes one initialized frame. False leaves the output unchanged.
    pub fn push(&mut self, frame: StereoFrame) -> bool {
        if self.written >= self.length {
            return false;
        }
        unsafe {
            self.pointer.add(self.written).write(AudioFrame {
                left: frame.left,
                right: frame.right,
            })
        };
        self.written += 1;
        true
    }
    fn silence(&mut self) {
        self.written = 0;
        self.finish();
    }
    fn finish(&mut self) {
        for index in self.written..self.length {
            unsafe {
                self.pointer.add(index).write(AudioFrame {
                    left: 0.0,
                    right: 0.0,
                })
            };
        }
    }
    unsafe fn native(pointer: *mut AudioFrame, frames: i32) -> Option<Self> {
        if frames < 0
            || (frames > 0 && pointer.is_null())
            || frames as usize > isize::MAX as usize / std::mem::size_of::<AudioFrame>()
        {
            return None;
        }
        Some(Self {
            pointer,
            length: frames as usize,
            written: 0,
            scope: PhantomData,
            local: PhantomData,
        })
    }
}

pub trait Effect: Send + Sync + 'static {
    fn process(&self, input: &Input<'_>, output: &mut Output<'_>);
    fn process_silence(&self) -> bool {
        false
    }
}
pub trait Playback: Send + Sync + 'static {
    fn start(&self, from_position: f64);
    fn stop(&self);
    fn is_playing(&self) -> bool;
    fn position(&self) -> f64;
    fn mix(&self, rate_scale: f64, output: &mut Output<'_>);
    fn seek(&self, _position: f64) {}
    fn loop_count(&self) -> i32 {
        0
    }
}

fn contain<T: Default>(name: &str, call: impl FnOnce() -> T) -> T {
    catch_unwind(AssertUnwindSafe(call)).unwrap_or_else(|error| {
        godot_error!(
            "Rust native audio {} panicked: {}",
            name,
            crate::runtime::panic_text(error.as_ref())
        );
        T::default()
    })
}
unsafe fn mix(
    endpoint: Option<&Arc<dyn Playback>>,
    pointer: *mut AudioFrame,
    frames: i32,
    rate: f64,
) -> i32 {
    let Some(mut output) = (unsafe { Output::native(pointer, frames) }) else {
        return 0;
    };
    let result = catch_unwind(AssertUnwindSafe(|| {
        if let Some(endpoint) = endpoint {
            endpoint.mix(rate, &mut output);
        }
    }));
    if let Err(error) = result {
        output.silence();
        godot_error!(
            "Rust native audio mix panicked: {}",
            crate::runtime::panic_text(error.as_ref())
        );
        return 0;
    }
    let written = output.written;
    output.finish();
    written as i32
}

#[derive(GodotClass)]
#[class(base=AudioEffectInstance,tool,init)]
pub struct RustAudioEffectInstance {
    endpoint: Option<Arc<dyn Effect>>,
    base: Base<AudioEffectInstance>,
}
#[godot_api]
impl IAudioEffectInstance for RustAudioEffectInstance {
    unsafe fn process_rawptr(
        &mut self,
        source: RawPtr<*const c_void>,
        destination: RawPtr<*mut AudioFrame>,
        frames: i32,
    ) {
        let Some(mut output) = (unsafe { Output::native(destination.ptr(), frames) }) else {
            return;
        };
        if source.ptr().is_null() {
            output.silence();
            return;
        }
        let input = Input {
            pointer: source.ptr().cast::<AudioFrame>(),
            length: output.length,
            scope: PhantomData,
            local: PhantomData,
        };
        let result = catch_unwind(AssertUnwindSafe(|| {
            if let Some(endpoint) = &self.endpoint {
                endpoint.process(&input, &mut output);
            }
        }));
        if let Err(error) = result {
            output.silence();
            godot_error!(
                "Rust native audio effect panicked: {}",
                crate::runtime::panic_text(error.as_ref())
            );
        } else {
            output.finish();
        }
    }
    fn process_silence(&self) -> bool {
        contain("process_silence", || {
            self.endpoint
                .as_ref()
                .is_some_and(|endpoint| endpoint.process_silence())
        })
    }
}

#[derive(GodotClass)]
#[class(base=AudioStreamPlayback,tool,init)]
pub struct RustAudioPlayback {
    endpoint: Option<Arc<dyn Playback>>,
    base: Base<AudioStreamPlayback>,
}
#[godot_api]
impl IAudioStreamPlayback for RustAudioPlayback {
    fn start(&mut self, from: f64) {
        contain("start", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.start(from);
            }
        });
    }
    fn stop(&mut self) {
        contain("stop", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.stop();
            }
        });
    }
    fn is_playing(&self) -> bool {
        contain("is_playing", || {
            self.endpoint
                .as_ref()
                .is_some_and(|endpoint| endpoint.is_playing())
        })
    }
    fn get_playback_position(&self) -> f64 {
        contain("position", || {
            self.endpoint
                .as_ref()
                .map_or(0.0, |endpoint| endpoint.position())
        })
    }
    fn get_loop_count(&self) -> i32 {
        contain("loop_count", || {
            self.endpoint
                .as_ref()
                .map_or(0, |endpoint| endpoint.loop_count())
        })
    }
    fn seek(&mut self, position: f64) {
        contain("seek", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.seek(position);
            }
        });
    }
    unsafe fn mix_rawptr(
        &mut self,
        buffer: RawPtr<*mut AudioFrame>,
        rate: f32,
        frames: i32,
    ) -> i32 {
        unsafe { mix(self.endpoint.as_ref(), buffer.ptr(), frames, rate as f64) }
    }
}

#[derive(GodotClass)]
#[class(base=AudioStreamPlaybackResampled,tool,init)]
pub struct RustAudioPlaybackResampled {
    endpoint: Option<Arc<dyn Playback>>,
    #[init(val = 48000.0)]
    sampling_rate: f32,
    base: Base<AudioStreamPlaybackResampled>,
}
#[godot_api]
impl IAudioStreamPlaybackResampled for RustAudioPlaybackResampled {
    fn start(&mut self, from: f64) {
        contain("resampled_start", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.start(from);
            }
        });
        self.base_mut().begin_resample();
    }
    fn stop(&mut self) {
        contain("resampled_stop", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.stop();
            }
        });
    }
    fn is_playing(&self) -> bool {
        contain("resampled_playing", || {
            self.endpoint
                .as_ref()
                .is_some_and(|endpoint| endpoint.is_playing())
        })
    }
    fn get_playback_position(&self) -> f64 {
        contain("resampled_position", || {
            self.endpoint
                .as_ref()
                .map_or(0.0, |endpoint| endpoint.position())
        })
    }
    fn get_loop_count(&self) -> i32 {
        contain("resampled_loops", || {
            self.endpoint
                .as_ref()
                .map_or(0, |endpoint| endpoint.loop_count())
        })
    }
    fn seek(&mut self, position: f64) {
        contain("resampled_seek", || {
            if let Some(endpoint) = &self.endpoint {
                endpoint.seek(position);
            }
        });
    }
    fn get_stream_sampling_rate(&self) -> f32 {
        self.sampling_rate
    }
    unsafe fn mix_resampled_rawptr(&mut self, buffer: RawPtr<*mut AudioFrame>, frames: i32) -> i32 {
        unsafe { mix(self.endpoint.as_ref(), buffer.ptr(), frames, 1.0) }
    }
}

/// Constructs a native effect instance with independent synchronized state.
pub fn effect(endpoint: Arc<dyn Effect>) -> Gd<AudioEffectInstance> {
    let mut object = RustAudioEffectInstance::new_gd();
    object.bind_mut().endpoint = Some(endpoint);
    object.upcast()
}
/// The returned object owns no main
/// script/Rc state, so the audio server may release it on its own thread.
pub fn playback(endpoint: Arc<dyn Playback>) -> Gd<AudioStreamPlayback> {
    let mut object = RustAudioPlayback::new_gd();
    object.bind_mut().endpoint = Some(endpoint);
    object.upcast()
}
pub fn resampled_playback(
    endpoint: Arc<dyn Playback>,
    sampling_rate: f32,
) -> Option<Gd<AudioStreamPlayback>> {
    if !sampling_rate.is_finite() || !(8000.0..=384000.0).contains(&sampling_rate) {
        return None;
    }
    let mut object = RustAudioPlaybackResampled::new_gd();
    {
        let mut state = object.bind_mut();
        state.endpoint = Some(endpoint);
        state.sampling_rate = sampling_rate;
        state.base_mut().begin_resample();
    }
    Some(object.upcast())
}

/// Runtime-only AudioEffect configuration. The native resource and each native
/// instance own synchronized state; neither retains a main-thread script owner.
#[derive(GodotClass)]
#[class(base=AudioEffect,tool,init)]
pub struct RustAudioEffect {
    factory: Option<Arc<dyn Fn() -> Arc<dyn Effect> + Send + Sync>>,
    base: Base<AudioEffect>,
}
#[godot_api]
impl IAudioEffect for RustAudioEffect {
    fn instantiate(&mut self) -> Option<Gd<AudioEffectInstance>> {
        contain("effect_factory", || {
            self.factory.as_ref().map(|factory| effect(factory()))
        })
    }
}
pub fn effect_resource(
    factory: impl Fn() -> Arc<dyn Effect> + Send + Sync + 'static,
) -> Gd<AudioEffect> {
    let mut object = RustAudioEffect::new_gd();
    object.bind_mut().factory = Some(Arc::new(factory));
    object.upcast()
}

/// Runtime-only AudioStream. Persist author configuration in a separate Resource
/// and reconstruct this stream through the factory after loading that config.
#[derive(GodotClass)]
#[class(base=AudioStream,tool,init)]
pub struct RustAudioStream {
    factory: Option<Arc<dyn Fn() -> Arc<dyn Playback> + Send + Sync>>,
    resampling: Option<f32>,
    base: Base<AudioStream>,
}
#[godot_api]
impl IAudioStream for RustAudioStream {
    fn instantiate_playback(&self) -> Option<Gd<AudioStreamPlayback>> {
        contain("stream_factory", || {
            let endpoint = (self.factory.as_ref()?)();
            if let Some(rate) = self.resampling {
                resampled_playback(endpoint, rate)
            } else {
                Some(playback(endpoint))
            }
        })
    }
    fn get_stream_name(&self) -> GString {
        "Rust native synchronized stream".into()
    }
    fn is_monophonic(&self) -> bool {
        false
    }
}
pub fn stream_resource(
    factory: impl Fn() -> Arc<dyn Playback> + Send + Sync + 'static,
    resampling: Option<f32>,
) -> Option<Gd<AudioStream>> {
    if resampling.is_some_and(|rate| !rate.is_finite() || !(8000.0..=384000.0).contains(&rate)) {
        return None;
    }
    let mut object = RustAudioStream::new_gd();
    {
        let mut state = object.bind_mut();
        state.factory = Some(Arc::new(factory));
        state.resampling = resampling;
    }
    Some(object.upcast())
}
