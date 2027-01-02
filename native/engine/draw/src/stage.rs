use std::time::Duration;

use crate::{Cell, Clip, Layout, Local, Overlay, Picture, Update, Wall, scene::Scene};

/// How often the waiting dots move.
const DOTS_TICK: Duration = Duration::from_millis(50);
const DOTS_COLOR: [f32; 3] = [255.0, 182.0, 46.0];

#[derive(Clone, Debug, Default)]
pub enum Content {
    /// Nobody has said yet what to show: three quiet dots, so you can see it's on.
    #[default]
    Waiting,
    Blank,
    Clip(Clip),
    /// Already in the order the panels are wired in (the pattern that numbers them).
    Physical(Clip),
    /// The scene that [`Stage::update_scene`] describes.
    Scene,
}

/// Everything that's on the panel: the content, and maybe a notification over it.
pub struct Stage {
    layout: Layout,
    wall: Wall,
    canvas: Picture,
    content: Content,
    since: Duration,
    overlay: Option<Overlay>,
    /// Kept while something else is on, so it can come back quickly.
    scene: Scene,
}

impl Stage {
    pub fn new(layout: Layout) -> Self {
        let wall = Wall::new(&layout);
        let canvas = Picture::new(wall.width, wall.height);
        Self {
            layout,
            wall,
            canvas,
            content: Content::Waiting,
            since: Duration::ZERO,
            overlay: None,
            scene: Scene::default(),
        }
    }

    /// Which panel hangs where, for a wall of several.
    pub fn set_map(&mut self, cells: Vec<Cell>) {
        self.layout.cells = cells;
        self.wall = Wall::new(&self.layout);
    }

    /// A picture of the size [`Stage::draw`] wants.
    pub fn output(&self) -> Picture {
        Picture::new(self.wall.physical_width, self.wall.physical_height)
    }

    /// Animations start over from `now`.
    pub fn set_content(&mut self, content: Content, now: Duration) {
        self.content = content;
        self.since = now;
    }

    pub fn set_overlay(&mut self, overlay: Option<Overlay>) {
        self.overlay = overlay;
    }

    /// Changes the scene, and shows it if something else was on.
    pub fn update_scene(&mut self, update: Update) {
        self.scene.update(update);
        self.content = Content::Scene;
    }

    /// Nobody is there any more to end what the characters were asked to do.
    pub fn leave_scene_alone(&mut self) {
        self.scene.leave_alone();
    }

    /// What's going on in the scene, if one is on.
    pub fn scene_status(&self) -> Option<serde_json::Value> {
        matches!(self.content, Content::Scene).then(|| self.scene.status())
    }

    /// The last picture as people see it, whichever way the panels are wired.
    pub fn canvas(&self) -> &Picture {
        &self.canvas
    }

    /// Draws the moment `now`, when clocks say `local`. Returns how long the picture stays
    /// the same, or None if it only changes when something new is set.
    pub fn draw(&mut self, now: Duration, local: &Local, out: &mut Picture) -> Option<Duration> {
        let elapsed = now.saturating_sub(self.since);
        if let Content::Physical(clip) = &self.content {
            let (rgb, next) = clip.at(elapsed);
            out.clear();
            out.copy(clip.width, clip.height, rgb);
            return next;
        }
        let next = match &self.content {
            Content::Clip(clip) => {
                let (rgb, next) = clip.at(elapsed);
                if (clip.width, clip.height) != (self.canvas.width, self.canvas.height) {
                    self.canvas.clear();
                }
                self.canvas.copy(clip.width, clip.height, rgb);
                next
            }
            Content::Waiting => {
                draw_dots(&mut self.canvas, elapsed);
                Some(DOTS_TICK)
            }
            Content::Scene => {
                let next = self.scene.draw(now.as_secs_f64(), local, &mut self.canvas);
                next.map(Duration::from_secs_f64)
            }
            Content::Blank | Content::Physical(_) => {
                self.canvas.clear();
                None
            }
        };
        if let Some(overlay) = &self.overlay {
            self.canvas.lay_over(overlay);
        }
        self.wall.arrange(&self.canvas, out);
        next
    }
}

