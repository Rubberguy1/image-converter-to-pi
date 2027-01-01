//! The sheet canvas: draw, move and resize regions; click frames into an
//! animation. A drag is shown live and applied when the button is released.

use crate::document::{Edits, Selection, Tool};
use crate::sheets::{Sheets, checker};
use crate::theme;
use crate::view::{View, snap};
use eframe::egui::{Align2, Color32, CursorIcon, FontId, Key, Painter, Pos2, Rect, Sense, Shape, Stroke, StrokeKind, Ui, Vec2, vec2};
use sprite_core::doc::{Clip, Doc, FrameTable, Sheet};
use sprite_core::geom::{self, Region};
use std::sync::Arc;

const HANDLE: f32 = 7.0;

#[derive(Default)]
pub struct Canvas {
    drag: Option<Drag>,
    marks: Marks,
}

/// Which frames the selected animation uses, worked out once per change.
#[derive(Default)]
struct Marks {
    /// Document, revision and animation this is for.
    of: (u64, u64, u64),
    /// Per frame number: how often it's used, and its first places.
    used: Vec<(u32, [u32; 3])>,
}

impl Marks {
    fn update(&mut self, of: (u64, u64), clip: Option<&Clip>, table: &FrameTable) {
        let of = (of.0, of.1, clip.map_or(0, |c| c.uid));
        if self.of == of {
            return;
        }
        self.of = of;
        self.used.clear();
        self.used.resize(table.count, (0, [0; 3]));
        for (i, s) in clip.iter().flat_map(|c| c.steps.iter().enumerate()) {
            if let Some(u) = table.index_of(s).and_then(|n| self.used.get_mut(n)) {
                if let Some(p) = u.1.get_mut(u.0 as usize) {
                    *p = i as u32 + 1;
                }
                u.0 += 1;
            }
        }
    }
    fn has(&self, n: usize) -> bool {
        self.used.get(n).is_some_and(|u| u.0 > 0)
    }
    fn text(&self, n: usize) -> String {
        match self.used.get(n) {
            Some((u, _)) if *u > 3 => format!("{n} ·{u}×"),
            Some((u, at)) => format!("{n} ·{}", at[..*u as usize].iter().map(ToString::to_string).collect::<Vec<_>>().join(",")),
            None => String::new(),
        }
    }
}

enum Drag {
    Move { reg: Region, from: Vec2, now: Region },
    Resize { reg: Region, right: bool, bottom: bool, now: Region },
    New { from: (u32, u32), rect: Option<geom::Rect> },
}

impl Drag {
    fn region(&self) -> Option<&Region> {
        match self {
            Drag::Move { now, .. } | Drag::Resize { now, .. } => Some(now),
            Drag::New { .. } => None,
        }
    }
}

pub fn toolbar(ui: &mut Ui, doc: &Doc, sel: &mut Selection, view: &mut View) {
    ui.horizontal_wrapped(|ui| {
        let tool = sel.tool(doc);
        if ui.selectable_label(tool == Tool::Regions, "Regions").on_hover_text("Drag on the sheet to crop a region, drag a region to move it, drag its corners to resize (R)").clicked() {
            sel.tool = Tool::Regions;
        }
        let frames = ui.add_enabled(!doc.clips.is_empty(), eframe::egui::Button::selectable(tool == Tool::Frames, "Frames"));
        if frames.on_hover_text("Click frames in play order to add them to the selected animation (F)").on_disabled_hover_text("Add an animation first").clicked() {
            sel.tool = Tool::Frames;
        }
        ui.separator();
        view.controls(ui);
    });
    crate::widgets::hint(ui, match sel.tool(doc) {
        Tool::Regions => "Drag to crop. Drag a corner to resize. Wheel zooms, Space or middle button pans.",
        Tool::Frames => "Click frames in play order. Wheel zooms, Space or middle button pans.",
    });
}

