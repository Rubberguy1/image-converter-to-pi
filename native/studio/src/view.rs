//! Zoom and pan over a sheet: wheel, trackpad pinch and touch, middle-, right- or
//! Space-drag.

use eframe::egui::{Key, PointerButton, Pos2, Rect, Response, Ui, Vec2, vec2};
use sprite_core::geom;

const MIN_ZOOM: f32 = 0.05;
const MAX_ZOOM: f32 = 32.0;

#[derive(Clone, Default)]
pub struct View {
    pub zoom: f32,
    /// Sheet point at the centre of the canvas.
    centre: Vec2,
    /// Where the canvas is on screen.
    pub rect: Option<Rect>,
    /// What was last fitted; a different sheet is fitted afresh.
    fitted: Option<(String, u32, u32)>,
    /// The user zoomed or panned: stop refitting when the window is resized.
    touched: bool,
}

impl View {
    pub fn fit(&mut self) {
        self.touched = false;
        self.fitted = None;
    }

    /// Call first each frame, with the canvas's place and the sheet in it.
    pub fn begin(&mut self, rect: Rect, id: &str, w: u32, h: u32) {
        let same = self.fitted.as_ref().is_some_and(|f| (f.0.as_str(), f.1, f.2) == (id, w, h));
        let moved = self.rect.is_none_or(|r| r.size() != rect.size());
        self.rect = Some(rect);
        if same && (self.touched || !moved) {
            return;
        }
        let k = ((rect.width() - 24.0) / w as f32).min((rect.height() - 24.0) / h as f32);
        self.zoom = if k >= 1.0 { k.floor().min(MAX_ZOOM) } else { k.max(MIN_ZOOM) };
        self.centre = vec2(w as f32, h as f32) / 2.0;
        self.fitted = Some((id.to_owned(), w, h));
        self.touched = false;
    }

    fn mid(&self) -> Pos2 {
        self.rect.map_or(Pos2::ZERO, |r| r.center())
    }
    pub fn to_screen(&self, x: f32, y: f32) -> Pos2 {
        self.mid() + (vec2(x, y) - self.centre) * self.zoom
    }
    pub fn to_sheet(&self, p: Pos2) -> Vec2 {
        (p - self.mid()) / self.zoom + self.centre
    }
    pub fn rect_to_screen(&self, r: geom::Rect) -> Rect {
        Rect { min: self.to_screen(r.x as f32, r.y as f32), max: self.to_screen((r.x + r.w) as f32, (r.y + r.h) as f32) }
    }
    /// The part of the sheet on screen.
    pub fn visible(&self) -> Rect {
        let r = self.rect.unwrap_or(Rect::ZERO);
        Rect { min: self.to_sheet(r.min).to_pos2(), max: self.to_sheet(r.max).to_pos2() }
    }

    /// Zoom, keeping the sheet point under `at` where it is (default: the centre).
    pub fn zoom_to(&mut self, zoom: f32, at: Option<Pos2>) {
        let off = at.unwrap_or(self.mid()) - self.mid();
        let zoom = zoom.clamp(MIN_ZOOM, MAX_ZOOM);
        self.centre += off / self.zoom - off / zoom;
        self.zoom = zoom;
        self.touched = true;
    }

    fn pan(&mut self, d: Vec2) {
        if d != Vec2::ZERO {
            self.centre -= d / self.zoom;
            self.touched = true;
        }
    }

    /// Handle zooming and panning. Returns true while the pointer belongs to the
    /// view, so tools leave it alone.
    pub fn input(&mut self, ui: &Ui, r: &Response, drag_pans: bool) -> bool {
        let space = r.has_focus() && ui.input(|i| i.key_down(Key::Space));
        if r.contains_pointer() {
            let (pinch, wheel, at) = ui.input(|i| (i.zoom_delta(), i.smooth_scroll_delta().y, i.pointer.hover_pos()));
            let factor = pinch * (wheel * 0.0025).exp();
            if factor != 1.0 {
                self.zoom_to(self.zoom * factor, at);
            }
        }
        if let Some(t) = ui.input(|i| i.multi_touch())
            && r.contains_pointer()
        {
            self.pan(t.translation_delta);
            return true;
        }
        let pan = r.dragged_by(PointerButton::Middle)
            || r.dragged_by(PointerButton::Secondary)
            || ((space || drag_pans) && r.dragged_by(PointerButton::Primary));
        if pan {
            self.pan(r.drag_delta());
        }
        pan || space
    }

    /// The columns and rows of a region that are on screen: (first col, last col,
    /// first row, last row); empty when first > last.
    pub fn tiles(&self, r: &geom::Region) -> (u32, u32, u32, u32) {
        let v = self.visible();
        let range = |start: u32, tile: u32, gap: u32, n: u32, lo: f32, hi: f32| {
            let step = (tile + gap) as f32;
            let first = ((lo - (start + tile) as f32) / step).floor() + 1.0;
            let last = ((hi - start as f32) / step).floor();
            if last < 0.0 { (1, 0) } else { (first.max(0.0) as u32, (last as u32).min(n - 1)) }
        };
        let (c0, c1) = range(r.x, r.w, r.gap_x, r.cols, v.left(), v.right());
        let (r0, r1) = range(r.y, r.h, r.gap_y, r.rows, v.top(), v.bottom());
        (c0, c1, r0, r1)
    }

    /// Zoom buttons for a toolbar.
    pub fn controls(&mut self, ui: &mut Ui) {
        if ui.button("−").on_hover_text("Zoom out").accessible_name("Zoom out").clicked() {
            self.zoom_to(self.zoom * 0.8, None);
        }
        ui.add_sized([48.0, 20.0], eframe::egui::Label::new(format!("{:.0}%", self.zoom * 100.0)));
        if ui.button("+").on_hover_text("Zoom in").accessible_name("Zoom in").clicked() {
            self.zoom_to(self.zoom * 1.25, None);
        }
        if ui.button("Fit").on_hover_text("Fit the sheet").clicked() {
            self.fit();
        }
        if ui.button("1×").on_hover_text("Actual size").clicked() {
            self.zoom_to(1.0, None);
        }
        if ui.button("4×").clicked() {
            self.zoom_to(4.0, None);
        }
    }
}

/// Snap to whole screen pixels, so pixel art edges stay crisp.
pub fn snap(ui: &Ui, r: Rect) -> Rect {
    let k = ui.ctx().pixels_per_point();
    let f = |p: Pos2| Pos2::new((p.x * k).round() / k, (p.y * k).round() / k);
    Rect { min: f(r.min), max: f(r.max) }
}
