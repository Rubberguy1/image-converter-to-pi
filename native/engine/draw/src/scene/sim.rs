//! How people walk in a world, and how the camera follows. Follows
//! backend/app/world/sim.py and routine.py step by step.
//!
//! A position is where someone's feet are: the middle of the bottom of its box.

use std::{
    cmp::Reverse,
    collections::{BinaryHeap, HashSet, VecDeque},
};

use serde::Deserialize;

use super::python::{Random, round, wrap};

const GRAVITY: f64 = 96.0;
const FASTEST_FALL: f64 = 240.0;
/// A longer gap between two pictures counts as this much.
const LONGEST_STEP: f64 = 0.1;
/// How many tiles one search for a way may look at.
const SEARCH: usize = 4000;

type Tile = (i32, i32);

/// What's solid on a map.
#[derive(Clone, Debug, Default)]
pub struct Grid {
    /// Seen from the side, with gravity. Otherwise from above.
    pub side: bool,
    pub wrap_x: bool,
    pub wrap_y: bool,
    pub columns: i32,
    pub rows: i32,
    pub tile_width: i32,
    pub tile_height: i32,
    pub solid: Vec<bool>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Facing {
    Left,
    Right,
    Up,
    Down,
}

impl Facing {
    const ALL: [Self; 4] = [Self::Left, Self::Right, Self::Up, Self::Down];

    fn step(self) -> Tile {
        match self {
            Self::Left => (-1, 0),
            Self::Right => (1, 0),
            Self::Up => (0, -1),
            Self::Down => (0, 1),
        }
    }
}

impl Grid {
    pub fn width(&self) -> f64 {
        f64::from(self.columns * self.tile_width)
    }

    pub fn height(&self) -> f64 {
        f64::from(self.rows * self.tile_height)
    }

    fn solid(&self, tile: Tile) -> bool {
        let (x, y) = self.around(tile);
        if x < 0 || y < 0 || x >= self.columns || y >= self.rows {
            return true;
        }
        self.solid[(y * self.columns + x) as usize]
    }

    fn tile_at(&self, x: f64, y: f64) -> Tile {
        (
            (x / f64::from(self.tile_width)).floor() as i32,
            (y / f64::from(self.tile_height)).floor() as i32,
        )
    }

    fn around(&self, (x, y): Tile) -> Tile {
        (
            if self.wrap_x {
                x.rem_euclid(self.columns)
            } else {
                x
            },
            if self.wrap_y {
                y.rem_euclid(self.rows)
            } else {
                y
            },
        )
    }

    fn neighbor(&self, (x, y): Tile, facing: Facing) -> Tile {
        let (dx, dy) = facing.step();
        self.around((x + dx, y + dy))
    }

    /// The closest free tile that isn't in `avoid`.
    fn nearest_free(&self, (x, y): Tile, avoid: &HashSet<Tile>) -> Option<Tile> {
        let start = (x.max(0).min(self.columns - 1), y.max(0).min(self.rows - 1));
        let mut seen = HashSet::from([start]);
        let mut queue = VecDeque::from([start]);
        while let Some(tile) = queue.pop_front() {
            if !self.solid(tile) && !avoid.contains(&tile) {
                return Some(tile);
            }
            for facing in Facing::ALL {
                let next = self.neighbor(tile, facing);
                if (0..self.columns).contains(&next.0)
                    && (0..self.rows).contains(&next.1)
                    && seen.insert(next)
                {
                    queue.push_back(next);
                }
            }
        }
        None
    }

    /// Where the feet are of someone in the middle of a tile.
    fn feet(&self, (x, y): Tile) -> (f64, f64) {
        let width = f64::from(self.tile_width);
        (
            f64::from(x) * width + width / 2.0,
            f64::from((y + 1) * self.tile_height),
        )
    }

    fn wrapped(&self, x: f64, y: f64) -> (f64, f64) {
        (
            if self.wrap_x {
                wrap(x, self.width())
            } else {
                x
            },
            if self.wrap_y {
                wrap(y, self.height())
            } else {
                y
            },
        )
    }

    /// Steps between two tiles, the short way round.
    fn steps(&self, a: Tile, b: Tile) -> Tile {
        let along = |a: i32, b: i32, size: i32, wraps: bool| {
            let d = (a - b).abs();
            if wraps { d.min(size - d) } else { d }
        };
        (
            along(a.0, b.0, self.columns, self.wrap_x),
            along(a.1, b.1, self.rows, self.wrap_y),
        )
    }

