//! The loop that keeps the panel up to date, and what the rest of the program can see
//! and change of it.

use std::{
    collections::VecDeque,
    mem,
    sync::{Condvar, Mutex, MutexGuard},
    time::{Duration, Instant},
};

use pixel_draw::{Cell, Content, Overlay, Picture, Stage, Update};

use crate::{clock, panel::Panel};

/// How often to measure one refresh of the panel. It costs up to one refresh of
/// waiting, so not on every frame.
const MEASURE_EVERY: Duration = Duration::from_secs(1);
/// ...and not at all while pictures follow each other faster than this.
const BUSY: Duration = Duration::from_millis(25);
const MEASUREMENTS: usize = 30;
/// How long someone who watches waits for the next picture before hearing there's none.
const NOTHING_NEW: Duration = Duration::from_secs(1);

pub struct Show {
    state: Mutex<State>,
    changed: Condvar,
    /// There's another picture, for those who watch.
    drawn: Condvar,
    /// The picture that's on the panel, in the order it's wired in.
    shown: Mutex<Picture>,
    health: Mutex<Health>,
}

struct State {
    stage: Stage,
    /// Counts the pictures it drew that differ from the one before.
    number: u64,
    /// Which connection the notification came from, and which the scene.
    overlay_from: u64,
    scene_from: u64,
    brightness: u8,
    dirty: bool,
    stop: bool,
}

#[derive(Default)]
pub struct Health {
    /// Pictures shown since the start.
    pub frames: u64,
    refreshes: VecDeque<Duration>,
    draw: Duration,
}

impl Health {
    /// Average and lowest refresh rate of the last half minute, in Hz.
    pub fn refresh_hz(&self) -> Option<(f64, f64)> {
        let slowest = self.refreshes.iter().max()?;
        let average = self.refreshes.iter().sum::<Duration>() / self.refreshes.len() as u32;
        Some((1.0 / average.as_secs_f64(), 1.0 / slowest.as_secs_f64()))
    }

    /// How long drawing one picture takes, smoothed.
    pub fn draw_ms(&self) -> f64 {
        self.draw.as_secs_f64() * 1000.0
    }
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl Show {
    pub fn new(stage: Stage) -> Self {
        let shown = Mutex::new(stage.output());
        Self {
            state: Mutex::new(State {
                stage,
                number: 0,
                overlay_from: 0,
                scene_from: 0,
                brightness: 70,
                dirty: true,
                stop: false,
            }),
            changed: Condvar::new(),
            drawn: Condvar::new(),
            shown,
            health: Mutex::default(),
        }
    }

    fn change(&self, change: impl FnOnce(&mut State)) {
        let mut state = lock(&self.state);
        change(&mut state);
        state.dirty = true;
        self.changed.notify_all();
    }

    pub fn set_content(&self, content: Content) {
        self.change(|s| s.stage.set_content(content, clock::now()));
    }

    pub fn set_overlay(&self, from: u64, overlay: Option<Overlay>) {
        self.change(|s| {
            s.stage.set_overlay(overlay);
            s.overlay_from = from;
        });
    }

    pub fn update_scene(&self, from: u64, update: Update) {
        self.change(|s| {
            s.stage.update_scene(update);
            s.scene_from = from;
        });
    }

    /// The connection is gone. The content stays, but a notification would hang there
    /// forever, and someone who's speaking would never stop.
    pub fn gone(&self, from: u64) {
        self.change(|s| {
            if s.overlay_from == from {
                s.stage.set_overlay(None);
            }
            if s.scene_from == from {
                s.stage.leave_scene_alone();
            }
        });
    }

    pub fn set_brightness(&self, percent: u8) {
        self.change(|s| s.brightness = percent);
    }

    pub fn set_map(&self, cells: Vec<Cell>) {
        self.change(|s| s.stage.set_map(cells));
    }

    /// Makes [`Show::run`] return.
    pub fn stop(&self) {
        self.change(|s| s.stop = true);
    }

    pub fn shown(&self) -> Picture {
        lock(&self.shown).clone()
    }

    /// The same, the way people see it, and its number. To watch the panel: with the number
    /// of the last picture, this waits for another one. None: there's none for now.
    pub fn canvas(&self, after: Option<u64>) -> (u64, Option<Picture>) {
        let (state, _) = self
            .drawn
            .wait_timeout_while(lock(&self.state), NOTHING_NEW, |s| after == Some(s.number))
            .unwrap_or_else(|e| e.into_inner());
        let new = after != Some(state.number);
        (state.number, new.then(|| state.stage.canvas().clone()))
    }

    pub fn scene_status(&self) -> Option<serde_json::Value> {
        lock(&self.state).stage.scene_status()
    }

    pub fn health(&self) -> MutexGuard<'_, Health> {
        lock(&self.health)
    }