impl Canvas {
    #[allow(clippy::too_many_arguments)]
    pub fn show(&mut self, ui: &mut Ui, of: (u64, u64), doc: &Doc, table: &FrameTable, sheet: &Sheet, sel: &mut Selection, view: &mut View, sheets: &mut Sheets, edits: &mut Edits) {
        let (r, p) = ui.allocate_painter(ui.available_size(), Sense::click_and_drag());
        let r = r.accessible_name(format!("Sheet {}", sheet.name));
        view.begin(r.rect, &sheet.id, sheet.w, sheet.h);
        let tool = sel.tool(doc);
        let clip = sel.clip(doc);
        let region = sel.region(doc);

        if r.contains_pointer() && ui.input(|i| i.pointer.any_pressed()) {
            r.request_focus();
        }
        let hover = r.hover_pos().map(|p| view.to_sheet(p));
        let mut hovered = None;
        if view.input(ui, &r, false) {
            self.drag = None; // a second finger turns a drag into a pinch
            ui.ctx().set_cursor_icon(CursorIcon::Grab);
        } else if tool == Tool::Frames {
            self.drag = None;
            hovered = hover.and_then(|h| frame_at(table, sheet, h));
            if hovered.is_some() {
                ui.ctx().set_cursor_icon(CursorIcon::PointingHand);
            }
            if r.clicked()
                && let (Some(n), Some(c)) = (hovered, clip)
            {
                add_frame(table, n, c, edits);
            }
        } else {
            if r.contains_pointer() {
                ui.ctx().set_cursor_icon(CursorIcon::Crosshair);
            }
            self.regions(ui, &r, table, sheet, sel, region, view, edits);
        }
        if r.has_focus() && tool == Tool::Regions {
            keys(ui, &r, sheet, region, sel, edits);
        }

        let selected = sel.region(doc).map(|r| r.id.clone());
        let p = p.with_clip_rect(r.rect);
        let tex = sheets.get(ui.ctx(), sheet, &doc.transparent);
        let whole = geom::Rect { x: 0, y: 0, w: sheet.w, h: sheet.h };
        let on_screen = snap(ui, view.rect_to_screen(whole));
        p.rect_filled(r.rect, 0.0, theme::BG);
        checker(&p.with_clip_rect(r.rect.intersect(on_screen)), on_screen, 8.0);
        match (tex, sheets.error(sheet)) {
            (Some(t), _) => t.paint(&p, whole, on_screen, false),
            (None, Some(e)) => drop(p.text(r.rect.center(), Align2::CENTER_CENTER, e, FontId::proportional(14.0), theme::DANGER)),
            (None, None) => drop(p.text(r.rect.center(), Align2::CENTER_CENTER, "Loading sheet…", FontId::proportional(14.0), theme::MUTED)),
        }
        p.rect_stroke(on_screen, 0.0, Stroke::new(1.0, theme::BORDER), StrokeKind::Outside);
        pixel_grid(&p, view, sheet);

        self.marks.update(of, clip, table);
        for (k, reg) in table.regions.iter().enumerate().filter(|(_, r)| r.sheet == sheet.id) {
            let live = self.drag.as_ref().and_then(Drag::region).filter(|d| d.id == reg.id).unwrap_or(reg);
            let is_sel = Some(&reg.id) == selected.as_ref();
            draw_region(&p, view, live, table.starts[k], is_sel, tool, &self.marks, hovered);
        }
        if let Some(Drag::New { rect: Some(n), .. }) = &self.drag {
            let s = view.rect_to_screen(*n);
            p.extend(Shape::dashed_line(&[s.left_top(), s.right_top(), s.right_bottom(), s.left_bottom(), s.left_top()], Stroke::new(1.0, theme::ACCENT), 4.0, 3.0));
            label(&p, s.left_top() - vec2(0.0, 16.0), &format!("{}×{}", n.w, n.h), f32::INFINITY, false);
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn regions(&mut self, ui: &Ui, r: &eframe::egui::Response, table: &FrameTable, sheet: &Sheet, sel: &mut Selection, region: Option<&Region>, view: &View, edits: &mut Edits) {
        let (pressed, released, pos) = ui.input(|i| (i.pointer.primary_pressed(), i.pointer.primary_released(), i.pointer.interact_pos()));
        let Some(pos) = pos else { return };
        let at = view.to_sheet(pos);
        let px = |v: f32, max: u32| v.floor().clamp(0.0, max as f32) as u32;
        if pressed && r.contains_pointer() {
            let corner = region.and_then(|reg| Some((reg, corner_at(view.rect_to_screen(reg.bounds()), pos)?)));
            let hit = table.regions.iter().rev().filter(|g| g.sheet == sheet.id).find(|g| {
                let b = g.bounds();
                (b.x as f32..(b.x + b.w) as f32).contains(&at.x) && (b.y as f32..(b.y + b.h) as f32).contains(&at.y)
            });
            self.drag = Some(match (corner, hit) {
                (Some((reg, (right, bottom))), _) => Drag::Resize { reg: reg.clone(), right, bottom, now: reg.clone() },
                (None, Some(reg)) => {
                    sel.region = Some(Some(reg.id.clone()));
                    Drag::Move { reg: reg.clone(), from: at, now: reg.clone() }
                }
                (None, None) => {
                    sel.region = Some(None);
                    Drag::New { from: (px(at.x, sheet.w), px(at.y, sheet.h)), rect: None }
                }
            });
        }
        match &mut self.drag {
            Some(Drag::Move { reg, from, now }) => {
                // Kept on the sheet: a tile pushed over the edge would be cut down.
                let to = |start: u32, d: f32, max: u32| (start as f32 + d).round().clamp(0.0, max as f32) as u32;
                now.x = to(reg.x, at.x - from.x, sheet.w.saturating_sub(reg.w));
                now.y = to(reg.y, at.y - from.y, sheet.h.saturating_sub(reg.h));
            }
            Some(Drag::Resize { reg, right, bottom, now }) => *now = resized(reg, *right, *bottom, at, sheet),
            Some(Drag::New { from, rect }) if r.dragged() => {
                let (x, y) = (px(at.x, sheet.w), px(at.y, sheet.h));
                let (x0, y0) = (from.0.min(x), from.1.min(y));
                let (x1, y1) = ((from.0.max(x) + 1).min(sheet.w), (from.1.max(y) + 1).min(sheet.h));
                *rect = (x1 > x0 && y1 > y0).then_some(geom::Rect { x: x0, y: y0, w: x1 - x0, h: y1 - y0 });
            }
            _ => {}
        }
        if released {
            match self.drag.take() {
                Some(Drag::Move { now, reg, .. } | Drag::Resize { now, reg, .. }) if now != reg => {
                    edits.push("", move |d| {
                        if let Some(r) = d.region_mut(&now.id) {
                            *r = now;
                        }
                    });
                }
                Some(Drag::New { rect: Some(n), .. }) if n.w >= 2 && n.h >= 2 => {
                    let reg = Region::new(&sheet.id, n);
                    sel.region = Some(Some(reg.id.clone()));
                    edits.push("", move |d| d.regions.push(reg));
                }
                _ => {}
            }
        }
    }
}

/// Append frame `n` to an animation.
pub fn add_frame(table: &FrameTable, n: usize, clip: &Clip, edits: &mut Edits) {
    let (Some(f), uid) = (table.at(n), clip.uid) else { return };
    edits.push("", move |d| {
        if let Some(c) = d.clip_mut(uid) {
            Arc::make_mut(&mut c.steps).push(f.step());
        }
    });
}

fn keys(ui: &Ui, r: &eframe::egui::Response, sheet: &Sheet, region: Option<&Region>, sel: &mut Selection, edits: &mut Edits) {
    // Arrow keys move the region, not the keyboard focus.
    let filter = eframe::egui::EventFilter { horizontal_arrows: true, vertical_arrows: true, escape: true, ..Default::default() };
    ui.memory_mut(|m| m.set_focus_lock_filter(r.id, filter));
    let Some(reg) = region else { return };
    let (d, delete, escape) = ui.input(|i| {
        let n = |k: Key| i.num_presses(k) as i64;
        let k = if i.modifiers.shift { 8 } else { 1 };
        let d = ((n(Key::ArrowRight) - n(Key::ArrowLeft)) * k, (n(Key::ArrowDown) - n(Key::ArrowUp)) * k);
        (d, i.key_pressed(Key::Delete) || i.key_pressed(Key::Backspace), i.key_pressed(Key::Escape))
    });
    let id = reg.id.clone();
    if d != (0, 0) {
        let to = |v: u32, d: i64, max: u32| (i64::from(v) + d).clamp(0, i64::from(max)) as u32;
        let (x, y) = (to(reg.x, d.0, sheet.w.saturating_sub(reg.w)), to(reg.y, d.1, sheet.h.saturating_sub(reg.h)));
        edits.push(format!("nudge {id}"), move |d| {
            if let Some(r) = d.region_mut(&id) {
                (r.x, r.y) = (x, y);
            }
        });
    } else if delete {
        sel.region = Some(None);
        edits.push("", move |d| d.regions.retain(|r| r.id != id));
    } else if escape {
        sel.region = Some(None);
    }
}

fn frame_at(table: &FrameTable, sheet: &Sheet, at: Vec2) -> Option<usize> {
    let here = table.regions.iter().zip(&table.starts).rev().filter(|(r, _)| r.sheet == sheet.id);
    here.filter_map(|(r, start)| r.tile_at(at.x, at.y).map(|(c, row)| start + r.number(c, row))).next()
}

/// Which corner is under the pointer: (right?, bottom?).
fn corner_at(b: Rect, p: Pos2) -> Option<(bool, bool)> {
    let near = |a: f32, b: f32| (a - b).abs() <= HANDLE;
    let x = if near(p.x, b.right()) { Some(true) } else { near(p.x, b.left()).then_some(false) };
    let y = if near(p.y, b.bottom()) { Some(true) } else { near(p.y, b.top()).then_some(false) };
    x.zip(y)
}

/// Corner handles sit on the outer bounds of the repeated grid; dragging one
/// changes the tile size and the grid follows.
fn resized(reg: &Region, right: bool, bottom: bool, at: Vec2, sheet: &Sheet) -> Region {
    let b = reg.bounds();
    let axis = |start: u32, len: u32, n: u32, gap: u32, far: bool, at: f32, max: u32| -> (u32, u32) {
        let end = start + len;
        let at = at.round().clamp(0.0, max as f32) as u32;
        let (lo, hi) = if far { (start, at.max(start + n)) } else { (at.min(end - n), end) };
        let tile = ((f64::from(hi - lo) - f64::from((n - 1) * gap)) / f64::from(n)).round().max(1.0) as u32;
        let size = n * tile + (n - 1) * gap;
        (if far { start } else { end.saturating_sub(size) }, tile)
    };
    let (x, w) = axis(b.x, b.w, reg.cols, reg.gap_x, right, at.x, sheet.w);
    let (y, h) = axis(b.y, b.h, reg.rows, reg.gap_y, bottom, at.y, sheet.h);
    let fit = Region { x, y, w, h, ..reg.clone() }.fitted(sheet.w, sheet.h);
    Region { cols: reg.cols, rows: reg.rows, ..fit }
}

// --- painting ---

fn pixel_grid(p: &Painter, view: &View, sheet: &Sheet) {
    if view.zoom < 8.0 {
        return;
    }
    let v = view.visible();
    let line = Stroke::new(1.0, theme::MUTED.gamma_multiply(0.15));
    let (x0, x1) = (v.left().max(0.0).floor() as u32, (v.right().max(0.0).ceil() as u32).min(sheet.w));
    let (y0, y1) = (v.top().max(0.0).floor() as u32, (v.bottom().max(0.0).ceil() as u32).min(sheet.h));
    let (a, b) = (view.to_screen(x0 as f32, y0 as f32), view.to_screen(x1 as f32, y1 as f32));
    for x in x0..=x1 {
        p.vline(p.round_to_pixel_center(view.to_screen(x as f32, 0.0).x), a.y..=b.y, line);
    }
    for y in y0..=y1 {
        p.hline(a.x..=b.x, p.round_to_pixel_center(view.to_screen(0.0, y as f32).y), line);
    }
}

fn label(p: &Painter, at: Pos2, text: &str, max_w: f32, on: bool) {
    let (bg, fg) = if on { (theme::ACCENT, theme::ON_ACCENT) } else { (theme::BG.gamma_multiply(0.8), theme::TEXT) };
    let g = p.layout_no_wrap(text.to_owned(), FontId::monospace(10.0), fg);
    let at = at + vec2(1.0, 1.0);
    p.rect_filled(Rect::from_min_size(at, vec2((g.size().x + 4.0).min(max_w - 2.0), 13.0)), 0.0, bg);
    p.galley(at + vec2(2.0, 0.5), g, fg);
}

/// The outlines of a region's visible tiles, in one colour.
pub fn tile_lines(p: &Painter, view: &View, r: &Region, colour: Color32) {
    let (c0, c1, r0, r1) = view.tiles(r);
    if c0 > c1 || r0 > r1 || (r.w as f32 * view.zoom) < 3.0 || (r.h as f32 * view.zoom) < 3.0 {
        return;
    }
    let line = Stroke::new(1.0, colour);
    let many = (c1 - c0 + 1) as usize * (r1 - r0 + 1) as usize > 2000;
    if many || (r.gap_x == 0 && r.gap_y == 0) {
        // Rules across the whole grid: hundreds of lines, not thousands of boxes.
        let (a, b) = (view.rect_to_screen(r.cell(c0, r0)), view.rect_to_screen(r.cell(c1, r1)));
        for c in c0..=c1 {
            let t = view.rect_to_screen(r.cell(c, r0));
            p.vline(p.round_to_pixel_center(t.left()), a.top()..=b.bottom(), line);
            p.vline(p.round_to_pixel_center(t.right()), a.top()..=b.bottom(), line);
        }
        for row in r0..=r1 {
            let t = view.rect_to_screen(r.cell(c0, row));
            p.hline(a.left()..=b.right(), p.round_to_pixel_center(t.top()), line);
            p.hline(a.left()..=b.right(), p.round_to_pixel_center(t.bottom()), line);
        }
        return;
    }
    for row in r0..=r1 {
        for c in c0..=c1 {
            p.rect_stroke(view.rect_to_screen(r.cell(c, row)), 0.0, line, StrokeKind::Inside);
        }
    }
}

/// The number on each visible tile that has room for one.
pub fn tile_numbers(p: &Painter, view: &View, r: &Region, first: usize, skip: impl Fn(usize) -> bool) {
    if (r.w as f32 * view.zoom) < 20.0 || (r.h as f32 * view.zoom) < 14.0 {
        return;
    }
    let (c0, c1, r0, r1) = view.tiles(r);
    for row in r0..=r1 {
        for c in c0..=c1 {
            let n = first + r.number(c, row);
            if !skip(n) {
                let t = view.rect_to_screen(r.cell(c, row));
                label(p, t.min, &n.to_string(), t.width(), false);
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_region(p: &Painter, view: &View, r: &Region, first: usize, is_sel: bool, tool: Tool, marks: &Marks, hovered: Option<usize>) {
    tile_lines(p, view, r, theme::MUTED.gamma_multiply(0.7));
    tile_numbers(p, view, r, first, |n| marks.has(n));
    let (tw, th) = (r.w as f32 * view.zoom, r.h as f32 * view.zoom);
    if tw >= 3.0 && th >= 3.0 {
        let (c0, c1, r0, r1) = view.tiles(r);
        let line = Stroke::new(if tw >= 12.0 { 2.0 } else { 1.0 }, theme::ACCENT);
        for row in r0..=r1 {
            let mut c = c0;
            while c <= c1 {
                if !marks.has(first + r.number(c, row)) {
                    c += 1;
                    continue;
                }
                // Small neighbours share an outline: thousands may be on screen.
                let from = c;
                c += 1;
                while tw < 20.0 && c <= c1 && marks.has(first + r.number(c, row)) {
                    c += 1;
                }
                let t = view.rect_to_screen(r.cell(from, row)).union(view.rect_to_screen(r.cell(c - 1, row)));
                p.rect_stroke(t, 0.0, line, StrokeKind::Inside);
                if tw >= 20.0 {
                    label(p, t.min, &marks.text(first + r.number(from, row)), tw, true);
                }
            }
        }
    }
    if let Some(n) = hovered.filter(|n| (first..first + r.count()).contains(n)) {
        let (c, row) = r.col_row(n - first);
        p.rect_stroke(view.rect_to_screen(r.cell(c, row)), 0.0, Stroke::new(2.0, theme::GREEN), StrokeKind::Outside);
    }

    // The region's outline, name and (selected) corner handles.
    let b = view.rect_to_screen(r.bounds());
    let corners = [b.left_top(), b.right_top(), b.right_bottom(), b.left_bottom(), b.left_top()];
    if is_sel {
        p.rect_stroke(b, 0.0, Stroke::new(2.0, theme::ACCENT), StrokeKind::Middle);
    } else {
        p.extend(Shape::dashed_line(&corners, Stroke::new(1.0, theme::TEXT.gamma_multiply(0.55)), 4.0, 3.0));
    }
    if !r.name.is_empty() && b.width() >= 40.0 {
        let c = if is_sel { theme::ACCENT } else { theme::TEXT };
        p.text(b.left_top() - vec2(-2.0, 2.0), Align2::LEFT_BOTTOM, &r.name, FontId::proportional(11.0), c);
    }
    if is_sel && tool == Tool::Regions {
        for c in &corners[..4] {
            p.rect(Rect::from_center_size(*c, Vec2::splat(8.0)), 0.0, theme::ACCENT, Stroke::new(1.0, theme::ON_ACCENT), StrokeKind::Inside);
        }
    }
}