    /// The tiles to walk through from `start` to `goal`. If there's no way, or it's too
    /// far to find, as close as it gets.
    fn path(&self, start: Tile, goal: Tile) -> VecDeque<Tile> {
        let left = |tile| {
            let (x, y) = self.steps(tile, goal);
            x + y
        };
        let index = |(x, y): Tile| (y * self.columns + x) as usize;
        let size = (self.columns * self.rows) as usize;
        // Feet on the very edge of a map that wraps are on the far side of it.
        let start = self.around(start);
        if !(0..self.columns).contains(&start.0) || !(0..self.rows).contains(&start.1) {
            return VecDeque::new();
        }
        let (mut from, mut cost) = (vec![start; size], vec![i32::MAX; size]);
        cost[index(start)] = 0;
        let mut open = BinaryHeap::from([Reverse((left(start), 0, start))]);
        let (mut best, mut best_left, mut n) = (start, left(start), 0);
        while n < SEARCH
            && let Some(Reverse((_, minus_cost, tile))) = open.pop()
        {
            if -minus_cost > cost[index(tile)] {
                continue;
            }
            n += 1;
            if left(tile) < best_left {
                (best, best_left) = (tile, left(tile));
            }
            if best_left == 0 {
                break;
            }
            for facing in Facing::ALL {
                let next = self.neighbor(tile, facing);
                if self.solid(next) {
                    continue;
                }
                let c = cost[index(tile)] + 1;
                if c < cost[index(next)] {
                    cost[index(next)] = c;
                    from[index(next)] = tile;
                    open.push(Reverse((c + left(next), -c, next)));
                }
            }
        }
        let mut path = VecDeque::new();
        while best != start {
            path.push_front(best);
            best = from[index(best)];
        }
        path
    }
}

/// What someone does when left alone, and where it has to be when.
#[derive(Clone, Debug, Deserialize)]
pub struct Brain {
    pub wanders: bool,
    /// Tiles from home.
    pub radius: f64,
    /// Pixels per second.
    pub speed: f64,
    /// How long to stand still between walks, in seconds: between these two.
    pub pause: (f64, f64),
    /// In order of time.
    #[serde(default)]
    pub routine: Vec<Stop>,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Stop {
    /// Minutes after midnight.
    pub at: u32,
    pub spot: String,
    #[serde(rename = "do")]
    pub doing: Doing,
    /// The animation while it's there.
    #[serde(default)]
    pub clip: String,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Doing {
    Wander,
    Stand,
    Inside,
}

impl Brain {
    /// Nobody is so fast that working it out takes long.
    fn pace(&self) -> f64 {
        self.speed.clamp(1.0, 2000.0)
    }

    /// The latest stop that has begun; before the first one, yesterday's last.
    fn stop(&self, hour: f64) -> Option<&Stop> {
        let minute = hour.rem_euclid(24.0) * 60.0;
        let begun = self
            .routine
            .iter()
            .rev()
            .find(|s| f64::from(s.at) <= minute);
        begun.or(self.routine.last())
    }
}

/// Named places on a map, in the map's order.
#[derive(Clone, Debug, Default)]
pub struct Places {
    pub spots: Vec<(String, f64, f64)>,
    pub spawns: Vec<(String, f64, f64)>,
}

impl Places {
    fn spot(&self, name: &str) -> Option<(f64, f64)> {
        let find = |places: &[(String, f64, f64)]| {
            let found = places.iter().find(|p| p.0 == name);
            found.map(|p| (p.1, p.2))
        };
        find(&self.spots).or_else(|| find(&self.spawns))
    }

    fn spawn(&self, name: &str) -> Option<(f64, f64)> {
        let named = |places: &[(String, f64, f64)]| {
            let found = places.iter().find(|p| p.0 == name);
            found.map(|p| (p.1, p.2))
        };
        named(&self.spawns)
            .or_else(|| named(&self.spots))
            .or_else(|| self.spawns.first().map(|p| (p.1, p.2)))
    }
}

/// Someone in a world.
#[derive(Clone, Debug)]
pub struct Person {
    pub x: f64,
    pub y: f64,
    home: (f64, f64),
    pub facing: Facing,
    pub moving: bool,
    pub falling: f64,
    target: Option<(f64, f64)>,
    pause_until: f64,
    /// Where its day has it now, where exactly, and the way there.
    pub stop: Option<Stop>,
    goal: Option<Tile>,
    path: VecDeque<Tile>,
    pub arrived: bool,
    pub inside: bool,
}

impl Person {
    /// Where someone is when the world opens: already at its current stop, as if the
    /// world had been there all along.
    pub fn place(
        grid: &Grid,
        places: &Places,
        spawn: &str,
        brain: &Brain,
        hour: f64,
        others: &[Self],
    ) -> Self {
        let (mut x, mut y) = places
            .spawn(spawn)
            .unwrap_or((grid.width() / 2.0, grid.height() / 2.0));
        if let Some(tile) = grid.nearest_free(grid.tile_at(x, y - 1.0), &HashSet::new()) {
            (x, y) = grid.feet(tile);
        }
        let mut person = Self {
            x,
            y,
            home: (x, y),
            facing: if grid.side {
                Facing::Right
            } else {
                Facing::Down
            },
            moving: false,
            falling: 0.0,
            target: None,
            pause_until: 0.0,
            stop: None,
            goal: None,
            path: VecDeque::new(),
            arrived: false,
            inside: false,
        };
        if let Some(stop) = brain.stop(hour)
            && let Some(goal) = claim(grid, places, stop, others.iter())
        {
            person.goal = Some(goal);
            (person.x, person.y) = grid.feet(goal);
            person.arrive(stop);
            person.stop = Some(stop.clone());
        }
        person
    }

    fn arrive(&mut self, stop: &Stop) {
        self.arrived = true;
        self.path.clear();
        self.target = None;
        self.moving = false;
        self.home = (self.x, self.y);
        self.inside = stop.doing == Doing::Inside;
        if stop.doing != Doing::Wander {
            self.facing = Facing::Down;
        }
    }

    fn rest(&mut self, tick: &mut Tick, (least, most): (f64, f64)) {
        self.target = None;
        self.moving = false;
        self.pause_until = tick.now + tick.random.uniform(least, most);
        tick.rests_until = Some(self.pause_until);
    }

    fn pick_target(&mut self, grid: &Grid, random: &mut Random, radius: f64) {
        let here = grid.tile_at(self.x, self.y - 1.0);
        let home = grid.tile_at(self.home.0, self.home.1 - 1.0);
        let (ways, farthest) = if grid.side {
            (&Facing::ALL[..2], 4)
        } else {
            (&Facing::ALL[..], 3)
        };
        for _ in 0..8 {
            let facing = *random.choice(ways);
            let (dx, dy) = facing.step();
            let far = random.below(farthest) as i32 + 1;
            let along = |k: i32| (here.0 + dx * k, here.1 + dy * k);
            let from_home = grid.steps(along(far), home);
            if f64::from(from_home.0) > radius || f64::from(from_home.1) > radius {
                continue;
            }
            if !grid.side && (1..=far).any(|k| grid.solid(along(k))) {
                continue;
            }
            self.facing = facing;
            self.target = Some((
                self.x + f64::from(dx * far * grid.tile_width),
                self.y + f64::from(dy * far * grid.tile_height),
            ));
            self.moving = true;
            return;
        }
    }

    /// Pixels left to walk to the target.
    fn remaining(&self, grid: &Grid, target: (f64, f64)) -> f64 {
        let (dx, dy) = self.facing.step();
        let (left, size, wraps) = if dx != 0 {
            (
                (target.0 - self.x) * f64::from(dx),
                grid.width(),
                grid.wrap_x,
            )
        } else {
            (
                (target.1 - self.y) * f64::from(dy),
                grid.height(),
                grid.wrap_y,
            )
        };
        if wraps { wrap(left, size) } else { left }
    }

    /// Seen from the side: drops when there's nothing underfoot.
    fn fall(&mut self, grid: &Grid, dt: f64) -> bool {
        if !grid.side || grid.solid(grid.tile_at(self.x, self.y)) {
            return false;
        }
        self.moving = false;
        self.falling = (self.falling + GRAVITY * dt).min(FASTEST_FALL);
        let mut left = self.falling * dt;
        while left > 0.0 {
            let step = left.min(1.0);
            left -= step;
            let y = self.y + step;
            let tile = grid.tile_at(self.x, y);
            if grid.solid(tile) {
                self.y = f64::from(tile.1 * grid.tile_height);
                self.falling = 0.0;
                break;
            }
            (self.x, self.y) = grid.wrapped(self.x, y);
        }
        true
    }

    fn live_freely(&mut self, grid: &Grid, brain: &Brain, wanders: bool, tick: &mut Tick) {
        if self.fall(grid, tick.dt) {
            return;
        }
        if tick.paused || !wanders {
            self.target = None;
            self.moving = false;
            return;
        }
        if self.target.is_none() {
            if tick.now < self.pause_until {
                tick.rests_until = Some(self.pause_until);
                return;
            }
            self.pick_target(grid, tick.random, brain.radius);
        }
        let Some(target) = self.target else {
            self.rest(tick, brain.pause);
            return;
        };
        let (dx, dy) = self.facing.step();
        let mut left = (brain.pace() * tick.dt).min(self.remaining(grid, target));
        while left > 0.0 {
            let step = left.min(1.0);
            left -= step;
            let (x, y) = (self.x + f64::from(dx) * step, self.y + f64::from(dy) * step);
            if blocked(grid, x, y) {
                self.rest(tick, brain.pause);
                return;
            }
            (self.x, self.y) = grid.wrapped(x, y);
        }
        if self.remaining(grid, target) <= 1e-6 {
            self.rest(tick, brain.pause);
        }
    }

    /// From above: tile by tile along its path. True once it's there.
    fn walk_path(&mut self, grid: &Grid, speed: f64, dt: f64) -> bool {
        let mut left = speed * dt;
        while let Some(&next) = self.path.front() {
            let (to_x, to_y) = grid.feet(next);
            let dx = short_way(self.x, to_x, grid.width(), grid.wrap_x);
            let dy = short_way(self.y, to_y, grid.height(), grid.wrap_y);
            if dx.abs() < 1e-6 && dy.abs() < 1e-6 {
                (self.x, self.y) = (to_x, to_y);
                self.path.pop_front();
                continue;
            }
            if left <= 0.0 {
                break;
            }
            self.moving = true;
            // One direction at a time, so corners are never cut.
            let step;
            if dx.abs() >= 1e-6 {
                step = left.min(dx.abs());
                self.facing = if dx > 0.0 {
                    Facing::Right
                } else {
                    Facing::Left
                };
                (self.x, self.y) = grid.wrapped(self.x + step.copysign(dx), self.y);
            } else {
                step = left.min(dy.abs());
                self.facing = if dy > 0.0 { Facing::Down } else { Facing::Up };
                (self.x, self.y) = grid.wrapped(self.x, self.y + step.copysign(dy));
            }
            left -= step;
        }
        if self.path.is_empty() {
            self.moving = false;
        }
        self.path.is_empty()
    }

    /// From the side: along the floor, up to a wall or a ledge. True once it can't get
    /// any closer.
    fn walk_toward(&mut self, grid: &Grid, goal: f64, speed: f64, dt: f64) -> bool {
        let mut left = speed * dt;
        while left > 0.0 {
            let dx = short_way(self.x, goal, grid.width(), grid.wrap_x);
            let step = left.min(1.0).min(dx.abs());
            let x = self.x + step.copysign(dx);
            if step < 1e-6 || blocked(grid, x, self.y) {
                self.moving = false;
                return true;
            }
            self.facing = if dx > 0.0 {
                Facing::Right
            } else {
                Facing::Left
            };
            self.moving = true;
            (self.x, self.y) = grid.wrapped(x, self.y);
            left -= step;
        }
        false
    }
}

/// One step of time for everyone.
pub struct Tick<'a> {
    pub now: f64,
    pub dt: f64,
    pub hour: f64,
    pub random: &'a mut Random,
    /// Something is happening to this one: it stands still.
    pub paused: bool,
    /// Set when it takes a rest.
    pub rests_until: Option<f64>,
}

impl Tick<'_> {
    pub fn limit(dt: f64) -> f64 {
        dt.clamp(0.0, LONGEST_STEP)
    }
}

/// Lets person `i` live on for one tick. Returns the animation its stop asks for, if
/// it's at one.
pub fn live(
    people: &mut [Person],
    i: usize,
    grid: &Grid,
    places: &Places,
    brain: &Brain,
    tick: &mut Tick,
) -> String {
    let stop = brain.stop(tick.hour);
    let Some(stop) = stop.filter(|s| places.spot(&s.spot).is_some()) else {
        let me = &mut people[i];
        (me.stop, me.goal) = (None, None);
        me.path.clear();
        (me.arrived, me.inside) = (false, false);
        me.live_freely(grid, brain, brain.wanders, tick);
        return String::new();
    };

    let same = |s: &Stop| (s.at, &s.spot, s.doing) == (stop.at, &stop.spot, stop.doing);
    if !people[i].stop.as_ref().is_some_and(same) {
        // Time to be somewhere else.
        people[i].stop = Some(stop.clone());
        let others = people.iter().enumerate().filter(|(j, _)| *j != i);
        let goal = claim(grid, places, stop, others.map(|(_, p)| p));
        let me = &mut people[i];
        (me.arrived, me.inside, me.target) = (false, false, None);
        me.goal = goal;
        me.path.clear();
        if let Some(goal) = goal
            && !grid.side
        {
            let here = grid.tile_at(me.x, me.y - 1.0);
            me.path = grid.path(here, goal);
            // By way of the middle of its own tile, so it only walks straight.
            me.path.push_front(here);
        }
    }

    let me = &mut people[i];
    if me.arrived {
        me.live_freely(grid, brain, stop.doing == Doing::Wander, tick);
        return stop.clip.clone();
    }
    if me.fall(grid, tick.dt) {
        return String::new();
    }
    if tick.paused {
        me.moving = false;
        return String::new();
    }
    let there = match me.goal {
        None => true,
        Some(goal) if grid.side => me.walk_toward(grid, grid.feet(goal).0, brain.pace(), tick.dt),
        Some(_) => me.walk_path(grid, brain.pace(), tick.dt),
    };
    if there {
        me.arrive(stop);
        return stop.clip.clone();
    }
    String::new()
}

/// The tile to head for. People share a doorway, but whoever stays outside takes the
/// nearest tile nobody else is going to.
fn claim<'a>(
    grid: &Grid,
    places: &Places,
    stop: &Stop,
    others: impl Iterator<Item = &'a Person>,
) -> Option<Tile> {
    let (x, y) = places.spot(&stop.spot)?;
    let tile = grid.tile_at(x, y - 1.0);
    let taken = if stop.doing == Doing::Inside {
        HashSet::new()
    } else {
        others
            .filter(|o| !o.inside)
            .filter_map(|o| o.goal)
            .collect()
    };
    grid.nearest_free(tile, &taken)
        .or_else(|| grid.nearest_free(tile, &HashSet::new()))
}