    pub fn run(&self, panel: &mut dyn Panel) {
        let mut picture = lock(&self.state).stage.output();
        let mut current = picture.clone(); // what's on the panel
        let mut brightness = None;
        let mut due = None;
        let mut measure_at = Some(Duration::ZERO);
        let mut last_shown = Duration::ZERO;
        loop {
            let mut state = lock(&self.state);
            let now = loop {
                let now = clock::now();
                let wake = due.into_iter().chain(measure_at).min();
                if state.dirty || state.stop || wake.is_some_and(|at| at <= now) {
                    break now;
                }
                state = match wake {
                    Some(at) => {
                        self.changed
                            .wait_timeout(state, at - now)
                            .unwrap_or_else(|e| e.into_inner())
                            .0
                    }
                    None => self.changed.wait(state).unwrap_or_else(|e| e.into_inner()),
                };
            };
            if state.stop {
                return;
            }
            let mut just_shown = false;
            let mut busy = false;
            if mem::take(&mut state.dirty) || due.is_some_and(|at| at <= now) {
                due = state
                    .stage
                    .draw(now, &clock::local(), &mut picture)
                    .map(|wait| now + wait);
                let wanted = state.brightness;
                let differs = current != picture;
                if differs {
                    state.number += 1;
                    self.drawn.notify_all();
                }
                drop(state);
                let took = clock::now() - now;

                let brighter = brightness != Some(wanted);
                if brighter || differs {
                    if brighter {
                        panel.set_brightness(wanted);
                        brightness = Some(wanted);
                    }
                    mem::swap(&mut current, &mut picture);
                    panel.show(&current.rgb);
                    lock(&self.shown).rgb.copy_from_slice(&current.rgb);
                    just_shown = true;
                    busy = now - last_shown < BUSY || due.is_some_and(|at| at < now + BUSY);
                    last_shown = now;
                    let mut health = self.health();
                    health.frames += 1;
                    health.draw = if health.frames == 1 {
                        took
                    } else {
                        (health.draw * 15 + took) / 16
                    };
                }
            } else {
                drop(state);
            }
            if measure_at.is_some_and(|at| at <= clock::now()) && !busy {
                // Showing a picture ends exactly when a refresh starts.
                measure_at = ((just_shown || panel.wait_refresh()) && self.measure(panel))
                    .then(|| clock::now() + MEASURE_EVERY);
            }
        }
    }

    /// Times one refresh, from its start. False if the panel has none.
    fn measure(&self, panel: &mut dyn Panel) -> bool {
        let start = Instant::now();
        if !panel.wait_refresh() {
            return false;
        }
        let mut health = self.health();
        if health.refreshes.len() == MEASUREMENTS {
            health.refreshes.pop_front();
        }
        health.refreshes.push_back(start.elapsed());
        true
    }
}

#[cfg(test)]
mod tests {
    use std::{sync::mpsc, thread};

    use pixel_draw::Clip;

    use super::*;
    use crate::config::Config;

    /// Writes down what it's told. Refreshes take 5 ms.
    struct Notebook(mpsc::Sender<(Instant, Option<u8>, Vec<u8>)>, Option<u8>);

    impl Panel for Notebook {
        fn show(&mut self, rgb: &[u8]) {
            self.0
                .send((Instant::now(), self.1.take(), rgb.to_vec()))
                .unwrap();
        }
        fn set_brightness(&mut self, percent: u8) {
            self.1 = Some(percent);
        }
        fn wait_refresh(&mut self) -> bool {
            thread::sleep(Duration::from_millis(5));
            true
        }
    }

