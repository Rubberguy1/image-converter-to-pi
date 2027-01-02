//! Music mode: what's playing, over the whole panel. The app draws the same without the
//! engine: `_music_view` in backend/app/scene/runner.py.

use serde::Deserialize;

use super::{
    Fonts, Pace,
    image::{Image, Rgb, fade, mix},
    python::{round, sum, wrap},
};

/// How fast the bars follow what's heard: all the way in 1/12 of a second.
const EASE: f64 = 12.0;
/// How many levels are made up when nobody can hear the music.
const MADE_UP: usize = 24;
/// How far a title moves in a second, in pixels of its font.
const SCROLL: f64 = 20.0;
/// How dark it is behind the title, and how solid the bars are, out of 255.
const SHADE: u8 = 150;
const SOLID: u8 = 215;
/// The gradient is worked out this small at most, and then enlarged.
const GRADIENT: i32 = 32;

#[derive(Clone, Debug, Deserialize)]
pub struct Spec {
    /// Should it be there? If that changes, it fades.
    pub up: bool,
    /// How long that takes.
    seconds: f64,
    /// The album art...
    #[serde(default)]
    pub picture: Option<String>,
    /// ...or a gradient between two colours that moves with the music.
    #[serde(default)]
    colors: Option<[Rgb; 2]>,
    /// 1: the art as it is, 0: black.
    light: f32,
    /// How loud each band of the music is, 0 to 1, if somebody can hear it.
    levels: Option<Vec<f64>>,
    /// If not, make something up?
    made_up: bool,
    wave: Option<Wave>,
    pub title: Option<Title>,
}

#[derive(Clone, Debug, Deserialize)]
struct Wave {
    /// The row below the bars.
    bottom: i32,
    /// The height of the loudest.
    tall: i32,
    color: Rgb,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Title {
    pub font: String,
    scale: i32,
    /// Its first row. It goes on to the bottom of the panel.
    top: i32,
    /// Each with its row and colour.
    lines: Vec<(String, i32, Rgb)>,
}

pub struct State {
    /// How much of it is there: 0 to 1.
    blend: f64,
    /// When that was worked out, and if it's been where it should be since.
    at: f64,
    rests: bool,
    /// The levels as they're shown, and since when.
    heard: (Vec<f64>, f64),
    view: Image,
    gradient: Gradient,
}

impl Default for State {
    fn default() -> Self {
        Self {
            blend: 0.0,
            at: 0.0,
            rests: true,
            heard: Default::default(),
            view: Default::default(),
            gradient: Default::default(),
        }
    }
}

impl State {
    /// It's not in the scene any more.
    pub fn leave(&mut self) {
        (self.blend, self.rests) = (0.0, true);
    }

    /// Moves on with fading in or out. Returns whether it hides all that's behind it.
    pub fn step(&mut self, spec: &Spec, now: f64, pace: &mut Pace) -> bool {
        let target = if spec.up { 1.0 } else { 0.0 };
        let passed = if self.rests {
            1.0 / 60.0 // whenever the last picture was, it starts now
        } else {
            (now - self.at).clamp(0.0, 0.5)
        };
        self.at = now;
        if spec.seconds > 0.0 {
            let step = passed / spec.seconds;
            let change = (target - self.blend).min(step).max(-step);
            self.blend = (self.blend + change).clamp(0.0, 1.0);
        } else {
            self.blend = target;
        }
        self.rests = self.blend == target;
        if !self.rests {
            pace.smooth();
        }
        self.blend >= 1.0
    }

    /// Draws it over `base`, as far as it's there. `art` is the picture of this moment.
    pub fn draw(
        &mut self,
        base: &mut Image,
        spec: &Spec,
        art: Option<&Image>,
        fonts: &Fonts,
        now: f64,
        pace: &mut Pace,
    ) {
        if self.blend <= 0.0 {
            return;
        }
        let mut view = std::mem::take(&mut self.view);
        view.reset(base.width, base.height);
        view.fill(0, 0, base.width - 1, base.height - 1, [0; 3]);

        let moves = spec.colors.is_some() || spec.wave.is_some();
        let levels = match &spec.levels {
            _ if !moves => vec![],
            Some(levels) => self.ease(levels, now, pace),
            None if spec.made_up => {
                pace.smooth();
                made_up(MADE_UP, now)
            }
            None => vec![],
        };
        if let Some(colors) = &spec.colors {
            pace.smooth();
            self.gradient.draw(&mut view, *colors, &levels, now);
        } else if let Some(art) = art {
            view.paste(art, (0, 0), 1, false);
        }
        if spec.light < 1.0 {
            for level in view.pixels.iter_mut().flat_map(|pixel| &mut pixel[..3]) {
                *level = (spec.light * f32::from(*level)) as u8;
            }
        }
        if let Some(wave) = spec.wave.as_ref().filter(|_| !levels.is_empty()) {
            wave.draw(&mut view, &levels);
        }
        if let Some(title) = &spec.title {
            title.draw(&mut view, fonts, now, pace);
        }

        if self.blend >= 1.0 {
            std::mem::swap(base, &mut view);
        } else {
            fade(base, &view, self.blend as f32);
        }
        self.view = view;
    }

