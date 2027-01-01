//! `draw` for the web app. frontend/src/engine/scenePlayer.js is the other side of this.
//!
//! Each preview has an instance of its own, so there's one stage in here. Nothing but
//! numbers can be passed: whatever is bigger is written to, or read from, the memory that
//! the browser and this program share.

use std::{cell::RefCell, time::Duration};

use pixel_draw::{Layout, Local, Picture, Stage, Update};

struct Preview {
    stage: Stage,
    picture: Picture,
    /// The picture the way a canvas wants it: RGBA.
    pixels: Vec<u8>,
}

#[derive(Default)]
struct Shared {
    /// What the web app passes in.
    input: Vec<u8>,
    /// What's wrong with it.
    answer: String,
    preview: Option<Preview>,
}

thread_local! {
    static SHARED: RefCell<Shared> = RefCell::default();
}

fn shared<T>(work: impl FnOnce(&mut Shared) -> T) -> T {
    SHARED.with_borrow_mut(work)
}

/// Starts over with an empty stage of this size.
#[unsafe(no_mangle)]
pub extern "C" fn start(width: usize, height: usize) {
    let stage = Stage::new(Layout {
        panel_width: width,
        panel_height: height,
        wide: 1,
        tall: 1,
        chain: 1,
        parallel: 1,
        orientation: 0,
        cells: vec![],
    });
    let picture = stage.output();
    let pixels = vec![255; width * height * 4];
    shared(|s| {
        s.preview = Some(Preview {
            stage,
            picture,
            pixels,
        });
    });
}

/// Where to write the `size` bytes for [`update`].
#[unsafe(no_mangle)]
pub extern "C" fn input(size: usize) -> *mut u8 {
    shared(|s| {
        s.input.clear();
        s.input.resize(size, 0);
        s.input.as_mut_ptr()
    })
}

/// Changes the scene to what's in the input: `header` bytes of JSON, then the pixels of
/// its parts. Returns the length of what's wrong with it, 0 if nothing is.
#[unsafe(no_mangle)]
pub extern "C" fn update(header: usize) -> usize {
    shared(|s| {
        let input = std::mem::take(&mut s.input);
        s.answer.clear();
        match (input.split_at_checked(header), &mut s.preview) {
            (Some((header, bytes)), Some(preview)) => match Update::parse(header, bytes) {
                Ok(update) => preview.stage.update_scene(update),
                Err(problem) => s.answer = problem,
            },
            _ => s.answer = "nothing to update".into(),
        }
        s.answer.len()
    })
}

/// Draws the moment `now`, in seconds on any clock that only goes forward. Returns in how
/// many seconds the picture changes, or -1 if it stays like this.
#[unsafe(no_mangle)]
pub extern "C" fn draw(
    now: f64,
    hour: i32,
    minute: i32,
    second: i32,
    day_of_year: i32,
    utc_offset: i32,
) -> f64 {
    let local = Local {
        hour,
        minute,
        second,
        day_of_year,
        utc_offset,
    };
    shared(|s| {
        let Some(Preview {
            stage,
            picture,
            pixels,
        }) = &mut s.preview
        else {
            return -1.0;
        };
        let next = stage.draw(Duration::from_secs_f64(now.max(0.0)), &local, picture);
        let rgb = picture.rgb.as_chunks::<3>().0;
        for (to, from) in pixels.as_chunks_mut::<4>().0.iter_mut().zip(rgb) {
            to[..3].copy_from_slice(from);
        }
        next.map_or(-1.0, |next| next.as_secs_f64())
    })
}

/// The last picture: RGBA, row by row.
#[unsafe(no_mangle)]
pub extern "C" fn pixels() -> *const u8 {
    shared(|s| {
        s.preview
            .as_ref()
            .map_or(std::ptr::null(), |p| p.pixels.as_ptr())
    })
}

/// What [`update`] has to say, if it gave a length.
#[unsafe(no_mangle)]
pub extern "C" fn answer() -> *const u8 {
    shared(|s| s.answer.as_ptr())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn say(header: &str, bytes: &[u8]) -> usize {
        input(header.len() + bytes.len());
        shared(|s| {
            s.input[..header.len()].copy_from_slice(header.as_bytes());
            s.input[header.len()..].copy_from_slice(bytes);
        });
        update(header.len())
    }

    fn first_pixel() -> Vec<u8> {
        shared(|s| s.preview.as_ref().unwrap().pixels[..4].to_vec())
    }

    #[test]
    fn plays_what_it_is_given_and_says_what_is_wrong() {
        assert_eq!(draw(0.0, 0, 0, 0, 1, 0), -1.0);
        assert!(say("{}", &[]) > 0); // not started
        start(2, 1);
        let red = r#"{"layers": [{"kind": "fill", "color": [200, 1, 2]}]}"#;
        assert_eq!(say(red, &[]), 0);
        assert_eq!(draw(1.0, 12, 0, 0, 1, 0), -1.0);
        assert_eq!(first_pixel(), [200, 1, 2, 255]);

        // What it can't read changes nothing.
        assert!(say(r#"{"layers": 3}"#, &[]) > 0);
        assert!(say(red, &[1]) > 0);
        assert!(update(99) > 0);
        draw(2.0, 12, 0, 0, 1, 0);
        assert_eq!(first_pixel(), [200, 1, 2, 255]);

        let blinks = r#"{"parts": [{"key": "a", "kind": "picture", "width": 1, "height": 1, "ms": [100, 100]}],
                         "layers": [{"kind": "picture", "picture": "a"}]}"#;
        assert_eq!(say(blinks, &[9, 9, 9, 255, 7, 7, 7, 255]), 0);
        assert!((0.0..=0.1).contains(&draw(2.15, 12, 0, 0, 1, 0)));
        assert_eq!(first_pixel(), [7, 7, 7, 255]);
    }
}
