//! The animations panel: a card per animation with a live preview, timing and its
//! frames in play order.

use crate::document::{Edits, Player, Selection};
use crate::sheets::{Sheets, checker};
use crate::theme;
use crate::view::snap;
use crate::widgets::{fit, hint, link, name_field, thumb};
use eframe::egui::scroll_area::{DragScroll, ScrollSource};
use eframe::egui::{Align2, Button, DragValue, EventFilter, FontId, Frame, Id, Key, Margin, Rect, ScrollArea, Sense, Slider, Stroke, StrokeKind, TextEdit, Ui, UiBuilder, Vec2, pos2, vec2};
use sprite_core::doc::{Clip, Doc, FrameTable, Step};
use sprite_core::geom::anchor_offset;
use sprite_core::{MAX_FRAME_MS, clean_clip_name, timing};
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

const PRESETS: [&str; 7] = ["idle", "talk", "dance", "wave", "sleep", "happy", "sad"];

/// What each animation plays, resolved once per change: (frame number, ms).
#[derive(Default)]
pub struct Playlists {
    of: (u64, u64),
    lists: HashMap<u64, Rc<Vec<(usize, u32)>>>,
}

impl Playlists {
    fn get(&mut self, of: (u64, u64), clip: &Clip, table: &FrameTable) -> Rc<Vec<(usize, u32)>> {
        if self.of != of {
            *self = Playlists { of, lists: HashMap::new() };
        }
        let resolve = || Rc::new(clip.steps.iter().filter_map(|s| Some((table.index_of(s)?, s.ms))).collect());
        self.lists.entry(clip.uid).or_insert_with(resolve).clone()
    }
}

pub struct Panel<'a> {
    pub doc: &'a Doc,
    /// Document and revision on show.
    pub of: (u64, u64),
    pub table: &'a FrameTable,
    pub sel: &'a mut Selection,
    pub players: &'a mut HashMap<u64, Player>,
    pub playlists: &'a mut Playlists,
    pub sheets: &'a mut Sheets,
    pub edits: &'a mut Edits,
    pub new_name: &'a mut String,
}

/// Set an animation's frames.
fn set_steps(edits: &mut Edits, tag: impl Into<String>, uid: u64, steps: Vec<Step>) {
    edits.push(tag, move |d| {
        if let Some(c) = d.clip_mut(uid) {
            c.steps = Arc::new(steps);
        }
    });
}

fn change(edits: &mut Edits, tag: impl Into<String>, uid: u64, f: impl FnOnce(&mut Clip) + 'static) {
    edits.push(tag, move |d| {
        if let Some(c) = d.clip_mut(uid) {
            f(c);
        }
    });
}