/// Three dots that light up one after the other, dim enough for a dark room.
fn draw_dots(canvas: &mut Picture, elapsed: Duration) {
    canvas.clear();
    let size = (canvas.width.min(canvas.height) / 32).max(1);
    let (gap, y) = (size * 2, (canvas.height.saturating_sub(size)) / 2);
    let x = canvas.width.saturating_sub(size * 3 + gap * 2) / 2;
    for dot in 0..3 {
        let phase = (elapsed.as_secs_f32() / 1.5 - dot as f32 * 0.18).rem_euclid(1.0);
        let light = 0.12 + 0.38 * (1.0 - (phase * 4.0 - 1.0).abs()).max(0.0);
        let color = DOTS_COLOR.map(|c| (c * light) as u8);
        for dy in 0..size {
            for dx in 0..size {
                canvas.set(x + dot * (size + gap) + dx, y + dy, color);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MS: Duration = Duration::from_millis(1);

    fn stage(orientation: u32) -> (Stage, Picture) {
        let stage = Stage::new(Layout {
            panel_width: 2,
            panel_height: 1,
            wide: 1,
            tall: 1,
            chain: 1,
            parallel: 1,
            orientation,
            cells: vec![],
        });
        let out = stage.output();
        (stage, out)
    }

    fn clip(durations: &[u32], levels: &[u8]) -> Clip {
        Clip::new(
            2,
            1,
            durations,
            levels.iter().flat_map(|&l| [l; 3]).collect(),
        )
        .unwrap()
    }

    #[test]
    fn animations_start_when_they_are_set_and_overlays_do_not_restart_them() {
        let (mut stage, mut out) = stage(0);
        stage.set_content(Content::Clip(clip(&[100, 100], &[1, 2, 3, 4])), MS * 1050);
        assert_eq!(
            stage.draw(MS * 1050, &Local::default(), &mut out),
            Some(MS * 100)
        );
        assert_eq!(out.rgb, [1, 1, 1, 2, 2, 2]);
        stage.set_overlay(Some(Overlay {
            width: 1,
            height: 1,
            rgba: vec![9, 9, 9, 255],
        }));
        assert_eq!(
            stage.draw(MS * 1160, &Local::default(), &mut out),
            Some(MS * 90)
        );
        assert_eq!(out.rgb, [9, 9, 9, 4, 4, 4]);
        stage.set_overlay(None);
        stage.draw(MS * 1170, &Local::default(), &mut out);
        assert_eq!(out.rgb, [3, 3, 3, 4, 4, 4]);
    }

    #[test]
    fn blank_still_shows_a_notification() {
        let (mut stage, mut out) = stage(180);
        stage.set_content(Content::Blank, MS);
        stage.set_overlay(Some(Overlay {
            width: 1,
            height: 1,
            rgba: vec![9, 9, 9, 255],
        }));
        assert_eq!(stage.draw(MS, &Local::default(), &mut out), None);
        assert_eq!(out.rgb, [0, 0, 0, 9, 9, 9]);
    }

    #[test]
    fn the_numbering_pattern_is_not_turned_or_covered() {
        let (mut stage, mut out) = stage(180);
        stage.set_overlay(Some(Overlay {
            width: 1,
            height: 1,
            rgba: vec![9, 9, 9, 255],
        }));
        stage.set_content(Content::Physical(clip(&[0], &[1, 2])), MS);
        stage.draw(MS, &Local::default(), &mut out);
        assert_eq!(out.rgb, [1, 1, 1, 2, 2, 2]);
    }

    #[test]
    fn the_map_can_change_while_running() {
        let mut stage = Stage::new(Layout {
            panel_width: 1,
            panel_height: 1,
            wide: 2,
            tall: 1,
            chain: 2,
            parallel: 1,
            orientation: 0,
            cells: vec![],
        });
        let mut out = stage.output();
        stage.set_content(Content::Clip(clip(&[0], &[1, 2])), MS);
        stage.draw(MS, &Local::default(), &mut out);
        assert_eq!(out.rgb, [1, 1, 1, 2, 2, 2]);
        stage.set_map(vec![
            Cell {
                physical: 1,
                rot: 0,
            },
            Cell {
                physical: 0,
                rot: 0,
            },
        ]);
        stage.draw(MS, &Local::default(), &mut out);
        assert_eq!(out.rgb, [2, 2, 2, 1, 1, 1]);
    }

    #[test]
    fn a_picture_of_another_size_leaves_nothing_behind() {
        let (mut stage, mut out) = stage(0);
        stage.set_content(Content::Clip(clip(&[0], &[7, 7])), MS);
        stage.draw(MS, &Local::default(), &mut out);
        stage.set_content(
            Content::Clip(Clip::new(1, 2, &[0], vec![5; 6]).unwrap()),
            MS,
        );
        stage.draw(MS, &Local::default(), &mut out);
        assert_eq!(out.rgb, [5, 5, 5, 0, 0, 0]);
    }

    #[test]
    fn waiting_is_visible_but_dim() {
        for (width, height) in [(64, 64), (256, 128), (32, 16), (1, 1)] {
            let layout = Layout {
                panel_width: width,
                panel_height: height,
                wide: 1,
                tall: 1,
                chain: 1,
                parallel: 1,
                orientation: 0,
                cells: vec![],
            };
            let mut stage = Stage::new(layout);
            let mut out = stage.output();
            for ms in (0..3000).step_by(50) {
                assert_eq!(
                    stage.draw(MS * ms, &Local::default(), &mut out),
                    Some(DOTS_TICK)
                );
                let brightest = out.rgb.iter().max().unwrap();
                assert!(
                    (25..=128).contains(brightest),
                    "{width}x{height} at {ms}: {brightest}"
                );
            }
        }
    }
}
