//! Pixel fonts. The app sends the shapes of the characters, so any font it can load
//! works here, and nothing here reads a font file.

use std::collections::HashMap;

use super::{
    image::{Image, Rgb},
    python::round,
};

#[derive(Clone, Debug)]
pub struct Glyph {
    /// How far to the next character.
    pub advance: f64,
    pub width: i32,
    /// Row by row: is this pixel lit?
    pub lit: Vec<bool>,
}

#[derive(Clone, Debug, Default)]
pub struct Font {
    pub height: i32,
    /// Space between characters that isn't part of their advance.
    pub gap: f64,
    pub glyphs: HashMap<char, Glyph>,
}

impl Font {
    fn glyph(&self, c: char) -> Option<&Glyph> {
        self.glyphs.get(&c).or_else(|| self.glyphs.get(&'?'))
    }

    pub fn width(&self, text: &str, scale: i32) -> i32 {
        let (mut total, mut n) = (0.0, 0);
        for c in text.chars() {
            total += self.glyph(c).map_or(0.0, |g| g.advance);
            n += 1;
        }
        if n == 0 {
            return 0;
        }
        round(total + self.gap * f64::from(n - 1)) * scale
    }

    /// Draws one line, only where `allowed`.
    pub fn draw(
        &self,
        on: &mut Image,
        (x, y): (i32, i32),
        text: &str,
        color: Rgb,
        scale: i32,
        allowed: impl Fn(i32, i32) -> bool,
    ) {
        let mut along = 0.0;
        for c in text.chars() {
            let Some(glyph) = self.glyph(c) else { continue };
            let left = x + round(along) * scale;
            let height = glyph.lit.len() as i32 / glyph.width.max(1);
            on.under(
                (left, y),
                (glyph.width * scale, height * scale),
                |pixel, gx, gy| {
                    if glyph.lit[(gy / scale * glyph.width + gx / scale) as usize]
                        && allowed(left + gx, y + gy)
                    {
                        *pixel = [color[0], color[1], color[2], 255];
                    }
                },
            );
            along += glyph.advance + self.gap;
        }
    }

    /// Breaks text into lines of at most `width` pixels, at spaces where possible.
    pub fn wrap(&self, text: &str, scale: i32, width: i32) -> Vec<String> {
        let fits = |s: &str| self.width(s, scale) <= width;
        let mut lines = vec![];
        for paragraph in text.split('\n') {
            let mut line = String::new();
            for word in paragraph.split(' ') {
                let longer = if line.is_empty() {
                    word.to_owned()
                } else {
                    format!("{line} {word}")
                };
                if fits(&longer) {
                    line = longer;
                    continue;
                }
                if !line.is_empty() {
                    lines.push(std::mem::take(&mut line));
                }
                let mut rest = word;
                while rest.chars().count() > 1 && !fits(rest) {
                    // As many characters as fit, but at least one.
                    let mut ends = rest.char_indices().map(|(at, c)| at + c.len_utf8());
                    let mut cut = ends.next().unwrap_or(rest.len());
                    for end in ends {
                        if !fits(&rest[..end]) {
                            break;
                        }
                        cut = end;
                    }
                    lines.push(rest[..cut].to_owned());
                    rest = &rest[cut..];
                }
                line = rest.to_owned();
            }
            lines.push(line);
        }
        lines
    }
}
