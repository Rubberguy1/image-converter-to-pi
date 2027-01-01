//! A map with people on it, seen through a camera.

use serde::Deserialize;

use super::{
    Fonts, Local, Pace, SMOOTH, Sprites, States,
    ambience::{self, Ambience, Clock, Glows, Light, Sky, Weather},
    image::Image,
    python::{Random, round, wrap},
    sim::{self, Brain, Camera, Facing, Grid, Person, Places, Tick},
    sprite::{self, Event, InWorld},
};

/// How long the camera rests on each place when it tours the map.
const TOUR_SECONDS: f64 = 20.0;
/// The light and the routines have to keep up with the clock.
const KEEP_UP: f64 = 0.5;
/// After something else was on for longer than this, people are where they'd be by now.
pub const LONG_AWAY: f64 = 60.0;

/// A map, drawn and ready.
#[derive(Clone, Debug, Default)]
pub struct Map {
    pub grid: Grid,
    pub places: Places,
    /// Where the camera stops, in the map's order.
    pub shots: Vec<(String, f64, f64)>,
    pub lights: Vec<Light>,
    /// Under and over the people.
    pub below: Image,
    pub above: Image,
}

/// A world in a scene, as the app describes it.
#[derive(Clone, Debug, Deserialize)]
pub struct Spec {
    pub id: String,
    pub map: String,
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub clock: Clock,
    /// None: no weather at all.
    pub weather: Option<Weather>,
    /// Latitude and longitude. Zeros: nobody said.
    pub place: (f64, f64),
    /// The camera drifts around instead of following the star.
    pub tours: bool,
    pub smoothing: f64,
    /// Who the camera follows.
    pub star: Option<String>,
    pub people: Vec<PersonSpec>,
    /// Makes wandering repeatable, for tests.
    #[serde(default)]
    pub seed: Option<u64>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct PersonSpec {
    #[serde(flatten)]
    pub sprite: sprite::Spec,
    pub spawn: String,
    pub brain: Brain,
    /// Its bubbles are shown. The others only move.
    pub talks: bool,
}

/// What goes on in a world from one picture to the next.
pub struct World {
    /// The map and the people this is about.
    about: (String, Vec<(String, String)>),
    people: Vec<Person>,
    camera: Camera,
    /// Nobody was on the move in the last picture.
    still: bool,
    pub last: f64,
    random: Random,
    sky: Sky,
    hour: f64,
    ambience: Option<Ambience>,
    view: Image,
    lit: Image,
}

impl World {
    fn open(spec: &Spec, map: &Map, hour: f64, now: f64) -> Self {
        let mut people: Vec<Person> = vec![];
        for person in &spec.people {
            people.push(Person::place(
                &map.grid,
                &map.places,
                &person.spawn,
                &person.brain,
                hour,
                &people,
            ));
        }
        Self {
            about: Self::about(spec),
            people,
            camera: Camera::default(),
            still: false,
            last: now,
            random: Random::new(spec.seed.unwrap_or_else(|| now.to_bits())),
            sky: Sky::default(),
            hour,
            ambience: None,
            view: Image::default(),
            lit: Image::default(),
        }
    }

    fn about(spec: &Spec) -> (String, Vec<(String, String)>) {
        let people = spec.people.iter();
        (
            spec.map.clone(),
            people
                .map(|p| (p.sprite.id.clone(), p.spawn.clone()))
                .collect(),
        )
    }

    fn is_about(&self, spec: &Spec) -> bool {
        let (map, people) = &self.about;
        *map == spec.map
            && people.len() == spec.people.len()
            && people
                .iter()
                .zip(&spec.people)
                .all(|((id, spawn), p)| *id == p.sprite.id && *spawn == p.spawn)
    }

    /// For the app's status page.
    pub fn status(&self, spec: &Spec) -> serde_json::Value {
        let minutes = (self.hour * 60.0 + 1e-6) as i32;
        let people = spec.people.iter().zip(&self.people).map(|(spec, p)| {
            let status = serde_json::json!({
                "x": round(p.x),
                "y": round(p.y),
                "moving": p.moving,
                "inside": p.inside,
                "arrived": p.arrived,
                "spot": p.stop.as_ref().map(|s| &s.spot),
            });
            (spec.sprite.id.clone(), status)
        });
        serde_json::json!({
            "time": format!("{:02}:{:02}", minutes / 60 % 24, minutes % 60),
            "phase": self.ambience.map(|a| a.phase),
            "weather": self.ambience.map(|a| a.weather.name()),
            "npcs": people.collect::<serde_json::Map<_, _>>(),
        })
    }
}

/// What a world shares with the rest of the scene.
pub struct Shared<'a> {
    pub sprites: &'a Sprites,
    pub fonts: &'a Fonts,
    pub states: &'a mut States,
    pub glows: &'a mut Glows,
}