    /// Also when a test fails: the scope below waits for the loop to end.
    struct StopAtEnd<'a>(&'a Show);

    impl Drop for StopAtEnd<'_> {
        fn drop(&mut self) {
            self.0.stop();
        }
    }

    fn with_show(test: impl FnOnce(&Show, &mpsc::Receiver<(Instant, Option<u8>, Vec<u8>)>)) {
        let config = Config {
            cols: 1,
            rows: 1,
            ..Config::default()
        };
        let show = Show::new(Stage::new(config.layout()));
        show.set_content(Content::Blank);
        let (tx, rx) = mpsc::channel();
        thread::scope(|scope| {
            let _stop = StopAtEnd(&show);
            scope.spawn(|| show.run(&mut Notebook(tx, None)));
            test(&show, &rx);
        });
    }

    fn clip(ms: u32, levels: &[u8]) -> Content {
        let frames = levels.iter().flat_map(|&l| [l; 3]).collect();
        Content::Clip(Clip::new(1, 1, &vec![ms; levels.len()], frames).unwrap())
    }

    const SOON: Duration = Duration::from_secs(5);

    #[test]
    fn shows_only_what_changed() {
        with_show(|show, panel| {
            assert_eq!(panel.recv_timeout(SOON).unwrap().1, Some(70));
            show.set_content(clip(100, &[5]));
            assert_eq!(panel.recv_timeout(SOON).unwrap().2, [5; 3]);
            show.set_content(clip(100, &[5])); // looks the same
            show.set_overlay(1, None);
            assert!(panel.recv_timeout(Duration::from_millis(150)).is_err());
            show.set_brightness(30);
            let (_, brightness, picture) = panel.recv_timeout(SOON).unwrap();
            assert_eq!((brightness, &picture[..]), (Some(30), &[5u8; 3][..]));
            // Counted just after the panel has it.
            let since = Instant::now();
            while show.health().frames < 3 && since.elapsed() < SOON {
                thread::yield_now();
            }
            assert_eq!(show.health().frames, 3);
            assert_eq!(show.shown().rgb, [5; 3]);
        });
    }

    #[test]
    fn whoever_watches_gets_each_new_picture_once() {
        with_show(|show, panel| {
            panel.recv_timeout(SOON).unwrap();
            let (black, picture) = show.canvas(None);
            assert_eq!(picture.unwrap().rgb, [0; 3]);

            let started = Instant::now();
            assert_eq!(show.canvas(Some(black)), (black, None));
            assert!(started.elapsed() >= NOTHING_NEW);

            thread::scope(|scope| {
                let waiting = scope.spawn(|| (show.canvas(Some(black)), Instant::now()));
                thread::sleep(Duration::from_millis(50));
                show.set_brightness(20); // not another picture
                thread::sleep(Duration::from_millis(50));
                let set = Instant::now();
                show.set_content(clip(0, &[7]));
                let ((number, picture), at) = waiting.join().unwrap();
                assert_eq!((number, picture.unwrap().rgb), (black + 1, vec![7; 3]));
                assert!(at > set && at - set < NOTHING_NEW / 2);
            });
            // One from before the engine was restarted counts as another.
            assert!(show.canvas(Some(black + 99)).1.is_some());
        });
    }

    #[test]
    fn plays_on_time_by_itself() {
        with_show(|show, panel| {
            panel.recv_timeout(SOON).unwrap();
            show.set_content(clip(40, &[1, 2, 3]));
            let shown: Vec<_> = (0..30).map(|_| panel.recv_timeout(SOON).unwrap()).collect();
            // A busy computer may show a frame late or skip one, but the clip as a whole
            // mustn't run slow or fast: the most punctual frames stay on the beat.
            let mut beat = 0;
            let mut previous = shown[0].2[0];
            let late: Vec<_> = shown
                .iter()
                .map(|(at, _, picture)| {
                    beat += (picture[0] + 3 - previous) % 3;
                    previous = picture[0];
                    at.duration_since(shown[0].0).as_secs_f64() - f64::from(beat) * 0.040
                })
                .collect();
            let best = |late: &[f64]| late.iter().copied().fold(f64::MAX, f64::min);
            let drift = best(&late[15..]) - best(&late[..15]);
            assert!(drift.abs() < 0.005, "off by {drift} s after 15 frames");
            let (average, lowest) = show.health().refresh_hz().unwrap();
            assert!(
                (60.0..=205.0).contains(&average) && lowest <= average,
                "{average} {lowest}"
            );
        });
    }

    #[test]
    fn a_notification_goes_with_the_app_that_sent_it() {
        with_show(|show, panel| {
            panel.recv_timeout(SOON).unwrap();
            let note = |level| {
                Some(Overlay {
                    width: 1,
                    height: 1,
                    rgba: vec![level, level, level, 255],
                })
            };
            show.set_overlay(1, note(8));
            assert_eq!(panel.recv_timeout(SOON).unwrap().2, [8; 3]);
            show.set_overlay(2, note(9));
            assert_eq!(panel.recv_timeout(SOON).unwrap().2, [9; 3]);
            show.gone(1); // someone else's by now
            show.gone(2);
            assert_eq!(panel.recv_timeout(SOON).unwrap().2, [0; 3]);
        });
    }
}
