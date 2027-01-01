//! The time of day, the light and the weather in a world. Follows
//! backend/app/world/ambience.py: all of it is worked out from the clock.

use std::{collections::HashMap, f64::consts::PI};

use serde::Deserialize;

use super::{
    Local,
    image::{Image, Rgb, mix},
    python::{Random, round, wrap},
    sim::Grid,
};

const WHITE: Rgb = [255; 3];
const NIGHT: Rgb = [66, 76, 138];
/// The colour of the light by the sun's height in degrees.
const DAWN: [(f64, Rgb); 6] = [
    (-14.0, NIGHT),
    (-7.0, [92, 92, 158]),
    (-2.0, [168, 134, 168]),
    (4.0, [255, 206, 176]),
    (14.0, [255, 244, 226]),
    (24.0, WHITE),
];
const DUSK: [(f64, Rgb); 6] = [
    (-14.0, NIGHT),
    (-7.0, [88, 82, 150]),
    (-2.0, [178, 116, 140]),
    (4.0, [255, 184, 128]),
    (14.0, [255, 236, 208]),
    (24.0, WHITE),
];
/// Lamps start to glow, and are fully on.
const LIT: (f64, f64) = (5.0, -5.0);

/// Where the time of day comes from.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Clock {
    /// Always bright, but routines still follow the real time.
    Off,
    Real,
    /// A whole day takes this many minutes.
    Fast(f64),
    /// Always this many minutes after midnight.
    Fixed(f64),
}

