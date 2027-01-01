//! Decoding sheets and applying a sprite's transparency rule.

use crate::{MAX_SHEET_BYTES, MAX_SHEET_PIXELS, MAX_SHEET_SIDE};
use image::{ImageFormat, ImageReader, RgbaImage};
use std::io::Cursor;

/// The formats the backend takes, by extension.
pub const SHEET_EXTENSIONS: [&str; 4] = ["png", "gif", "webp", "bmp"];

fn reader(bytes: &[u8]) -> Result<(ImageReader<Cursor<&[u8]>>, &'static str), String> {
    if bytes.len() > MAX_SHEET_BYTES {
        return Err("the file is over 25 MB".into());
    }
    let r = ImageReader::new(Cursor::new(bytes)).with_guessed_format().map_err(|e| e.to_string())?;
    let ext = match r.format() {
        Some(ImageFormat::Png) => "png",
        Some(ImageFormat::Gif) => "gif",
        Some(ImageFormat::WebP) => "webp",
        Some(ImageFormat::Bmp) => "bmp",
        _ => return Err("not a PNG, GIF, WebP or BMP image".into()),
    };
    Ok((r, ext))
}

/// A sheet's size and file extension, from its header. Refuses ones the panel
/// couldn't load (a small file can unpack to more memory than a Pi has).
pub fn probe(bytes: &[u8]) -> Result<(u32, u32, &'static str), String> {
    let (r, ext) = reader(bytes)?;
    let (w, h) = r.into_dimensions().map_err(|e| e.to_string())?;
    if w == 0 || h == 0 {
        return Err("the image is empty".into());
    }
    if w > MAX_SHEET_SIDE || h > MAX_SHEET_SIDE || u64::from(w) * u64::from(h) > MAX_SHEET_PIXELS {
        return Err(format!("{w}×{h} is too large (at most {MAX_SHEET_SIDE} px a side and 16 megapixels)"));
    }
    Ok((w, h, ext))
}

pub fn decode(bytes: &[u8]) -> Result<RgbaImage, String> {
    probe(bytes)?;
    Ok(reader(bytes)?.0.decode().map_err(|e| e.to_string())?.into_rgba8())
}

/// Apply a transparency rule to RGBA pixels in place: "none", "#rrggbb" (that
/// colour becomes transparent), or "auto" (the top-left colour does, unless the
/// image has transparency of its own).
pub fn key(rgba: &mut [u8], rule: &str) {
    let px = rgba.as_chunks_mut::<4>().0;
    let key = match rule {
        "none" => return,
        "auto" => {
            let Some(first) = px.first().copied() else { return };
            if px.iter().any(|p| p[3] < 255) {
                return;
            }
            [first[0], first[1], first[2]]
        }
        hex => match parse_hex(hex) {
            Some(k) => k,
            None => return,
        },
    };
    for p in px.iter_mut().filter(|p| p[..3] == key) {
        p[3] = 0;
    }
}

pub fn parse_hex(s: &str) -> Option<[u8; 3]> {
    let s = s.strip_prefix('#').unwrap_or(s);
    if s.len() != 6 || !s.is_ascii() {
        return None;
    }
    let v = u32::from_str_radix(s, 16).ok()?;
    Some([(v >> 16) as u8, (v >> 8) as u8, v as u8])
}
