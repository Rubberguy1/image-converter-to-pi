//! Pixel Pusher sprites without a UI: the same geometry, timing, transparency and
//! Aseprite import as the backend (Python) and the browser studio (JS). Every
//! rule the three share is pinned by `testdata/sprite-golden.json`; see
//! `tests/golden.rs`.

pub mod api;
pub mod aseprite;
pub mod doc;
pub mod geom;
pub mod history;
pub mod pixels;
pub mod project;
pub mod timing;

/// Limits shared with the backend.
pub const MAX_SHEET_SIDE: u32 = 8192;
pub const MAX_SHEET_PIXELS: u64 = 4096 * 4096;
pub const MAX_SHEET_BYTES: usize = 25 * 1024 * 1024;
pub const MAX_FRAME_MS: u32 = 60_000;
pub const MAX_REPEAT: u32 = 256;
pub const MAX_GAP: u32 = 1024;

/// A short random id, like the backend's.
pub fn new_id() -> String {
    use std::hash::{BuildHasher, RandomState};
    // RandomState is seeded from the OS once per thread and differs per call.
    format!("{:08x}", RandomState::new().hash_one(std::time::Instant::now()) as u32)
}

/// Animation names: letters, digits, `_` and `-`, at most 32.
pub fn clean_clip_name(s: &str) -> String {
    s.chars().filter(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-')).take(32).collect()
}

/// `s` cut to `n` characters.
pub fn short(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
