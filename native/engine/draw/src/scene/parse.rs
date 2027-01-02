//! Reads what the app sends: a line of JSON that describes the scene, and the pixels of
//! everything in it that's new, one after the other.

use serde::Deserialize;

use super::{
    Layer, Moving,
    ambience::Light,
    image::Image,
    sim::{Grid, Places},
    sprite::{Anchor, Clip, Sprite},
    text::{Font, Glyph},
    world::Map,
};

/// No side of anything is longer than this, in pixels or tiles.
const LONGEST: usize = 16_384;

/// A change to the scene: how it looks from now on, and what the engine doesn't have yet.
#[derive(Debug)]
pub struct Update {
    pub(super) layers: Vec<Layer>,
    pub(super) parts: Vec<(String, Part)>,
}

#[derive(Debug)]
pub(super) enum Part {
    Picture(Moving),
    Sprite(Sprite),
    Map(Box<Map>),
    Font(Font),
}

#[derive(Deserialize)]
struct Header {
    layers: Vec<Layer>,
    #[serde(default)]
    parts: Vec<PartHeader>,
}

#[derive(Deserialize)]
struct PartHeader {
    key: String,
    #[serde(flatten)]
    what: What,
}

/// What a part is, without its pixels. Those follow in the order given at each.
#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
enum What {
    /// RGBA, one frame after the other.
    Picture {
        width: usize,
        height: usize,
        /// Milliseconds for each frame.
        ms: Vec<f64>,
    },
    /// RGBA, one picture after the other.
    Sprite {
        width: i32,
        height: i32,
        anchor: Anchor,
        /// Width and height of each picture.
        sizes: Vec<(usize, usize)>,
        clips: std::collections::HashMap<String, Clip>,
        fallback: String,
        #[serde(default)]
        fixed: bool,
    },
    /// A byte per tile (0: free), then what's under the people and what's over them, in
    /// RGBA.
    Map {
        side: bool,
        wrap_x: bool,
        wrap_y: bool,
        columns: usize,
        rows: usize,
        tile_width: usize,
        tile_height: usize,
        spots: Vec<(String, f64, f64)>,
        spawns: Vec<(String, f64, f64)>,
        shots: Vec<(String, f64, f64)>,
        lights: Vec<Light>,
    },
    /// A byte per pixel (0: dark), one character after the other.
    Font {
        height: i32,
        gap: f64,
        /// Advance, width and height of each.
        glyphs: Vec<(char, f64, usize, usize)>,
    },
}

impl Update {
    pub fn parse(header: &[u8], bytes: &[u8]) -> Result<Self, String> {
        let header: Header = serde_json::from_slice(header).map_err(|e| e.to_string())?;
        let mut left = Bytes(bytes);
        let mut parts = Vec::with_capacity(header.parts.len());
        for PartHeader { key, what } in header.parts {
            let part = read(what, &mut left).ok_or_else(|| format!("{key} has the wrong size"))?;
            parts.push((key, part));
        }
        if !left.0.is_empty() {
            return Err(format!("{} bytes too many", left.0.len()));
        }
        Ok(Self {
            layers: header.layers,
            parts,
        })
    }
}

struct Bytes<'a>(&'a [u8]);

impl<'a> Bytes<'a> {
    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let (taken, left) = self.0.split_at_checked(n)?;
        self.0 = left;
        Some(taken)
    }

    fn image(&mut self, width: usize, height: usize) -> Option<Image> {
        let fits = (1..=LONGEST).contains(&width) && (1..=LONGEST).contains(&height);
        fits.then(|| self.take(width * height * 4))
            .flatten()
            .and_then(|rgba| Image::from_bytes(width, height, rgba))
    }
}

fn read(what: What, bytes: &mut Bytes) -> Option<Part> {
    Some(match what {
        What::Picture { width, height, ms } => {
            let frames: Option<_> = ms.iter().map(|_| bytes.image(width, height)).collect();
            Part::Picture(Moving {
                frames: frames?,
                ms,
            })
        }
        What::Sprite {
            width,
            height,
            anchor,
            sizes,
            clips,
            fallback,
            fixed,
        } => {
            let most = LONGEST as i32;
            if !(0..=most).contains(&width) || !(0..=most).contains(&height) {
                return None;
            }
            let frames: Option<_> = sizes.iter().map(|(w, h)| bytes.image(*w, *h)).collect();
            Part::Sprite(Sprite {
                width,
                height,
                anchor,
                frames: frames?,
                clips,
                fallback,
                fixed,
            })
        }
        What::Map {
            side,
            wrap_x,
            wrap_y,
            columns,
            rows,
            tile_width,
            tile_height,
            spots,
            spawns,
            shots,
            lights,
        } => {
            let fits = |tiles: usize, size: usize| {
                (1..=LONGEST).contains(&tiles)
                    && (1..=LONGEST).contains(&size)
                    && tiles * size <= LONGEST
            };
            if !fits(columns, tile_width) || !fits(rows, tile_height) {
                return None;
            }
            let solid = bytes.take(columns * rows)?;
            let (width, height) = (columns * tile_width, rows * tile_height);
            Part::Map(Box::new(Map {
                grid: Grid {
                    side,
                    wrap_x,
                    wrap_y,
                    columns: columns as i32,
                    rows: rows as i32,
                    tile_width: tile_width as i32,
                    tile_height: tile_height as i32,
                    solid: solid.iter().map(|&b| b != 0).collect(),
                },
                places: Places { spots, spawns },
                shots,
                lights,
                below: bytes.image(width, height)?,
                above: bytes.image(width, height)?,
            }))
        }
        What::Font {
            height,
            gap,
            glyphs,
        } => {
            let mut font = Font {
                height: height.clamp(1, LONGEST as i32),
                gap,
                glyphs: Default::default(),
            };
            for (c, advance, width, height) in glyphs {
                if width > LONGEST || height > LONGEST {
                    return None;
                }
                let glyph = Glyph {
                    advance,
                    width: width as i32,
                    lit: bytes
                        .take(width * height)?
                        .iter()
                        .map(|&b| b != 0)
                        .collect(),
                };
                font.glyphs.insert(c, glyph);
            }
            Part::Font(font)
        }
    })
}