impl Panel<'_> {
    /// Returns a message if something was refused.
    pub fn show(mut self, ui: &mut Ui) -> Option<String> {
        let mut problem = None;
        ui.strong("Animations");
        self.add_row(ui);
        ui.add_space(4.0);
        let doc = self.doc;
        let selected = self.sel.clip(doc).map(|c| c.uid);
        self.players.retain(|uid, _| doc.clips.iter().any(|c| c.uid == *uid));
        ScrollArea::vertical().auto_shrink(false).show(ui, |ui| {
            if doc.clips.is_empty() {
                hint(ui, "No animations yet. Add one above.");
            }
            for c in &doc.clips {
                if let Some(p) = self.card(ui, c, Some(c.uid) == selected) {
                    problem = Some(p);
                }
            }
            ui.add_space(4.0);
            hint(ui, "Which animation plays for which event is set on the sprite in the Pi's scene editor.");
        });
        problem
    }

    fn add_row(&mut self, ui: &mut Ui) {
        let doc = self.doc;
        let mut add = None;
        ui.horizontal(|ui| {
            let width = ui.available_width() - 60.0;
            let r = ui.add(TextEdit::singleline(self.new_name).hint_text("new animation").char_limit(32).desired_width(width)).accessible_name("New animation name");
            let enter = r.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
            let ok = !clean_clip_name(self.new_name).is_empty();
            if (ui.add_enabled(ok, Button::new("Add")).clicked() || enter) && ok {
                add = Some(std::mem::take(self.new_name));
            }
        });
        let unused: Vec<_> = PRESETS.iter().filter(|p| !doc.clips.iter().any(|c| c.name == **p)).collect();
        if !unused.is_empty() {
            ui.horizontal_wrapped(|ui| {
                hint(ui, "Quick add:");
                for p in unused {
                    if link(ui, p).clicked() {
                        add = Some((*p).to_owned());
                    }
                }
            });
        }
        if let Some(name) = add {
            if let Some(c) = doc.clips.iter().find(|c| c.name == clean_clip_name(&name)) {
                self.sel.pick_clip(c.uid);
            } else {
                let clip = Clip::new(clean_clip_name(&name));
                self.sel.pick_clip(clip.uid);
                self.edits.push("", move |d| d.clips.push(clip));
            }
        }
    }

    fn card(&mut self, ui: &mut Ui, c: &Clip, is_sel: bool) -> Option<String> {
        let uid = c.uid;
        let mut problem = None;
        let list = self.playlists.get(self.of, c, self.table);
        let border = Stroke::new(1.0, if is_sel { theme::ACCENT } else { theme::BORDER });
        let frame = Frame::NONE.fill(if is_sel { theme::PANEL_2 } else { theme::PANEL }).stroke(border).corner_radius(8.0).inner_margin(Margin::same(8));
        // The whole card selects; the controls on top of it take their own clicks.
        let r = ui.scope_builder(UiBuilder::new().id_salt(uid).sense(Sense::click()), |ui| {
            frame.show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.scope(|ui| {
                        ui.set_max_width((ui.available_width() - 150.0).max(80.0));
                        if let Some(name) = name_field(ui, Id::unique(("clip-name", uid)), &format!("Name of {}", c.name), "", &c.name, 32) {
                            let clean = clean_clip_name(&name);
                            if self.doc.clips.iter().any(|o| o.uid != uid && o.name == clean) {
                                problem = Some(format!("There is already an animation called \"{clean}\""));
                            } else {
                                self.edits.push("", move |d| drop(d.rename_clip(uid, &name)));
                            }
                        }
                    });
                    hint(ui, &format!("{}f · {} fps", c.steps.len(), (c.fps * 10.0).round() / 10.0));
                    ui.with_layout(eframe::egui::Layout::right_to_left(eframe::egui::Align::Center), |ui| {
                        if ui.add(Button::new("×").small()).on_hover_text("Delete animation").accessible_name(format!("Delete animation {}", c.name)).clicked() {
                            self.edits.push("", move |d| d.remove_clip(uid));
                        }
                    });
                });
                ui.horizontal(|ui| {
                    self.player(ui, c, &list, if is_sel { 96.0 } else { 48.0 });
                    ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            let mut fps = c.fps;
                            let r = ui.add(DragValue::new(&mut fps).range(0.5..=60.0).speed(0.1).max_decimals(2).update_while_editing(false).suffix(" fps"));
                            r.accessible_name(format!("Speed of {}", c.name));
                            if fps != c.fps {
                                change(self.edits, format!("fps {uid}"), uid, move |c| c.fps = fps);
                            }
                            let (mut looping, mut flip) = (c.looping, c.flip);
                            if ui.checkbox(&mut looping, "loop").changed() {
                                change(self.edits, "", uid, move |c| c.looping = looping);
                            }
                            if ui.checkbox(&mut flip, "flip").on_hover_text("Mirror left to right").changed() {
                                change(self.edits, "", uid, move |c| c.flip = flip);
                            }
                        });
                        if is_sel {
                            self.transport(ui, c, &list);
                        }
                    });
                });
                if is_sel {
                    self.timeline(ui, c);
                }
            });
        });
        if r.response.accessible_name(format!("Animation {}", c.name)).clicked() {
            self.sel.pick_clip(uid);
        }
        problem
    }

    fn player(&mut self, ui: &mut Ui, c: &Clip, list: &[(usize, u32)], size: f32) {
        let (rect, _) = ui.allocate_exact_size(Vec2::splat(size), Sense::hover());
        if !ui.is_rect_visible(rect) {
            return;
        }
        let now = ui.input(|i| i.time) * 1000.0;
        let ms = || list.iter().map(|x| x.1);
        let pl = self.players.entry(c.uid).or_insert(Player { start: now, ..Default::default() });
        if !pl.paused && !list.is_empty() {
            let (index, next) = timing::play_at(ms(), c.fps, c.looping, (now - pl.start).max(0.0));
            pl.index = index;
            let hidden = ui.input(|i| i.viewport().minimized == Some(true) || i.viewport().occluded == Some(true));
            if let Some(next) = next
                && !hidden
            {
                ui.ctx().request_repaint_after(Duration::from_secs_f64((next / 1000.0).max(0.001)));
            }
        }
        pl.index = pl.index.min(list.len().saturating_sub(1));

        let (bw, bh) = self.table.frame_box();
        let k = fit(size, bw, bh);
        let area = snap(ui, Rect::from_center_size(rect.center(), vec2(bw as f32, bh as f32) * k));
        let p = ui.painter().with_clip_rect(rect.intersect(ui.clip_rect()));
        checker(&p, area, 6.0);
        let Some(f) = list.get(pl.index).and_then(|x| self.table.at(x.0)) else { return };
        let Some(sheet) = self.doc.sheet(&f.sheet) else { return };
        if let Some(t) = self.sheets.get(ui.ctx(), sheet, &self.doc.transparent) {
            let (ox, oy) = anchor_offset(&self.doc.anchor, bw, bh, f.rect.w, f.rect.h);
            let at = area.min + vec2(ox as f32, oy as f32) * k;
            t.paint(&p, f.rect, snap(ui, Rect::from_min_size(at, vec2(f.rect.w as f32, f.rect.h as f32) * k)), c.flip);
        }
    }

    fn transport(&mut self, ui: &mut Ui, c: &Clip, list: &[(usize, u32)]) {
        let now = ui.input(|i| i.time) * 1000.0;
        let Some(pl) = self.players.get_mut(&c.uid) else { return };
        ui.horizontal(|ui| {
            if ui.add_sized([52.0, 22.0], Button::new(if pl.paused { "Play" } else { "Pause" })).clicked() {
                pl.paused = !pl.paused;
                if !pl.paused {
                    // Carry on from the frame on show (from the start if it had finished).
                    let i = if !c.looping && pl.index + 1 >= list.len() { 0 } else { pl.index };
                    pl.start = now - timing::frame_start(list.iter().map(|x| x.1), i, c.fps);
                }
            }
            ui.small(format!("{}/{}", (pl.index + 1).min(list.len()), list.len()));
        });
        let mut i = pl.index;
        ui.spacing_mut().slider_width = ui.available_width() - 8.0;
        let last = list.len().saturating_sub(1);
        if ui.add_enabled(last > 0, Slider::new(&mut i, 0..=last.max(1)).show_value(false)).accessible_name("Scrub frames").changed() {
            pl.paused = true;
            pl.index = i.min(last);
        }
    }

    fn timeline(&mut self, ui: &mut Ui, c: &Clip) {
        let (uid, steps, n) = (c.uid, &c.steps, c.steps.len());
        ui.add_space(4.0);
        if n == 0 {
            hint(ui, "Empty. Use the Frames tool and click frames on the sheet, or the strip below it.");
        } else {
            self.tiles(ui, c);
            let cur = self.sel.step.filter(|i| *i < n);
            ui.horizontal(|ui| {
                let on = cur.is_some();
                let i = cur.unwrap_or(0);
                if ui.add_enabled(on && i > 0, Button::new("Earlier")).on_hover_text("Play this frame earlier (Alt+Left)").clicked() {
                    self.move_step(uid, steps, i, i - 1);
                }
                if ui.add_enabled(on && i + 1 < n, Button::new("Later")).on_hover_text("Play this frame later (Alt+Right)").clicked() {
                    self.move_step(uid, steps, i, i + 1);
                }
                if ui.add_enabled(on, Button::new("Copy")).on_hover_text("Duplicate this frame").clicked() {
                    let mut v = steps.to_vec();
                    v.insert(i + 1, v[i].clone());
                    set_steps(self.edits, "", uid, v);
                    self.sel.step = Some(i + 1);
                }
                if ui.add_enabled(on, Button::new("Remove")).on_hover_text("Remove from the animation (Delete)").clicked() {
                    self.remove_step(uid, steps, i);
                }
            });
            ui.horizontal(|ui| {
                let Some(i) = cur else {
                    hint(ui, "Select a frame to move, copy, time or remove it.");
                    return;
                };
                ui.label("hold");
                let mut ms = steps[i].ms;
                let r = ui.add(DragValue::new(&mut ms).range(0..=MAX_FRAME_MS).speed(2).suffix(" ms").update_while_editing(false));
                r.on_hover_text("How long this frame stays up. 0: the animation's fps.").accessible_name("Frame duration");
                if ms != steps[i].ms {
                    let mut v = steps.to_vec();
                    v[i].ms = ms;
                    set_steps(self.edits, format!("hold {uid} {i}"), uid, v);
                }
                hint(ui, &format!("{} of {n}", i + 1));
            });
        }
        ui.horizontal_wrapped(|ui| {
            if link(ui, "All frames").clicked() {
                set_steps(self.edits, "", uid, self.table.all_steps());
            }
            if n >= 2 && link(ui, "Reverse").clicked() {
                set_steps(self.edits, "", uid, steps.iter().rev().cloned().collect());
            }
            if n >= 3 && link(ui, "Ping-pong").on_hover_text("Play forward then back").clicked() {
                set_steps(self.edits, "", uid, steps.iter().chain(steps[1..n - 1].iter().rev()).cloned().collect());
            }
            if n >= 1 && link(ui, "Clear").clicked() {
                set_steps(self.edits, "", uid, vec![]);
            }
        });
    }

    fn move_step(&mut self, uid: u64, steps: &[Step], from: usize, to: usize) {
        if from != to && from < steps.len() && to < steps.len() {
            let mut v = steps.to_vec();
            let s = v.remove(from);
            v.insert(to, s);
            set_steps(self.edits, "", uid, v);
            self.sel.step = Some(to);
        }
    }

    fn remove_step(&mut self, uid: u64, steps: &[Step], i: usize) {
        let mut v = steps.to_vec();
        v.remove(i);
        self.sel.step = (!v.is_empty()).then(|| i.min(v.len() - 1));
        set_steps(self.edits, "", uid, v);
    }

    /// The frames in play order: a wrapped grid of which only the visible part is
    /// drawn, so a clip can hold thousands.
    fn tiles(&mut self, ui: &mut Ui, c: &Clip) {
        const TILE: Vec2 = vec2(44.0, 54.0);
        let n = c.steps.len();
        let cols = ((ui.available_width() - 12.0) / TILE.x).floor().max(1.0) as usize;
        let rows = n.div_ceil(cols);
        let id = Id::unique(("timeline", c.uid));

        // Keep the end in view while frames are being added, and the selection in
        // view while it's moved by keys.
        let was: usize = ui.data(|d| d.get_temp(id)).unwrap_or(n);
        ui.data_mut(|d| d.insert_temp(id, n));
        let mut reveal = (n > was).then_some(n - 1);

        let (mut from_to, mut remove) = (None, false);
        let focused = ui.memory(|m| m.has_focus(id));
        if focused {
            ui.memory_mut(|m| m.set_focus_lock_filter(id, EventFilter { horizontal_arrows: true, vertical_arrows: true, ..Default::default() }));
            let cur = self.sel.step.unwrap_or(0).min(n - 1);
            let (d, alt, del) = ui.input(|i| {
                let k = |k| i.num_presses(k) as isize;
                let d = k(Key::ArrowRight) - k(Key::ArrowLeft) + (k(Key::ArrowDown) - k(Key::ArrowUp)) * cols as isize;
                (d, i.modifiers.alt, i.key_pressed(Key::Delete) || i.key_pressed(Key::Backspace))
            });
            let to = cur.saturating_add_signed(d).min(n - 1);
            if d != 0 {
                if alt {
                    from_to = Some((cur, to));
                } else {
                    self.sel.step = Some(to);
                }
                reveal = Some(to);
            }
            remove = del && self.sel.step.is_some();
        }

        let source = ScrollSource { drag: DragScroll::Never, ..Default::default() };
        let area = ScrollArea::vertical().id_salt(("tiles", c.uid)).max_height(TILE.y * 3.4).scroll_source(source);
        let out = area.show_viewport(ui, |ui, view| {
            let (whole, _) = ui.allocate_exact_size(vec2(TILE.x * cols as f32, TILE.y * rows as f32), Sense::hover());
            ui.interact(whole, id, Sense::click()).accessible_name(format!("Frames of {}, in play order", c.name));
            if let Some(i) = reveal {
                let at = whole.min + vec2((i % cols) as f32 * TILE.x, (i / cols) as f32 * TILE.y);
                ui.scroll_to_rect(Rect::from_min_size(at, TILE), None);
            }
            let first = (view.min.y / TILE.y).max(0.0) as usize;
            let last = ((view.max.y / TILE.y).ceil() as usize).min(rows);
            for i in first * cols..(last * cols).min(n) {
                let at = whole.min + vec2((i % cols) as f32 * TILE.x, (i / cols) as f32 * TILE.y);
                let rect = Rect::from_min_size(at, TILE).shrink(2.0);
                let f = self.table.get(&c.steps[i]);
                let r = ui.interact(rect, id.with(i), Sense::click_and_drag());
                let r = r.accessible_name(match &f {
                    Some(f) => format!("{}: frame {}", i + 1, f.index),
                    None => format!("{}: missing frame", i + 1),
                });
                if r.clicked() || r.drag_started() {
                    self.sel.step = Some(i);
                    ui.memory_mut(|m| m.request_focus(id));
                }
                r.dnd_set_drag_payload(Drag { uid: c.uid, from: i });
                let over = r.dnd_hover_payload::<Drag>().is_some_and(|d| d.uid == c.uid);
                if let Some(d) = r.dnd_release_payload::<Drag>()
                    && d.uid == c.uid
                {
                    from_to = Some((d.from, i));
                }
                self.tile(ui, c, i, f.as_ref().map(|f| (f.index, f)), rect, over);
            }
        });
        if focused {
            let mut r = out.inner_rect;
            r.max.y = r.max.y.min(r.min.y + out.content_size.y);
            ui.painter().rect_stroke(r, 4.0, Stroke::new(1.0, theme::ACCENT), StrokeKind::Outside);
        }
        if let Some((a, b)) = from_to {
            self.move_step(c.uid, &c.steps, a, b);
        } else if remove {
            self.remove_step(c.uid, &c.steps, self.sel.step.unwrap_or(0).min(n - 1));
        }
    }

    fn tile(&mut self, ui: &Ui, c: &Clip, i: usize, f: Option<(usize, &sprite_core::doc::Frame)>, rect: Rect, over: bool) {
        let p = ui.painter();
        let on = self.sel.step == Some(i);
        p.rect_filled(rect, 4.0, theme::BG);
        let colour = if over { theme::GREEN } else if on { theme::ACCENT } else { theme::BORDER };
        p.rect_stroke(rect, 4.0, Stroke::new(if on || over { 2.0 } else { 1.0 }, colour), StrokeKind::Inside);
        let pic = Rect::from_min_size(rect.min + vec2(3.0, 3.0), Vec2::splat(rect.width() - 6.0));
        let hold = if c.steps[i].ms > 0 { "*" } else { "" };
        let text = match f {
            Some((n, f)) => {
                if let Some(sheet) = self.doc.sheet(&f.sheet) {
                    let t = self.sheets.get(ui.ctx(), sheet, &self.doc.transparent);
                    thumb(ui, p, t.as_deref(), f.rect, pic, c.flip);
                }
                format!("{n}{hold}")
            }
            None => "gone".into(),
        };
        let at = pos2(rect.center().x, rect.bottom() - 2.0);
        p.text(at, Align2::CENTER_BOTTOM, text, FontId::monospace(10.0), if f.is_some() { theme::MUTED } else { theme::DANGER });
    }
}

struct Drag {
    uid: u64,
    from: usize,
}