pub fn draw(
    base: &mut Image,
    spec: &Spec,
    map: &Map,
    slot: &mut Option<World>,
    shared: &mut Shared,
    (now, local): (f64, &Local),
    pace: &mut Pace,
) {
    let grid = &map.grid;
    let (vw, vh) = (spec.w.clamp(1, 4096), spec.h.clamp(1, 4096));
    let hour = spec.clock.hour(now, local);
    let amb = (spec.clock != Clock::Off || spec.weather.is_some()).then(|| {
        let weather = spec.weather.unwrap_or(Weather::Clear);
        Ambience::new(spec.clock, weather, hour, spec.place, local)
    });
    if slot
        .as_ref()
        .is_none_or(|w| !w.is_about(spec) || now - w.last > LONG_AWAY)
    {
        *slot = Some(World::open(spec, map, hour, now));
    }
    let Some(world) = slot else { return };
    let mut dt = Tick::limit(now - world.last);
    if world.still {
        // The last picture may be a while ago. Whoever starts to move now does so with a
        // step, not with a jump.
        dt = dt.min(SMOOTH);
    }
    (world.last, world.hour, world.ambience) = (now, hour, amb);

    // Live.
    let star = spec
        .people
        .iter()
        .position(|p| Some(&p.sprite.id) == spec.star.as_ref());
    let mut moving = false;
    let mut speaking = vec![false; spec.people.len()];
    let mut stops = vec![String::new(); spec.people.len()];
    for (i, person) in spec.people.iter().enumerate() {
        let event = person.sprite.intent.event;
        let states = &*shared.states;
        let saying = states
            .get(&person.sprite.id)
            .is_some_and(|s| !s.saying.is_empty());
        let addressed = matches!(event, Some(Event::Say | Event::Notification | Event::Track));
        speaking[i] = person.talks && (addressed || saying);
        let mut tick = Tick {
            now,
            dt,
            hour,
            random: &mut world.random,
            paused: addressed || event == Some(Event::Music),
            rests_until: None,
        };
        stops[i] = sim::live(
            &mut world.people,
            i,
            grid,
            &map.places,
            &person.brain,
            &mut tick,
        );
        if let Some(until) = tick.rests_until {
            pace.within((until - now).max(SMOOTH));
        }
        moving |= world.people[i].moving || world.people[i].falling != 0.0;
    }
    let people = &world.people;
    // Indoors nobody is seen, unless they have something to say: then they step out.
    let visible = |i: usize| speaking[i] || !people[i].inside;
    let size_of = |i: usize| {
        let person = &spec.people[i].sprite;
        let scale = person.scale.clamp(1, 16);
        let sprite = shared.sprites.get(&person.sprite);
        sprite.map_or((0, 0), |s| (s.width * scale, s.height * scale))
    };

    // Look.
    let star_is_out = star.is_some_and(visible);
    let mut smoothing = spec.smoothing;
    let tours = !map.shots.is_empty()
        && !star.is_some_and(|s| speaking[s])
        && (spec.tours || (star.is_some() && !star_is_out));
    let focus = if tours {
        // Also to whoever is up, so that a night watch gets seen.
        let mut shots: Vec<_> = map.shots.iter().collect();
        shots.sort_by(|a, b| a.0.cmp(&b.0));
        let mut stops: Vec<_> = shots.iter().map(|s| (s.1, s.2)).collect();
        let outside = people.iter().filter(|p| !p.inside);
        stops.extend(outside.map(|p| (p.x, p.y - 6.0)));
        smoothing = smoothing.min(0.05);
        pace.within(TOUR_SECONDS - wrap(now, TOUR_SECONDS));
        *Random::new((now / TOUR_SECONDS) as u64).choice(&stops)
    } else if let Some(star) = star {
        let half = if star_is_out {
            f64::from(size_of(star).1) / 2.0
        } else {
            0.0
        };
        (people[star].x, people[star].y - half)
    } else if let Some(shot) = map.shots.first() {
        (shot.1, shot.2)
    } else {
        (f64::from(vw) / 2.0, f64::from(vh) / 2.0)
    };
    let camera = world.camera.follow(focus, (vw, vh), grid, dt, smoothing);
    // Without time passing, as in the first picture, there's no telling.
    world.still = !moving && world.camera.rests && dt > 0.0;
    if !world.still {
        pace.smooth();
    }
    pace.within(KEEP_UP);
    if matches!(spec.clock, Clock::Fast(_)) {
        pace.within(0.1);
    }
    match amb.map(|a| a.weather) {
        Some(Weather::Rain | Weather::Storm) => pace.smooth(),
        Some(Weather::Snow) => pace.within(1.0 / 30.0),
        _ => {}
    }

    // Draw.
    let view = &mut world.view;
    view.reset(vw, vh);
    each_visible(&map.below, camera, view, grid, |to, from| *to = from);
    let mut lights = vec![];
    if let Some(amb) = &amb {
        lights = ambience::visible_lights(&map.lights, amb, camera, (vw, vh), grid);
        ambience::draw_windows(view, &lights, amb);
    }
    let mut order: Vec<usize> = (0..people.len()).filter(|&i| visible(i)).collect();
    if !grid.side {
        order.sort_by(|&a, &b| people[a].y.total_cmp(&people[b].y));
    }
    let mut bubbles = vec![];
    for i in order {
        let (person, spec) = (&people[i], &spec.people[i]);
        let Some(sprite) = shared.sprites.get(&spec.sprite.sprite) else {
            continue;
        };
        let (w, h) = size_of(i);
        let (wf, hf) = (f64::from(w), f64::from(h));
        let (mut x, mut y) = (
            person.x - f64::from(camera.0),
            person.y - f64::from(camera.1),
        );
        if grid.wrap_x {
            x = wrap(x + wf, grid.width()) - wf;
        }
        if grid.wrap_y {
            y = wrap(y + hf, grid.height()) - hf;
        }
        let in_world = InWorld {
            at: (round(x - wf / 2.0), round(y - hf)),
            flip: person.facing == Facing::Left,
            walk: walk_clip(sprite, person, grid),
            stop: stops[i].clone(),
            talks: spec.talks,
        };
        let state = shared.states.entry(spec.sprite.id.clone()).or_default();
        let bubble = sprite::draw(
            view,
            &spec.sprite,
            sprite,
            state,
            now,
            Some(&in_world),
            pace,
        );
        bubbles.extend(bubble);
        if Some(i) == star && amb.is_some_and(|a| a.dark > 0.0) {
            // The star carries a lantern, so you can always find it.
            lights.push(Light {
                x,
                y: y - hf / 2.0,
                w: 0.0,
                h: 0.0,
                radius: 20.0,
                color: [255, 214, 150],
                hours: None,
            });
        }
    }
    each_visible(&map.above, camera, view, grid, Image::composite);
    if let Some(amb) = &amb {
        world.sky.draw(view, amb.weather, now, camera);
        ambience::shade(view, &lights, amb, now, shared.glows, &mut world.lit);
    }
    base.paste(view, (spec.x, spec.y), 1, false);
    for bubble in bubbles {
        bubble.draw(base, shared.fonts, (spec.x, spec.y));
    }
}

