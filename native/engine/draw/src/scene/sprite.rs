//! Characters: which animation they play, how they come and go, and what they say.

use std::collections::HashMap;

use serde::Deserialize;

use super::{
    Fonts, Pace, SMOOTH,
    bubble::{self, Rect},
    image::Image,
    python::{round, sum},
};

/// A character's pictures, cut and ready, and its animations.
#[derive(Clone, Debug, Default)]
pub struct Sprite {
    /// The size of its largest picture; smaller ones are placed in that by `anchor`.
    pub width: i32,
    pub height: i32,
    pub anchor: Anchor,
    pub frames: Vec<Image>,
    pub clips: HashMap<String, Clip>,
    /// The animation for when the one asked for doesn't exist.
    pub fallback: String,
    /// It looks the same whichever way it faces.
    pub fixed: bool,
}

/// Where a small picture sits: -1 left or top, 0 in the middle, 1 right or bottom.
#[derive(Clone, Copy, Debug, Default, Deserialize)]
pub struct Anchor(pub i32, pub i32);

impl Anchor {
    fn offset(self, room: (i32, i32), size: (i32, i32)) -> (i32, i32) {
        let along = |side: i32, room: i32, size: i32| match side {
            0 => (room - size).div_euclid(2),
            1 => room - size,
            _ => 0,
        };
        (along(self.0, room.0, size.0), along(self.1, room.1, size.1))
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct Clip {
    /// Which of the sprite's pictures, one after the other.
    pub frames: Vec<usize>,
    /// Milliseconds for each, or empty: all take 1000 / `fps`.
    #[serde(default)]
    pub ms: Vec<f64>,
    pub fps: f64,
    /// Otherwise it stops at its last picture.
    #[serde(rename = "loop")]
    pub looping: bool,
    #[serde(default)]
    pub flip: bool,
}

impl Clip {
    /// Which entry of `frames` shows `ms` after the start, and for how much longer.
    fn at(&self, mut ms: f64) -> (usize, Option<f64>) {
        let n = self.frames.len();
        if n <= 1 {
            return (0, None);
        }
        if self.ms.len() != n {
            let step = (ms / 1000.0 * self.fps) as usize;
            if !self.looping && step >= n - 1 {
                return (n - 1, None);
            }
            let next = (step + 1) as f64 * 1000.0 / self.fps;
            return (step % n, Some(next - ms));
        }
        if self.looping {
            ms %= sum(&self.ms);
        }
        for (i, length) in self.ms.iter().enumerate() {
            ms -= length;
            if ms < 0.0 {
                return (i, (self.looping || i < n - 1).then_some(-ms));
            }
        }
        (n - 1, None)
    }
}

/// A character in a scene, as the app describes it.
#[derive(Clone, Debug, Deserialize)]
pub struct Spec {
    pub id: String,
    pub sprite: String,
    #[serde(default)]
    pub x: i32,
    #[serde(default)]
    pub y: i32,
    pub scale: i32,
    #[serde(default)]
    pub flip: bool,
    pub bubble: bubble::Style,
    /// None: never leaves.
    #[serde(default)]
    pub presence: Option<Presence>,
    /// It's on top of the music view and hides behind it while nothing happens.
    #[serde(default)]
    pub over_music: bool,
    pub intent: Intent,
}

/// What the app wants a character to do right now.
#[derive(Clone, Debug, Default, Deserialize)]
pub struct Intent {
    pub clip: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub event: Option<Event>,
    /// The animation for once everything is said.
    pub after: String,
    /// The animation for when nothing is going on.
    pub idle: String,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "lowercase")]
pub enum Event {
    Say,
    Notification,
    Track,
    Music,
    Value,
    Time,
}

/// Leaving the panel when nothing happens, and coming back.
#[derive(Clone, Debug, Deserialize)]
pub struct Presence {
    /// False: it only leaves while the music view is up.
    pub leaves: bool,
    pub idle_seconds: f64,
    pub direction: Direction,
    pub exit_clip: String,
    pub enter_clip: String,
    pub exit_seconds: f64,
    pub enter_seconds: f64,
    pub wake_on: Vec<Event>,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Direction {
    Left,
    Right,
    Up,
    Down,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Phase {
    #[default]
    In,
    Leaving,
    Out,
    Entering,
}

impl Phase {
    pub fn name(self) -> &'static str {
        match self {
            Self::In => "in",
            Self::Leaving => "leaving",
            Self::Out => "out",
            Self::Entering => "entering",
        }
    }
}

/// What has to be remembered about a character from one picture to the next.
#[derive(Clone, Debug, Default)]
pub struct State {
    pub clip: Option<String>,
    clip_started: f64,
    /// What's in the bubble, which may outlive the app's wish to say it.
    pub saying: String,
    saying_since: f64,
    /// Arrived while it was off the panel; said once it's there.
    pending: String,
    pub phase: Phase,
    /// 0: never.
    phase_since: f64,
    last_event: f64,
    hiding: bool,
}

/// How a world draws one of its people.
pub struct InWorld {
    /// Top left of its box.
    pub at: (i32, i32),
    pub flip: bool,
    pub walk: Option<String>,
    /// The animation its daily routine asks for.
    pub stop: String,
    pub talks: bool,
}

/// A bubble to draw once everything that could cover it is drawn.
pub struct Bubble {
    text: String,
    who: Rect,
    style: bubble::Style,
    typed: usize,
}

impl Bubble {
    pub fn draw(mut self, on: &mut Image, fonts: &Fonts, shift: (i32, i32)) {
        if let Some(font) = fonts.get(&self.style.font) {
            self.who.x += shift.0;
            self.who.y += shift.1;
            bubble::draw(on, &self.text, self.who, &self.style, font, self.typed);
        }
    }
}

/// Draws the character and returns its bubble, if it's saying something.
pub fn draw(
    on: &mut Image,
    spec: &Spec,
    sprite: &Sprite,
    state: &mut State,
    now: f64,
    world: Option<&InWorld>,
    pace: &mut Pace,
) -> Option<Bubble> {
    let intent = &spec.intent;
    let scale = spec.scale.clamp(1, 16);
    let (w, h) = (sprite.width * scale, sprite.height * scale);
    let (x, y) = world.map_or((spec.x, spec.y), |w| w.at);
    let mut text = if world.is_none_or(|w| w.talks) {
        intent.text.clone()
    } else {
        String::new()
    };
    let mut clip = intent.clip.clone();

    // Coming and going.
    let (mut dx, mut dy) = (0, 0);
    if world.is_some() {
        state.phase = Phase::In;
    } else if let Some(presence) = &spec.presence {
        let woken = intent.event.is_some_and(|e| presence.wake_on.contains(&e));
        let active = !text.is_empty() || !state.pending.is_empty() || woken;
        come_and_go(presence, spec.over_music, active, state, now);
        let leaving = match state.phase {
            Phase::Out => return None,
            Phase::In => None,
            Phase::Leaving => Some(true),
            Phase::Entering => Some(false),
        };
        if let Some(leaving) = leaving {
            let (seconds, travel) = if leaving {
                (presence.exit_seconds, &presence.exit_clip)
            } else {
                (presence.enter_seconds, &presence.enter_clip)
            };
            let way = match presence.direction {
                Direction::Left => x + w,
                Direction::Right => on.width - x,
                Direction::Up => y + h,
                Direction::Down => on.height - y,
            };
            let done = ((now - state.phase_since) / seconds).min(1.0);
            let off = round(f64::from(way) * if leaving { done } else { 1.0 - done });
            (dx, dy) = match presence.direction {
                Direction::Left => (-off, 0),
                Direction::Right => (off, 0),
                Direction::Up => (0, -off),
                Direction::Down => (0, off),
            };
            if !travel.is_empty() {
                clip.clone_from(travel);
            }
            pace.smooth();
        } else if presence.leaves || spec.over_music {
            pace.within(if woken || !intent.text.is_empty() {
                0.1 // to know when it was last needed
            } else {
                state.last_event + presence.idle_seconds - now
            });
        }
    }

    // Typing. The talking animation stops with the last character, the bubble stays on
    // for a moment.
    let style = &spec.bubble;
    let mut typed = 0;
    let here = state.phase == Phase::In;
    if !here {
        if !text.is_empty() {
            state.pending = std::mem::take(&mut text);
        }
    } else {
        if text.is_empty() {
            text = std::mem::take(&mut state.pending);
        }
        state.pending.clear();
        if !text.is_empty() {
            if text != state.saying {
                state.saying.clone_from(&text);
                state.saying_since = now;
            }
        } else if !state.saying.is_empty() {
            let typing = bubble::characters(&state.saying) as f64 / style.cps;
            let end = state.saying_since + typing + style.hold;
            if now < end {
                text.clone_from(&state.saying); // let it finish
                pace.within(end - now);
            } else {
                state.saying.clear();
                pace.within(SMOOTH); // who stepped out to say it goes back in now
            }
        }
        if !text.is_empty() {
            typed = ((now - state.saying_since) * style.cps) as usize;
            if typed < bubble::characters(&text) {
                let next = state.saying_since + (typed + 1) as f64 / style.cps;
                pace.within(next - now);
            } else if matches!(intent.event, None | Some(Event::Say | Event::Notification)) {
                clip.clone_from(&intent.after);
            }
        }
    }

    if let Some(world) = world {
        let calm = matches!(intent.event, None | Some(Event::Value | Event::Time));
        match &world.walk {
            Some(walk) if calm => clip.clone_from(walk),
            _ if intent.event.is_none() && !world.stop.is_empty() => {
                clip.clone_from(&world.stop);
            }
            _ => {}
        }
    }
    if !sprite.clips.contains_key(&clip) {
        clip.clone_from(&sprite.fallback);
    }
    if state.clip.as_ref() != Some(&clip) {
        state.clip = Some(clip.clone());
        state.clip_started = now;
    }

    let (mut frame, mut flip) = (0, spec.flip ^ world.is_some_and(|w| w.flip));
    if let Some(clip) = sprite.clips.get(&clip) {
        flip ^= clip.flip;
        let (i, next) = clip.at((now - state.clip_started) * 1000.0);
        frame = clip.frames.get(i).copied().unwrap_or(0);
        if let Some(next) = next {
            pace.within(next / 1000.0);
        }
    }
    let who = Rect {
        x: x + dx,
        y: y + dy,
        w,
        h,
    };
    if let Some(picture) = sprite.frames.get(frame) {
        let size = (picture.width * scale, picture.height * scale);
        let (ox, oy) = sprite.anchor.offset((w, h), size);
        let at = (who.x + ox, who.y + oy);
        on.paste(picture, at, scale, flip && !sprite.fixed);
    }

    (here && !text.is_empty()).then(|| Bubble {
        text,
        who,
        style: style.clone(),
        typed,
    })
}

fn come_and_go(presence: &Presence, over_music: bool, active: bool, state: &mut State, now: f64) {
    if over_music != state.hiding {
        state.hiding = over_music;
        if over_music {
            if state.phase_since == 0.0 {
                (state.phase, state.phase_since) = (Phase::In, now);
            }
            state.last_event = 0.0; // leave right away
        } else if !presence.leaves && matches!(state.phase, Phase::Out | Phase::Leaving) {
            (state.phase, state.phase_since) = (Phase::Entering, now);
        }
    }
    let entered = |since: f64| (now - since) / presence.enter_seconds;
    if !presence.leaves && !over_music {
        // Always there, but let it finish coming back.
        if state.phase != Phase::Entering || entered(state.phase_since) >= 1.0 {
            state.phase = Phase::In;
        }
        return;
    }
    if state.phase_since == 0.0 {
        state.phase = Phase::In;
        (state.phase_since, state.last_event) = (now, now);
    }
    if active {
        state.last_event = now;
    }
    if state.phase == Phase::In && !active && now - state.last_event >= presence.idle_seconds {
        (state.phase, state.phase_since) = (Phase::Leaving, now);
    }
    if state.phase == Phase::Leaving {
        let gone = ((now - state.phase_since) / presence.exit_seconds).min(1.0);
        if active {
            // Called back halfway: turns around where it is.
            state.phase = Phase::Entering;
            state.phase_since = now - (1.0 - gone) * presence.enter_seconds;
        } else if gone >= 1.0 {
            (state.phase, state.phase_since) = (Phase::Out, now);
        }
    }
    if state.phase == Phase::Out && active {
        (state.phase, state.phase_since) = (Phase::Entering, now);
    }
    if state.phase == Phase::Entering && entered(state.phase_since) >= 1.0 {
        (state.phase, state.phase_since) = (Phase::In, now);
    }
}
