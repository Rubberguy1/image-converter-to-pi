//! A whole scene that moves by itself: worlds, characters, and pictures the app drew.
//!
//! The app describes a scene as a list of layers, from back to front, and sends the
//! pixels they need once. Everything that happens many times a second is worked out here.

mod ambience;
mod bubble;
mod image;
mod parse;
mod python;
mod sim;
mod sprite;
mod text;
mod world;

use std::collections::{HashMap, HashSet};

use serde::Deserialize;

use self::{ambience::Glows, image::Image, text::Font, world::World};
pub use self::{image::Rgb, parse::Update};
use crate::Picture;

/// Time between two pictures while something moves.
const SMOOTH: f64 = 1.0 / 60.0;

type Fonts = HashMap<String, Font>;
type Sprites = HashMap<String, sprite::Sprite>;
type States = HashMap<String, sprite::State>;

/// The time on the wall.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct Local {
    pub hour: i32,
    pub minute: i32,
    pub second: i32,
    /// 1 on January 1st.
    pub day_of_year: i32,
    /// Seconds ahead of UTC.
    pub utc_offset: i32,
}

/// Until when the picture stays as it is.
#[derive(Clone, Copy, Debug)]
struct Pace(f64);

impl Pace {
    /// It changes in this many seconds.
    fn within(&mut self, seconds: f64) {
        self.0 = self.0.min(seconds.max(0.001));
    }