/// Goes over every pixel of the view and the map's pixel that's there.
fn each_visible(
    map: &Image,
    (cx, cy): (i32, i32),
    view: &mut Image,
    grid: &Grid,
    each: impl Fn(&mut [u8; 4], [u8; 4]),
) {
    let (w, h) = (view.width, view.height);
    for y in 0..h {
        let mut from_y = cy + y;
        if grid.wrap_y {
            from_y = from_y.rem_euclid(map.height);
        } else if from_y < 0 || from_y >= map.height {
            continue;
        }
        let from = &map.pixels[(from_y * map.width) as usize..][..map.width as usize];
        let to = &mut view.pixels[(y * w) as usize..][..w as usize];
        for (x, to) in (cx..).zip(to) {
            let x = if grid.wrap_x {
                x.rem_euclid(map.width)
            } else {
                x
            };
            if let Some(&from) = usize::try_from(x).ok().and_then(|x| from.get(x)) {
                each(to, from);
            }
        }
    }
}

/// The animation for the way someone walks, if it has one.
fn walk_clip(sprite: &sprite::Sprite, person: &Person, grid: &Grid) -> Option<String> {
    let way = match person.facing {
        _ if !person.moving => return None,
        Facing::Left | Facing::Right => "walk_side",
        Facing::Up => "walk_up",
        Facing::Down => "walk_down",
    };
    [way, "walk"]
        .into_iter()
        .skip(usize::from(grid.side))
        .find(|name| sprite.clips.contains_key(*name))
        .map(str::to_owned)
}