fn blocked(grid: &Grid, x: f64, y: f64) -> bool {
    // From the side, nobody walks off a ledge.
    grid.solid(grid.tile_at(x, y - 1.0)) || (grid.side && !grid.solid(grid.tile_at(x, y)))
}

/// From a to b, the short way round where the map wraps.
fn short_way(a: f64, b: f64, size: f64, wraps: bool) -> f64 {
    if wraps {
        wrap(b - a + size / 2.0, size) - size / 2.0
    } else {
        b - a
    }
}

/// Where the camera is, as the top left corner of what it sees.
#[derive(Clone, Copy, Debug, Default)]
pub struct Camera {
    at: Option<(f64, f64)>,
    /// It won't move any more unless the focus does.
    pub rests: bool,
}

impl Camera {
    /// Moves towards having `focus` in the middle. It starts there.
    pub fn follow(
        &mut self,
        focus: (f64, f64),
        view: (i32, i32),
        grid: &Grid,
        dt: f64,
        smoothing: f64,
    ) -> (i32, i32) {
        let k = 1.0 - (1.0 - smoothing.clamp(0.01, 1.0)).powf(dt * 30.0);
        let along = |now: Option<f64>, focus: f64, view: i32, size: f64, wraps: bool| {
            let view = f64::from(view);
            let mut want = focus - view / 2.0;
            if !wraps {
                want = if size <= view {
                    (size - view) / 2.0
                } else {
                    want.max(0.0).min(size - view)
                };
            }
            let Some(now) = now else {
                return (want, want);
            };
            let way = short_way(now, want, size, wraps);
            (now + way * k, now + way)
        };
        let (x, y) = (self.at.map(|c| c.0), self.at.map(|c| c.1));
        let (x, to_x) = along(x, focus.0, view.0, grid.width(), grid.wrap_x);
        let (y, to_y) = along(y, focus.1, view.1, grid.height(), grid.wrap_y);
        self.at = Some((x, y));
        let camera = (round(x), round(y));
        self.rests = camera == (round(to_x), round(to_y));
        camera
    }
}
