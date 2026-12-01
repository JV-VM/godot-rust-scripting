//! A movie writer selected at engine startup through a compiled author script.
use godot::classes::{
    Engine, IMovieWriter, Image, MovieWriter, ProjectSettings, audio_server::SpeakerMode,
};
use godot::global::Error;
use godot::meta::conv::RawPtr;
use godot::prelude::*;
use std::{
    cell::RefCell,
    ffi::c_void,
    panic::{AssertUnwindSafe, catch_unwind},
};

/// Signed interleaved stereo PCM at 48000 Hz, borrowed only for this frame.
pub trait Writer: Send + Sync + 'static {
    fn begin(&mut self, size: Vector2i, fps: u32, path: &str) -> Error;
    fn frame(&mut self, image: Gd<Image>, stereo: &[i32]) -> Error;
    fn end(&mut self);
}

#[derive(GodotClass)]
#[class(base=MovieWriter, init)]
struct RustMovieWriter {
    base: Base<MovieWriter>,
    extension: String,
    backend: Option<Box<dyn Writer>>,
    samples: Option<usize>,
}

const RATE: u32 = 48000;
#[godot_api]
impl IMovieWriter for RustMovieWriter {
    fn get_audio_mix_rate(&self) -> u32 {
        RATE
    }
    fn get_audio_speaker_mode(&self) -> SpeakerMode {
        SpeakerMode::STEREO
    }
    fn handles_file(&self, path: GString) -> bool {
        !self.extension.is_empty()
            && path
                .get_extension()
                .to_string()
                .eq_ignore_ascii_case(&self.extension)
    }
    fn get_supported_extensions(&self) -> PackedStringArray {
        let mut extensions = PackedStringArray::new();
        if !self.extension.is_empty() {
            extensions.push(self.extension.as_str());
        }
        extensions
    }
    fn write_begin(&mut self, size: Vector2i, fps: u32, path: GString) -> Error {
        self.samples = None;
        if fps == 0 || fps > RATE || size.x < 1 || size.y < 1 {
            return Error::ERR_INVALID_PARAMETER;
        }
        let Some(writer) = self.backend.as_mut() else {
            return Error::ERR_UNCONFIGURED;
        };
        let status = catch_unwind(AssertUnwindSafe(|| {
            writer.begin(size, fps, &path.to_string())
        }))
        .unwrap_or(Error::FAILED);
        if status == Error::OK {
            self.samples = Some((2 * (RATE / fps)) as usize);
        }
        status
    }
    unsafe fn write_frame_rawptr(
        &mut self,
        image: Option<Gd<Image>>,
        audio: RawPtr<*const c_void>,
    ) -> Error {
        let (Some(writer), Some(count), Some(image)) = (self.backend.as_mut(), self.samples, image)
        else {
            return Error::ERR_UNCONFIGURED;
        };
        let ptr = audio.ptr().cast::<i32>();
        if ptr.is_null() || !ptr.is_aligned() {
            return Error::ERR_INVALID_PARAMETER;
        }
        // Godot MovieWriter::add_frame mixes floor(rate/fps) stereo frames into its own
        // int32_t vector before this ptrcall. Rate and channel count are fixed above.
        // Only the initialized prefix is lent, including when fps does not divide RATE.
        let pcm = unsafe { std::slice::from_raw_parts(ptr, count) };
        let status =
            catch_unwind(AssertUnwindSafe(|| writer.frame(image, pcm))).unwrap_or(Error::FAILED);
        if status != Error::OK {
            self.samples = None;
        }
        status
    }
    fn write_end(&mut self) {
        self.samples = None;
        if let Some(mut writer) = self.backend.take() {
            if catch_unwind(AssertUnwindSafe(move || writer.end())).is_err() {
                godot_error!("Rust movie writer panicked during finalization");
            }
        }
    }
}

thread_local! {static ACTIVE: RefCell<Option<Gd<RustMovieWriter>>> = const {RefCell::new(None)};}
pub(crate) fn start() {
    let movie = Engine::singleton().get_write_movie_path();
    if movie.is_empty() {
        return;
    }
    let settings = ProjectSettings::singleton();
    let key = "rust_scripting/movie_writer/script";
    if !settings.has_setting(key) {
        return;
    }
    let Some(script) = settings.get_setting(key).try_to::<GString>().ok() else {
        return;
    };
    let factory = catch_unwind(AssertUnwindSafe(|| {
        crate::bridge::create(&script.to_string()).and_then(|script| script.movie_writer())
    }));
    let (extension, backend) = match factory {
        Ok(Some(writer)) => writer,
        Ok(None) => return,
        Err(_) => {
            godot_error!("Rust movie writer factory panicked");
            return;
        }
    };
    if extension.is_empty()
        || !extension.bytes().all(|c| c.is_ascii_alphanumeric())
        || !movie
            .get_extension()
            .to_string()
            .eq_ignore_ascii_case(extension)
    {
        return;
    }
    let mut native = RustMovieWriter::new_alloc();
    {
        let mut slot = native.bind_mut();
        slot.extension = extension.to_owned();
        slot.backend = Some(backend);
    }
    MovieWriter::add_writer(&native);
    ACTIVE.with(|slot| *slot.borrow_mut() = Some(native));
}

pub(crate) fn shutdown() {
    if let Some(writer) = ACTIVE.with(|slot| slot.borrow_mut().take()) {
        writer.free();
    }
}