    /// The levels come in a few times a second. This moves what's shown towards them.
    fn ease(&mut self, levels: &[f64], now: f64, pace: &mut Pace) -> Vec<f64> {
        let (shown, at) = &mut self.heard;
        if shown.len() != levels.len() {
            *shown = levels.to_vec();
        }
        let k = ((now - *at) * EASE).min(1.0);
        *at = now;
        for (shown, &level) in shown.iter_mut().zip(levels) {
            *shown += (level - *shown) * k;
            if (level - *shown).abs() < 0.004 {
                *shown = level;
            }
        }
        if shown != levels {
            pace.smooth();
        }
        shown.clone()
    }
}

/// Something gentle that could be music: `synth_levels` in backend/app/music/levels.py.
fn made_up(n: usize, t: f64) -> Vec<f64> {
    let middle = (n - 1) as f64 / 2.0;
    (0..n)
        .map(|i| {
            let i = i as f64;
            let wave = |x: f64| 0.5 + 0.5 * x.sin();
            let level = 0.18
                + 0.32 * wave(t * (1.1 + 0.23 * i) + i * 1.7)
                + 0.22 * wave(t * 2.9 + i * 0.9)
                + 0.10 * wave(t * 5.3 - i * 0.4);
            (level * (1.0 - ((i - middle) / middle.max(1.0)).abs() * 0.35)).clamp(0.0, 1.0)
        })
        .collect()
}

impl Wave {
    fn draw(&self, on: &mut Image, levels: &[f64]) {
        let bars = levels.len().min((on.width / 2).max(0) as usize).max(4);
        let share = |i: usize| (i * levels.len()) as f64 / bars as f64;
        let wide = f64::from(on.width) / bars as f64;
        let [r, g, b] = self.color;
        for i in 0..bars {
            let from = share(i) as usize;
            let heard = &levels[from..(share(i + 1) as usize).max(from + 1).min(levels.len())];
            let level = sum(heard) / heard.len() as f64;
            let height = round(level * f64::from(self.tall)).max(1);
            let left = round(i as f64 * wide);
            let right = left.max(round((i + 1) as f64 * wide) - 2);
            let size = (right - left + 1, height);
            on.under((left, self.bottom - height), size, |pixel, _, _| {
                mix(pixel, [r, g, b, 255], SOLID);
            });
        }
    }
}

impl Title {
    fn draw(&self, on: &mut Image, fonts: &Fonts, now: f64, pace: &mut Pace) {
        let size = (on.width, on.height - self.top);
        on.under((0, self.top), size, |pixel, _, _| {
            mix(pixel, [0, 0, 0, 255], SHADE);
        });
        let Some(font) = fonts.get(&self.font) else {
            return;
        };
        let room = on.width - 4;
        for (text, y, color) in &self.lines {
            let long = font.width(text, self.scale).max(1);
            let mut line = |left: i32| {
                let (from, to) = (left.max(2), (left + long).min(2 + room.max(1)));
                let seen = |x, _| (from..to).contains(&x);
                font.draw(on, (left, *y), text, *color, self.scale, seen);
            };
            if long <= room {
                line(2);
                continue;
            }
            // It goes round, with a gap between its end and its start.
            let (round, speed) = (long + room / 2, SCROLL * f64::from(self.scale));
            let gone = wrap(now * SCROLL * f64::from(self.scale), f64::from(round));
            line(2 - gone as i32);
            line(2 - gone as i32 + round);
            pace.within((gone.floor() + 1.0 - gone) / speed);
        }
    }
}

/// A slow diagonal gradient, brighter where the music is louder.
#[derive(Default)]
struct Gradient {
    small: Vec<Rgb>,
    /// Halfway: as wide as the panel, but not as tall yet.
    wide: Vec<Rgb>,
    across: Enlarge,
    down: Enlarge,
}

impl Gradient {
    fn draw(&mut self, on: &mut Image, [from, to]: [Rgb; 2], levels: &[f64], t: f64) {
        let (width, height) = (on.width.clamp(2, GRADIENT), on.height.clamp(2, GRADIENT));
        let (w, h) = (f64::from(width), f64::from(height));
        // There and back again, so that it can go on forever.
        let drift = t * 0.12;
        let colors: [Rgb; 256] = std::array::from_fn(|i| {
            let along = 1.0 - (2.0 * wrap(i as f64 / 256.0 + drift, 1.0) - 1.0).abs();
            std::array::from_fn(|c| {
                let (a, b) = (f64::from(from[c]), f64::from(to[c]));
                round(a + (b - a) * along) as u8
            })
        });

        let n = levels.len() as f64;
        let loud = if levels.is_empty() {
            0.4
        } else {
            sum(levels) / n
        };
        let band = |x: i32| levels.get((f64::from(x) / w * n) as usize).unwrap_or(&0.0);
        let columns: Vec<f64> = (0..width)
            .map(|x| (0.45 + 0.4 * loud) + 0.25 * band(x))
            .collect();
        let peak = columns.iter().copied().fold(1.0, f64::max);
        let columns: Vec<u32> = columns
            .iter()
            .map(|c| round(255.0 * c / peak) as u32)
            .collect();

        self.small.clear();
        for y in 0..height {
            let row = 0.85 + 0.15 * (t * 2.0 + f64::from(y) * 0.3).sin();
            let row = round(255.0 * row) as u32;
            for (x, column) in columns.iter().enumerate() {
                let along = ((x as f64 / w) * 0.7 + (f64::from(y) / h) * 0.5) * 256.0;
                let light = column * row / 255;
                self.small.push(colors[along as usize % 256].map(|level| {
                    let level = u32::from(level) * light / 255;
                    round(f64::from(level) * peak).min(255) as u8
                }));
            }
        }

        self.across.prepare(width as usize, on.width as usize);
        self.down.prepare(height as usize, on.height as usize);
        self.wide.clear();
        for row in self.small.chunks_exact(width as usize) {
            let pixels = self.across.steps.iter().map(|step| step.mix(|i| row[i]));
            self.wide.extend(pixels);
        }
        let rows = on.pixels.chunks_exact_mut(on.width.max(1) as usize);
        for (row, step) in rows.zip(&self.down.steps) {
            for (x, pixel) in row.iter_mut().enumerate() {
                let [r, g, b] = step.mix(|i| self.wide[i * on.width as usize + x]);
                *pixel = [r, g, b, 255];
            }
        }
    }
}

/// Pillow's `resize(..., BILINEAR)` in one direction, to the same size or a bigger one.
#[derive(Default)]
struct Enlarge {
    sizes: (usize, usize),
    steps: Vec<Step>,
}

/// What a pixel is made of: this one and the next, and how much of each.
struct Step(usize, [u32; 2]);

impl Enlarge {
    const ONE: f64 = (1 << 22) as f64;

    fn prepare(&mut self, from: usize, to: usize) {
        if self.sizes == (from, to) {
            return;
        }
        self.sizes = (from, to);
        let scale = from as f64 / to as f64;
        self.steps = (0..to)
            .map(|i| {
                let center = (i as f64 + 0.5) * scale;
                let first = (center - 0.5).max(0.0) as usize;
                let last = ((center + 1.5) as usize).min(from);
                let shares = [first, first + 1].map(|i| {
                    let far = (i as f64 - center + 0.5).abs();
                    if i < last { (1.0 - far).max(0.0) } else { 0.0 }
                });
                let all = shares[0] + shares[1];
                Step(first, shares.map(|s| (0.5 + s / all * Self::ONE) as u32))
            })
            .collect();
    }
}

impl Step {
    fn mix(&self, pixel: impl Fn(usize) -> Rgb) -> Rgb {
        let Self(first, [a, b]) = *self;
        let (one, next) = (pixel(first), if b > 0 { pixel(first + 1) } else { [0; 3] });
        std::array::from_fn(|c| {
            let sum = u32::from(one[c]) * a + u32::from(next[c]) * b + (1 << 21);
            (sum >> 22).min(255) as u8
        })
    }
}