impl Clock {
    pub fn hour(self, now: f64, local: &Local) -> f64 {
        match self {
            Self::Fixed(minutes) => minutes / 60.0,
            Self::Fast(minutes) => wrap(now / (minutes * 60.0) * 24.0, 24.0),
            Self::Off | Self::Real => {
                f64::from(local.hour)
                    + f64::from(local.minute) / 60.0
                    + f64::from(local.second) / 3600.0
            }
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Weather {
    Clear,
    Cloudy,
    Fog,
    Rain,
    Storm,
    Snow,
}

impl Weather {
    fn dims(self) -> Option<Rgb> {
        match self {
            Self::Clear => None,
            Self::Cloudy => Some([212, 218, 226]),
            Self::Fog => Some([222, 226, 230]),
            Self::Rain => Some([172, 184, 204]),
            Self::Storm => Some([132, 142, 172]),
            Self::Snow => Some([226, 232, 244]),
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::Clear => "clear",
            Self::Cloudy => "cloudy",
            Self::Fog => "fog",
            Self::Rain => "rain",
            Self::Storm => "storm",
            Self::Snow => "snow",
        }
    }
}

/// How a world looks right now.
#[derive(Clone, Copy, Debug)]
pub struct Ambience {
    hour: f64,
    pub phase: &'static str,
    pub weather: Weather,
    tint: Rgb,
    /// 0 by day, 1 with all lamps on.
    pub dark: f64,
}

impl Ambience {
    pub fn new(
        clock: Clock,
        weather: Weather,
        hour: f64,
        place: (f64, f64),
        local: &Local,
    ) -> Self {
        let (mut tint, mut dark, mut phase) = (WHITE, 0.0, "day");
        if clock != Clock::Off {
            let offset = f64::from(local.utc_offset) / 3600.0;
            let (height, rising) = sun(hour, local.day_of_year, place, offset);
            let keys = if rising { &DAWN } else { &DUSK };
            tint = if height <= keys[0].0 {
                keys[0].1
            } else {
                keys[keys.len() - 1].1
            };
            for pair in keys.windows(2) {
                let ((h0, c0), (h1, c1)) = (pair[0], pair[1]);
                if (h0 < height && height < h1) || height == h1 {
                    tint = between(c0, c1, (height - h0) / (h1 - h0));
                    break;
                }
            }
            dark = ((LIT.0 - height) / (LIT.0 - LIT.1)).clamp(0.0, 1.0);
            phase = if height < -7.0 {
                "night"
            } else if height > 10.0 {
                "day"
            } else if rising {
                "dawn"
            } else {
                "dusk"
            };
        }
        if let Some(dims) = weather.dims() {
            // At night it's dark already.
            let dims = between(dims, WHITE, 0.75 * dark);
            for (tint, dims) in tint.iter_mut().zip(dims) {
                *tint = (u32::from(*tint) * u32::from(dims) / 255) as u8;
            }
            dark = match weather {
                Weather::Rain => dark.max(0.35),
                Weather::Storm => dark.max(0.6),
                _ => dark,
            };
        }
        Self {
            hour,
            phase,
            weather,
            tint,
            dark,
        }
    }
}

fn between(a: Rgb, b: Rgb, k: f64) -> Rgb {
    std::array::from_fn(|i| {
        let (a, b) = (f64::from(a[i]), f64::from(b[i]));
        round(a + (b - a) * k) as u8
    })
}

/// How many degrees the sun is above the horizon, and whether it's still rising.
fn sun(hour: f64, day: i32, (mut lat, mut lon): (f64, f64), utc_offset: f64) -> (f64, bool) {
    if lat == 0.0 && lon == 0.0 {
        // Nobody said where: the middle of the time zone, halfway up.
        (lat, lon) = (40.0, utc_offset * 15.0);
    }
    let b = 2.0 * PI * f64::from(day - 81) / 364.0;
    let minutes = 9.87 * (2.0 * b).sin() - 7.53 * b.cos() - 1.5 * b.sin();
    let tilt = 23.44_f64.to_radians() * (2.0 * PI * f64::from(284 + day) / 365.0).sin();
    let solar = hour - utc_offset + lon / 15.0 + minutes / 60.0;
    let angle = (wrap(solar - 12.0 + 12.0, 24.0) - 12.0) * 15.0;
    let lat = lat.to_radians();
    let s = lat.sin() * tilt.sin() + lat.cos() * tilt.cos() * angle.to_radians().cos();
    (s.clamp(-1.0, 1.0).asin().to_degrees(), angle < 0.0)
}

/// A lamp (no size) or a lit window on a map.
#[derive(Clone, Debug, Deserialize)]
pub struct Light {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub radius: f64,
    pub color: Rgb,
    /// From and to, in minutes after midnight. None: all night.
    pub hours: Option<(f64, f64)>,
}

impl Light {
    fn on(&self, hour: f64) -> bool {
        let minute = hour * 60.0;
        self.hours.is_none_or(|(from, to)| {
            if from <= to {
                from <= minute && minute < to
            } else {
                minute >= from || minute < to
            }
        })
    }

    fn is_window(&self) -> bool {
        self.w >= 1.0 && self.h >= 1.0
    }
}

/// The lights that are on and reach into the view, placed in it.
pub fn visible_lights(
    lights: &[Light],
    amb: &Ambience,
    (cx, cy): (i32, i32),
    (vw, vh): (i32, i32),
    grid: &Grid,
) -> Vec<Light> {
    if amb.dark <= 0.0 {
        return vec![];
    }
    let mut out = vec![];
    for light in lights.iter().filter(|l| l.on(amb.hour)) {
        let (r, w, h) = (light.radius, light.w, light.h);
        let (mut x, mut y) = (light.x - f64::from(cx), light.y - f64::from(cy));
        if grid.wrap_x {
            x = wrap(x + r + w, grid.width()) - r - w;
        }
        if grid.wrap_y {
            y = wrap(y + r + h, grid.height()) - r - h;
        }
        if x + w + r >= 0.0 && y + h + r >= 0.0 && x - r <= f64::from(vw) && y - r <= f64::from(vh)
        {
            out.push(Light {
                x,
                y,
                ..light.clone()
            });
        }
    }
    out
}

/// Colours lit windows. Before anyone is drawn, so that people pass in front.
pub fn draw_windows(view: &mut Image, lights: &[Light], amb: &Ambience) {
    for light in lights.iter().filter(|l| l.is_window()) {
        let [r, g, b] = between(light.color, WHITE, 0.25);
        let strength = round(235.0 * amb.dark) as u8;
        let size = (round(light.w), round(light.h));
        view.under((round(light.x), round(light.y)), size, |pixel, _, _| {
            mix(pixel, [r, g, b, 255], strength);
        });
    }
}

/// The shapes of pools of light, kept because they take a while to work out.
#[derive(Default)]
pub struct Glows(HashMap<(i32, Rgb, i32), Vec<Rgb>>);

impl Glows {
    fn get(&mut self, radius: i32, color: Rgb, level: i32) -> &[Rgb] {
        let key = (radius, color, level);
        if self.0.len() > 64 && !self.0.contains_key(&key) {
            self.0.clear();
        }
        self.0.entry(key).or_insert_with(|| {
            let fade = |v: u8| {
                let v = f64::from(v.saturating_sub(75));
                round(255.0 * (v / 180.0).powf(1.2) * f64::from(level) / 16.0) as u32
            };
            pool(radius)
                .into_iter()
                .map(|v| color.map(|c| (fade(v) * u32::from(c) / 255) as u8))
                .collect()
        })
    }
}

/// Pillow's round gradient (256 × 256, brightest in the middle), made `radius` × 2 wide
/// with its bilinear filter.
fn pool(radius: i32) -> Vec<u8> {
    const FULL: usize = 256;
    let size = (radius * 2) as usize;
    let gradient: Vec<u8> = (0..FULL * FULL)
        .map(|i| {
            let (x, y) = ((i % FULL) as i32 - 128, (i / FULL) as i32 - 128);
            255 - (f64::from((x * x + y * y) * 2).sqrt() as i32).min(255) as u8
        })
        .collect();

    // For each pixel of the small side: where to start, and how much of each to take.
    let scale = FULL as f64 / size as f64;
    let reach = scale.max(1.0);
    let parts: Vec<(usize, Vec<i32>)> = (0..size)
        .map(|i| {
            let centre = (i as f64 + 0.5) * scale;
            let from = (centre - reach + 0.5).max(0.0) as usize;
            let to = ((centre + reach + 0.5) as usize).min(FULL);
            let weigh =
                |x: usize| (1.0 - ((x as f64 - centre + 0.5) * (1.0 / reach)).abs()).max(0.0);
            let total: f64 = (from..to).map(weigh).sum();
            let fixed = |w: f64| (0.5 + w / total * f64::from(1 << 22)) as i32;
            (from, (from..to).map(|x| fixed(weigh(x))).collect())
        })
        .collect();
    let take = |part: &(usize, Vec<i32>), pixel: &dyn Fn(usize) -> u8| {
        let weighed = part.1.iter().enumerate();
        let sum: i32 = weighed.map(|(i, w)| i32::from(pixel(part.0 + i)) * w).sum();
        ((sum + (1 << 21)) >> 22).clamp(0, 255) as u8
    };
    let narrow: Vec<u8> = (0..FULL * size)
        .map(|i| take(&parts[i % size], &|x| gradient[i / size * FULL + x]))
        .collect();
    (0..size * size)
        .map(|i| take(&parts[i / size], &|y| narrow[y * size + i % size]))
        .collect()
}

/// Darkens the finished view by the light that falls on it: the sky's, and a pool around
/// every lamp and window.
pub fn shade(
    view: &mut Image,
    lights: &[Light],
    amb: &Ambience,
    now: f64,
    glows: &mut Glows,
    lit: &mut Image,
) {
    let mut tint = amb.tint;
    if amb.weather == Weather::Storm {
        tint = between(tint, [225, 230, 255], flash(now));
    }
    if tint == WHITE && lights.is_empty() {
        return;
    }
    let (w, h) = (view.width, view.height);
    lit.reset(w, h);
    lit.fill(0, 0, w - 1, h - 1, tint);
    let level = round(amb.dark * 16.0).max(1);
    for light in lights {
        let r = round(light.radius);
        let at = (
            round(light.x + light.w / 2.0) - r,
            round(light.y + light.h / 2.0) - r,
        );
        let glow = glows.get(r, light.color, level);
        lit.under(at, (r * 2, r * 2), |pixel, x, y| {
            let add = glow[(y * r * 2 + x) as usize];
            for (pixel, add) in pixel.iter_mut().zip(add) {
                *pixel = pixel.saturating_add(add);
            }
        });
    }
    for light in lights.iter().filter(|l| l.is_window()) {
        lit.fill(
            round(light.x),
            round(light.y),
            round(light.x + light.w) - 1,
            round(light.y + light.h) - 1,
            between(tint, WHITE, amb.dark),
        );
    }
    for (pixel, lit) in view.pixels.iter_mut().zip(&lit.pixels) {
        for (pixel, lit) in pixel.iter_mut().zip(&lit[..3]) {
            *pixel = (u32::from(*pixel) * u32::from(*lit) / 255) as u8;
        }
    }
}

/// Lightning: one soft flash about every 24 seconds, never a strobe.
fn flash(now: f64) -> f64 {
    let slot = (now / 24.0).floor().max(0.0);
    let since = now - slot * 24.0 - Random::new(slot as u64).uniform(2.0, 22.0);
    if (0.0..0.35).contains(&since) {
        0.7 * (1.0 - since / 0.35)
    } else {
        0.0
    }
}

/// A falling drop or flake, wherever it started.
#[derive(Clone, Copy)]
struct Drop {
    x: f64,
    y: f64,
    speed: f64,
    /// Only snow sways.
    sway: f64,
}

/// Rain, snow or fog. Where everything is depends only on the time and the camera, so it
/// falls past the world instead of sticking to the glass.
#[derive(Default)]
pub struct Sky {
    /// What `drops` was made for.
    made_for: Option<(Weather, i32, i32)>,
    drops: Vec<Drop>,
}

impl Sky {
    pub fn draw(&mut self, view: &mut Image, weather: Weather, now: f64, (cx, cy): (i32, i32)) {
        let (wi, hi) = (view.width, view.height);
        let (w, h) = (f64::from(wi), f64::from(hi));
        let area = f64::from(wi * hi);
        let count = match weather {
            Weather::Fog => {
                for pixel in &mut view.pixels {
                    Image::composite(pixel, [206, 214, 222, 96]);
                }
                return;
            }
            Weather::Snow => area / 110.0,
            Weather::Rain => area / 150.0,
            Weather::Storm => area / 90.0,
            Weather::Clear | Weather::Cloudy => return,
        };
        let snow = weather == Weather::Snow;
        #[expect(clippy::approx_constant, reason = "the app uses this number too")]
        const CIRCLE: f64 = 6.28;
        if self.made_for.replace((weather, wi, hi)) != Some((weather, wi, hi)) {
            let mut random = Random::new(11);
            let speeds = if snow { (6.0, 13.0) } else { (70.0, 110.0) };
            self.drops = (0..round(count))
                .map(|_| Drop {
                    x: random.random() * w,
                    y: random.random() * h,
                    speed: random.uniform(speeds.0, speeds.1),
                    sway: if snow { random.random() * CIRCLE } else { 0.0 },
                })
                .collect();
        }
        let (cx, cy) = (f64::from(cx), f64::from(cy));
        // Drops that meet count once.
        let mut wet: Vec<(i32, i32)> = vec![];
        for drop in &self.drops {
            if snow {
                let y = wrap(drop.y + now * drop.speed - cy, h);
                let x = wrap(drop.x + (now * 0.9 + drop.sway).sin() * 2.5 - cx, w);
                wet.push((y as i32, x as i32));
            } else {
                let y = wrap(drop.y + now * drop.speed - cy, h + 6.0) - 3.0;
                let x = wrap(drop.x - now * 12.0 - cx, w);
                wet.extend((y as i32..=(y + 2.0) as i32).map(|y| (y, x as i32)));
            }
        }
        wet.sort_unstable();
        wet.dedup();
        let color = if snow {
            [255, 255, 255, 235]
        } else {
            [196, 220, 255, 170]
        };
        for (y, x) in wet {
            if let Some(pixel) = view.at(x, y) {
                Image::composite(pixel, color);
            }
        }
    }
}
