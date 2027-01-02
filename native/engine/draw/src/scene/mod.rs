//! A whole scene that moves by itself: worlds, characters, and pictures the app drew.
//!
//! The app describes a scene as a list of layers, from back to front, and sends the
//! pixels they need once. Everything that happens many times a second is worked out here.

mod ambience;
mod bubble;
mod image;
mod music;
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
/// Time between two steps of a scene that's entirely behind the music view.
const UNSEEN: f64 = 0.25;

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

/// Until when the picture stays as it is, and whether something moves.
#[derive(Clone, Copy, Debug)]
struct Pace(f64, bool);

impl Pace {
    /// Nothing changes, so far.
    const STILL: Self = Self(f64::INFINITY, false);

    /// It changes in this many seconds.
    fn within(&mut self, seconds: f64) {
        self.0 = self.0.min(seconds.max(0.001));
    }

    fn smooth(&mut self) {
        self.within(SMOOTH);
        self.1 = true;
    }

    /// Whatever is due in the middle of a movement waits for the next step of it: an even
    /// rhythm looks better than one that's on time to the millisecond.
    fn next(self) -> Option<f64> {
        let steady = if self.1 { SMOOTH } else { 0.0 };
        self.0.is_finite().then(|| self.0.max(steady))
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
enum Layer {
    /// One colour everywhere.
    Fill {
        color: Rgb,
    },
    /// Something the app drew, maybe moving.
    Picture {
        picture: String,
        #[serde(default)]
        x: i32,
        #[serde(default)]
        y: i32,
    },
    Sprite(Box<sprite::Spec>),
    World(Box<world::Spec>),
    /// What's playing, over all that comes before it.
    Music(Box<music::Spec>),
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
    music: music::State,
    /// When what's behind the music view was last drawn, and if anything moves there.
    behind: (f64, bool),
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
                Layer::Music(music) => {
                    used.extend(music.picture.as_deref());
                    used.extend(music.title.as_ref().map(|title| &*title.font));
                }
            }
        }
        if !self.layers.iter().any(|l| matches!(l, Layer::Music(_))) {
            self.music.leave();
        }
        self.pictures.retain(|key, _| used.contains(&**key));
        self.sprites.retain(|key, _| used.contains(&**key));
        self.maps.retain(|key, _| used.contains(&**key));
        self.fonts.retain(|key, _| used.contains(&**key));
        self.states.retain(|key, _| used.contains(&**key));
        self.worlds.retain(|key, _| used.contains(&**key));
    }

    /// The app is gone: nobody would end what it asked for, so everyone goes back to
    /// what they do on their own. Nobody knows what's playing either.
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
                Layer::Music(music) => music.up = false,
                _ => {}
            }
        }
    }

    /// Draws the moment `now`, in seconds. Returns how long until something changes.
    pub fn draw(&mut self, now: f64, local: &Local, out: &mut Picture) -> Option<f64> {
        let mut pace = Pace::STILL;
        self.base.reset(out.width as i32, out.height as i32);
        let layers = std::mem::take(&mut self.layers);
        let music = layers.iter().position(|l| matches!(l, Layer::Music(_)));
        let (behind, rest) = layers.split_at(music.unwrap_or(0));
        let hidden = match rest.first() {
            Some(Layer::Music(spec)) => self.music.step(spec, now, &mut pace),
            _ => false,
        };
        // Nobody sees what's entirely behind the music view, so it only has to keep going.
        let mut unseen = Pace::STILL;
        if !hidden || now - self.behind.0 >= UNSEEN {
            let pace = if hidden { &mut unseen } else { &mut pace };
            for layer in behind {
                self.draw_layer(layer, now, local, pace);
            }
            self.behind = (now, pace.0.is_finite());
        }
        if hidden && self.behind.1 {
            pace.within(self.behind.0 + UNSEEN - now);
        }
        for layer in rest {
            self.draw_layer(layer, now, local, &mut pace);
        }
        self.layers = layers;
        for (to, from) in out.rgb.as_chunks_mut().0.iter_mut().zip(&self.base.pixels) {
            *to = [from[0], from[1], from[2]];
        }
        pace.next()
    }

    fn draw_layer(&mut self, layer: &Layer, now: f64, local: &Local, pace: &mut Pace) {
        let base = &mut self.base;
        match layer {
            Layer::Fill { color } => base.fill(0, 0, base.width - 1, base.height - 1, *color),
            Layer::Picture { picture, x, y } => {
                let picture = self.pictures.get(picture);
                if let Some(picture) = picture.and_then(|picture| picture.at(now, pace)) {
                    base.paste(picture, (*x, *y), 1, false);
                }
            }
            Layer::Sprite(spec) => {
                if let Some(sprite) = self.sprites.get(&spec.sprite) {
                    let state = self.states.entry(spec.id.clone()).or_default();
                    let bubble = sprite::draw(base, spec, sprite, state, now, None, pace);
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
                    world::draw(base, spec, map, slot, &mut shared, (now, local), pace);
                }
            }
            Layer::Music(spec) => {
                let art = spec.picture.as_ref().and_then(|art| self.pictures.get(art));
                let art = art.and_then(|art| art.at(now, pace));
                self.music.draw(base, spec, art, &self.fonts, now, pace);
            }
        }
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

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};

    use super::{world::LONG_AWAY, *};

    /// A field of 40 by 3 tiles of a pixel, and someone who walks around in it.
    fn field() -> (Value, Vec<u8>) {
        let places = json!([["edge", 0.0, 2.0]]);
        let part = json!({
            "key": "field", "kind": "map", "side": false, "wrap_x": false, "wrap_y": false,
            "columns": 40, "rows": 3, "tile_width": 1, "tile_height": 1,
            "spots": [], "spawns": places, "shots": [], "lights": [],
        });
        (part, vec![0; 40 * 3 * (1 + 4 + 4)])
    }

    fn walker(text: &str) -> Value {
        json!({
            "id": "walker", "sprite": "someone", "x": 0, "y": 0, "scale": 1, "presence": null,
            "bubble": {"font": "", "scale": 1, "side": "auto", "dark": false, "box": null, "radius": 0,
                       "tail": "none", "tail_at": null, "cps": 18.0, "hold": 1.0},
            "intent": {"clip": if text.is_empty() { "" } else { "talk" }, "text": text, "event": null,
                       "after": "", "idle": ""},
            "spawn": "edge", "talks": true,
            "brain": {"wanders": true, "radius": 30, "speed": 10.0, "pause": [0.0, 0.0], "routine": []},
        })
    }

    fn update(text: &str, map: &str, parts: (Value, Vec<u8>)) -> Result<Update, String> {
        let message = json!({
            "parts": if parts.0.is_null() { json!([]) } else { json!([parts.0]) },
            "layers": [
                {"kind": "fill", "color": [9, 9, 9]},
                {"kind": "world", "id": "W", "map": map, "x": 0, "y": 0, "w": 8, "h": 3, "clock": "off",
                 "weather": null, "place": [0.0, 0.0], "tours": false, "smoothing": 1.0,
                 "star": "walker", "people": [walker(text)], "seed": 1},
            ],
        });
        Update::parse(message.to_string().as_bytes(), &parts.1)
    }

    fn nothing() -> (Value, Vec<u8>) {
        (Value::Null, vec![])
    }

    /// Plays from one moment to another and says where the walker is at the end.
    fn play(scene: &mut Scene, from: f64, to: f64) -> i64 {
        let mut out = Picture::new(8, 3);
        let mut now = from;
        while now < to {
            scene.draw(now, &Local::default(), &mut out);
            now += 0.05;
        }
        scene.status()["worlds"]["W"]["npcs"]["walker"]["x"]
            .as_i64()
            .unwrap()
    }

    fn walking() -> (Scene, i64) {
        let mut scene = Scene::default();
        scene.update(update("", "field", field()).unwrap());
        let mut at = (0..).map(|i| f64::from(i) * 0.5);
        let x = at.find_map(|t| Some(play(&mut scene, t, t + 0.5)).filter(|x| *x > 8));
        (scene, x.unwrap())
    }

    #[test]
    fn a_change_to_the_scene_moves_nobody() {
        let (mut scene, x) = walking();
        let now = scene.worlds["W"].as_ref().unwrap().last;
        scene.update(update("Hello", "field", nothing()).unwrap());
        assert!((play(&mut scene, now, now + 0.06) - x).abs() <= 1);
        assert!(scene.maps.contains_key("field"));
    }

    #[test]
    fn a_map_that_is_not_there_yet_moves_nobody_either() {
        let (mut scene, x) = walking();
        let now = scene.worlds["W"].as_ref().unwrap().last;
        // The app is back. It names the map, and sends it when it has drawn it again.
        scene.update(update("", "field", nothing()).unwrap());
        scene.update(update("", "field", field()).unwrap());
        assert!((play(&mut scene, now, now + 0.06) - x).abs() <= 1);

        scene.update(update("", "unknown", nothing()).unwrap());
        let mut out = Picture::new(8, 3);
        assert_eq!(scene.draw(now, &Local::default(), &mut out), None);
        assert!(out.rgb.iter().all(|&level| level == 9));
        assert!(scene.maps.is_empty()); // nothing that's no longer used stays in memory
    }

    #[test]
    fn a_short_break_moves_nobody_and_a_long_one_starts_over() {
        let (mut scene, x) = walking();
        let now = scene.worlds["W"].as_ref().unwrap().last;
        let (soon, late) = (now + LONG_AWAY - 1.0, now + 2.0 * LONG_AWAY);
        assert!((play(&mut scene, soon, soon + 0.06) - x).abs() <= 3);
        assert!(play(&mut scene, late, late + 0.06) <= 1);
    }

    #[test]
    fn nobody_keeps_talking_when_the_app_is_gone() {
        let mut scene = Scene::default();
        scene.update(update("Hello", "field", field()).unwrap());
        scene.leave_alone();
        let Layer::World(world) = &scene.layers[1] else {
            panic!("no world")
        };
        let intent = &world.people[0].sprite.intent;
        assert_eq!((&*intent.clip, &*intent.text), ("", ""));
        play(&mut scene, 0.0, 1.0);
    }

    #[test]
    fn the_music_view_fades_over_a_scene_that_goes_on_behind_it() {
        let music = |up: bool| {
            json!({"kind": "music", "up": up, "seconds": 0.5, "picture": "art", "light": 0.5,
                   "levels": null, "made_up": false, "wave": null, "title": null})
        };
        let scene_with = |music: Value, parts: Value, bytes: &[u8]| {
            let layers = json!([{"kind": "picture", "picture": "blinks"}, music]);
            let message = json!({"parts": parts, "layers": layers}).to_string();
            Update::parse(message.as_bytes(), bytes).unwrap()
        };
        let picture = |key: &str, ms: Value| json!({"key": key, "kind": "picture", "width": 1, "height": 1, "ms": ms});
        let parts = json!([
            picture("art", json!([0])),
            picture("blinks", json!([10, 10]))
        ]);
        let bytes = [200, 200, 200, 255, 0, 0, 0, 255, 9, 9, 9, 255];

        let mut scene = Scene::default();
        scene.update(scene_with(music(true), parts, &bytes));
        let mut out = Picture::new(1, 1);
        let mut play = |scene: &mut Scene, from: f64, seconds: f64| {
            let steps = (seconds * 60.0) as i32;
            let draw = |i| {
                let next = scene.draw(from + f64::from(i) / 60.0, &Local::default(), &mut out);
                (out.rgb[0], next.unwrap())
            };
            (0..steps).map(draw).collect::<Vec<_>>()
        };
        let fades = play(&mut scene, 50.0, 0.45);
        assert!(fades[0].0 < 20 && fades[26].0 > 80);
        assert!(fades.iter().all(|(_, next)| *next <= SMOOTH));
        // Once it's there, what blinks behind it keeps nobody awake.
        play(&mut scene, 50.45, 0.1);
        let there = play(&mut scene, 50.55, 1.0);
        assert!(there.iter().all(|(level, _)| *level == 100));
        assert!(there.iter().any(|(_, next)| *next > 0.2));

        // The app is gone, and with it whoever knows what's playing.
        scene.leave_alone();
        assert!(play(&mut scene, 52.0, 0.3).last().unwrap().0 < 60);
        assert!(play(&mut scene, 52.3, 0.4).last().unwrap().0 <= 9);
        // When it's back, it fades in again.
        scene.update(scene_with(
            json!({"kind": "fill", "color": [7, 7, 7]}),
            json!([]),
            &[],
        ));
        play(&mut scene, 53.0, 0.1);
        scene.update(scene_with(
            music(true),
            json!([picture("art", json!([0]))]),
            &bytes[..4],
        ));
        assert!(play(&mut scene, 53.1, 0.1)[0].0 < 20);
    }

    #[test]
    fn refuses_scenes_that_make_no_sense() {
        let (part, bytes) = field();
        let with = |key: &str, value: Value| {
            let mut part = part.clone();
            part[key] = value;
            (part, bytes.clone())
        };
        let huge = usize::MAX / 2;
        for parts in [
            (part.clone(), bytes[1..].to_vec()),
            (part.clone(), [&bytes[..], &[0]].concat()),
            with("columns", json!(0)),
            with("columns", json!(huge)),
            with("tile_width", json!(huge)),
            with("columns", json!(-1)),
            with("kind", json!("song")),
            with("rows", json!(null)),
        ] {
            assert!(update("", "field", parts).is_err());
        }
        for message in [
            "",
            "{}",
            r#"{"layers": [{"kind": "surprise"}]}"#,
            r#"{"layers": 3}"#,
        ] {
            assert!(Update::parse(message.as_bytes(), &[]).is_err(), "{message}");
        }
    }
}