    fn smooth(&mut self) {
        self.within(SMOOTH);
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
enum Layer {
    /// One colour everywhere.
    Fill { color: Rgb },
    /// Something the app drew, maybe moving.
    Picture {
        picture: String,
        #[serde(default)]
        x: i32,
        #[serde(default)]
        y: i32,
        #[serde(default = "opaque")]
        opacity: f32,
    },
    Sprite(Box<sprite::Spec>),
    World(Box<world::Spec>),
}

fn opaque() -> f32 {
    1.0
}

/// One picture, or several that play in a loop.
#[derive(Clone, Debug)]
struct Moving {
    frames: Vec<Image>,
    ms: Vec<f64>,
}

impl Moving {
    /// By the clock, so that all copies of an animation are in step.
    fn at(&self, now: f64, pace: &mut Pace) -> Option<&Image> {
        if self.frames.len() > 1 {
            let total = python::sum(&self.ms);
            let t = python::wrap(now * 1000.0, if total > 0.0 { total } else { 100.0 });
            let mut end = 0.0;
            for (frame, ms) in self.frames.iter().zip(&self.ms) {
                end += ms;
                if t < end {
                    pace.within((end - t) / 1000.0);
                    return Some(frame);
                }
            }
        }
        self.frames.last()
    }
}

/// The scene that's on, and everything that goes on in it.
#[derive(Default)]
pub struct Scene {
    layers: Vec<Layer>,
    pictures: HashMap<String, Moving>,
    sprites: Sprites,
    maps: HashMap<String, world::Map>,
    fonts: Fonts,
    states: States,
    worlds: HashMap<String, Option<World>>,
    glows: Glows,
    base: Image,
}

impl Scene {
    /// Changes the scene. Whoever is still in it carries on where they were.
    pub fn update(&mut self, update: Update) {
        for (key, part) in update.parts {
            match part {
                parse::Part::Picture(picture) => drop(self.pictures.insert(key, picture)),
                parse::Part::Sprite(sprite) => drop(self.sprites.insert(key, sprite)),
                parse::Part::Map(map) => drop(self.maps.insert(key, *map)),
                parse::Part::Font(font) => drop(self.fonts.insert(key, font)),
            }
        }
        self.layers = update.layers;

        let mut used: HashSet<&str> = HashSet::new();
        for layer in &self.layers {
            match layer {
                Layer::Fill { .. } => {}
                Layer::Picture { picture, .. } => {
                    used.insert(picture);
                }
                Layer::Sprite(spec) => {
                    used.extend([&*spec.id, &*spec.sprite, &*spec.bubble.font]);
                }
                Layer::World(world) => {
                    used.extend([&*world.id, &*world.map]);
                    for person in &world.people {
                        let spec = &person.sprite;
                        used.extend([&*spec.id, &*spec.sprite, &*spec.bubble.font]);
                    }
                }
            }
        }
        self.pictures.retain(|key, _| used.contains(&**key));
        self.sprites.retain(|key, _| used.contains(&**key));
        self.maps.retain(|key, _| used.contains(&**key));
        self.fonts.retain(|key, _| used.contains(&**key));
        self.states.retain(|key, _| used.contains(&**key));
        self.worlds.retain(|key, _| used.contains(&**key));
    }

    /// The app is gone: nobody would end what it asked for, so everyone goes back to
    /// what they do on their own.
    pub fn leave_alone(&mut self) {
        let rest = |intent: &mut sprite::Intent| {
            intent.clip.clone_from(&intent.idle);
            intent.after.clone_from(&intent.idle);
            intent.text.clear();
            intent.event = None;
        };
        for layer in &mut self.layers {
            match layer {
                Layer::Sprite(spec) => rest(&mut spec.intent),
                Layer::World(world) => {
                    for person in &mut world.people {
                        rest(&mut person.sprite.intent);
                    }
                }
                _ => {}
            }
        }
    }

    /// Draws the moment `now`, in seconds. Returns how long until something changes.
    pub fn draw(&mut self, now: f64, local: &Local, out: &mut Picture) -> Option<f64> {
        let mut pace = Pace(f64::INFINITY);
        let base = &mut self.base;
        base.reset(out.width as i32, out.height as i32);
        for layer in &self.layers {
            match layer {
                Layer::Fill { color } => base.fill(0, 0, base.width - 1, base.height - 1, *color),
                Layer::Picture {
                    picture,
                    x,
                    y,
                    opacity,
                } => {
                    let Some(picture) = self.pictures.get(picture) else {
                        continue;
                    };
                    let Some(picture) = picture.at(now, &mut pace) else {
                        continue;
                    };
                    if *opacity >= 1.0 {
                        base.paste(picture, (*x, *y), 1, false);
                    } else {
                        fade(base, picture, (*x, *y), *opacity);
                    }
                }
                Layer::Sprite(spec) => {
                    if let Some(sprite) = self.sprites.get(&spec.sprite) {
                        let state = self.states.entry(spec.id.clone()).or_default();
                        let bubble = sprite::draw(base, spec, sprite, state, now, None, &mut pace);
                        if let Some(bubble) = bubble {
                            bubble.draw(base, &self.fonts, (0, 0));
                        }
                    }
                }
                Layer::World(spec) => {
                    if let Some(map) = self.maps.get(&spec.map) {
                        let mut shared = world::Shared {
                            sprites: &self.sprites,
                            fonts: &self.fonts,
                            states: &mut self.states,
                            glows: &mut self.glows,
                        };
                        let slot = self.worlds.entry(spec.id.clone()).or_default();
                        let time = (now, local);
                        world::draw(base, spec, map, slot, &mut shared, time, &mut pace);
                    }
                }
            }
        }
        for (to, from) in out.rgb.as_chunks_mut().0.iter_mut().zip(&base.pixels) {
            *to = [from[0], from[1], from[2]];
        }
        pace.0.is_finite().then_some(pace.0)
    }

    /// What's going on, for the app's status page.
    pub fn status(&self) -> serde_json::Value {
        let sprites = self.states.iter().map(|(id, state)| {
            let status = serde_json::json!({"clip": state.clip, "phase": state.phase.name()});
            (id.clone(), status)
        });
        let worlds = self.layers.iter().filter_map(|layer| match layer {
            Layer::World(spec) => {
                let world = self.worlds.get(&spec.id)?.as_ref()?;
                Some((spec.id.clone(), world.status(spec)))
            }
            _ => None,
        });
        serde_json::json!({
            "sprites": sprites.collect::<serde_json::Map<_, _>>(),
            "worlds": worlds.collect::<serde_json::Map<_, _>>(),
        })
    }
}

/// Pillow's `Image.blend`: a picture that's partly there.
fn fade(base: &mut Image, picture: &Image, at: (i32, i32), opacity: f32) {
    base.under(at, (picture.width, picture.height), |under, x, y| {
        let over = picture.pixels[(y * picture.width + x) as usize];
        for (under, over) in under.iter_mut().zip(over) {
            let (a, b) = (f32::from(*under), f32::from(over));
            *under = (a + opacity * (b - a)) as u8;
        }
    });
}
