//! Slice a sheet into a grid of tiles, like Aseprite's "Import Sprite Sheet".

use crate::canvas::{tile_lines, tile_numbers};
use crate::sheets::{Sheets, checker};
use crate::theme;
use crate::view::{View, snap};
use crate::widgets::{hint, link, modal, num, plural};
use eframe::egui::{self, ComboBox, Grid, Key, Sense, Stroke, TextEdit, Ui, Vec2, vec2};
use sprite_core::doc::{Doc, Sheet, SliceScope};
use sprite_core::geom::{self, Order, Region, fit_count};
use sprite_core::{MAX_GAP, MAX_REPEAT, new_id};

pub struct Slicer {
    pub doc: u64,
    sheet: Sheet,
    rule: String,
    f: Region,
    /// Opened from one region: change just that one.
    only: bool,
    has_regions: bool,
    replace: bool,
    make_idle: bool,
    view: View,
}

pub enum Outcome {
    Open,
    Cancel,
    Apply { region: Region, scope: SliceScope, make_idle: bool },
}

impl Slicer {
    pub fn new(doc_id: u64, doc: &Doc, sheet: &Sheet, region: Option<&Region>) -> Slicer {
        let mut here = doc.regions.iter().filter(|r| r.sheet == sheet.id);
        let first = here.next();
        let f = region.or(first).cloned().unwrap_or_else(|| {
            let (w, h) = geom::guess_grid(sheet.w, sheet.h);
            let mut r = Region::new(&sheet.id, geom::Rect { x: 0, y: 0, w, h });
            (r.cols, r.rows) = ((sheet.w / w).min(MAX_REPEAT), (sheet.h / h).min(MAX_REPEAT));
            r
        });
        Slicer {
            doc: doc_id,
            sheet: sheet.clone(),
            rule: doc.transparent.clone(),
            f,
            only: region.is_some(),
            has_regions: first.is_some(),
            replace: true,
            make_idle: region.is_none() && !doc.clips.iter().any(|c| !c.steps.is_empty()),
            view: View::default(),
        }
    }

    /// `typing`: Escape leaves the field first, not the slicer.
    pub fn show(&mut self, ctx: &egui::Context, sheets: &mut Sheets, typing: bool) -> Outcome {
        let mut out = Outcome::Open;
        let screen = ctx.content_rect().size() - vec2(80.0, 80.0);
        let size = vec2(screen.x.min(1100.0), screen.y.min(720.0)).max(vec2(480.0, 320.0));
        let modal = modal(ctx, "slicer").show(ctx, |ui| {
            ui.set_width(size.x);
            ui.set_height(size.y);
            let what = match (self.only, self.f.name.as_str()) {
                (true, "") => "region".to_owned(),
                (true, name) => format!("region \"{name}\""),
                (false, _) => format!("\"{}\"", self.sheet.name),
            };
            ui.heading(format!("Slice {what}"));
            hint(ui, &format!("{}×{} px. Set where the tiles start, their size, and how many. Frames are numbered in the preview.", self.sheet.w, self.sheet.h));
            let fitted = self.f.fitted(self.sheet.w, self.sheet.h);
            egui::Panel::bottom("slicer-actions").show_separator_line(false).frame(egui::Frame::NONE.inner_margin(egui::Margin { top: 10, ..Default::default() })).show(ui, |ui| {
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add(theme::primary(if self.only { "Apply" } else { "Slice" })).clicked() {
                        let scope = match (self.only, self.has_regions && !self.replace) {
                            (true, _) => SliceScope::Region,
                            (false, true) => SliceScope::Add,
                            (false, false) => SliceScope::Sheet,
                        };
                        let mut region = fitted.clone();
                        if scope == SliceScope::Add {
                            region.id = new_id().into();
                        }
                        out = Outcome::Apply { region, scope, make_idle: self.make_idle };
                    }
                    if ui.button("Cancel").clicked() {
                        out = Outcome::Cancel;
                    }
                });
            });
            egui::Panel::right("slicer-form").exact_size(280.0).resizable(false).show_separator_line(false).frame(egui::Frame::NONE.inner_margin(egui::Margin { left: 12, ..Default::default() })).show(ui, |ui| {
                egui::ScrollArea::vertical().show(ui, |ui| self.form(ui, &fitted));
            });
            egui::CentralPanel::no_frame().show(ui, |ui| {
                ui.horizontal(|ui| self.view.controls(ui));
                self.preview(ui, sheets);
            });
        });
        if modal.is_top_modal && !modal.any_popup_open && !typing && ctx.input(|i| i.key_pressed(Key::Escape)) {
            out = Outcome::Cancel;
        }
        out
    }

    fn preview(&mut self, ui: &mut Ui, sheets: &mut Sheets) {
        let (r, p) = ui.allocate_painter(ui.available_size().max(Vec2::splat(80.0)), Sense::drag());
        let p = p.with_clip_rect(r.rect.intersect(p.clip_rect()));
        let v = &mut self.view;
        v.begin(r.rect, &self.sheet.id, self.sheet.w, self.sheet.h);
        v.input(ui, &r, true);
        let whole = geom::Rect { x: 0, y: 0, w: self.sheet.w, h: self.sheet.h };
        let on_screen = snap(ui, v.rect_to_screen(whole));
        p.rect_filled(r.rect, 0.0, theme::BG);
        checker(&p.with_clip_rect(p.clip_rect().intersect(on_screen)), on_screen, 8.0);
        if let Some(t) = sheets.get(ui.ctx(), &self.sheet, &self.rule) {
            t.paint(&p, whole, on_screen, false);
        }
        // Green inside the sheet; red past its edge.
        let inside = p.with_clip_rect(p.clip_rect().intersect(on_screen.expand(1.0)));
        tile_lines(&p, v, &self.f, theme::DANGER);
        tile_lines(&inside, v, &self.f, theme::GREEN);
        tile_numbers(&p, v, &self.f, 0, |_| false);
        let o = v.to_screen(self.f.x as f32, self.f.y as f32);
        let line = Stroke::new(1.0, theme::ACCENT.gamma_multiply(0.7));
        p.hline(r.rect.x_range(), p.round_to_pixel_center(o.y), line);
        p.vline(p.round_to_pixel_center(o.x), r.rect.y_range(), line);
    }

    fn form(&mut self, ui: &mut Ui, fitted: &Region) {
        let (sw, sh) = (self.sheet.w, self.sheet.h);
        let f = &mut self.f;
        let order = |o: Order| if o == Order::Cols { "By columns (down, then right)" } else { "By rows (right, then down)" };
        ComboBox::from_id_salt("slice-order").width(250.0).selected_text(order(f.order)).show_ui(ui, |ui| {
            for o in [Order::Rows, Order::Cols] {
                ui.selectable_value(&mut f.order, o, order(o));
            }
        });
        ui.add_space(6.0);
        let (fit_cols, fit_rows) = (fit_count(f.x, f.w, f.gap_x, sw), fit_count(f.y, f.h, f.gap_y, sh));
        Grid::new("slice-numbers").num_columns(3).spacing(vec2(10.0, 8.0)).show(ui, |ui| {
            let row = |ui: &mut Ui, name: &str, a: (&str, &mut u32, u32, u32), b: (&str, &mut u32, u32, u32), auto: Option<(u32, u32)>| {
                ui.label(name);
                for (k, (label, v, lo, hi)) in [a, b].into_iter().enumerate() {
                    ui.horizontal(|ui| {
                        if let Some(n) = num(ui, label, *v, lo..=hi) {
                            *v = n;
                        }
                        if let Some(n) = auto
                            && link(ui, "auto").on_hover_text("As many as the sheet holds").accessible_name(format!("Fit {label}")).clicked()
                        {
                            *v = [n.0, n.1][k].min(MAX_REPEAT);
                        }
                    });
                }
                ui.end_row();
            };
            row(ui, "Origin x, y", ("X", &mut f.x, 0, sw - 1), ("Y", &mut f.y, 0, sh - 1), None);
            row(ui, "Tile w, h", ("Width", &mut f.w, 1, sw), ("Height", &mut f.h, 1, sh), None);
            row(ui, "Columns, rows", ("Columns", &mut f.cols, 1, MAX_REPEAT), ("Rows", &mut f.rows, 1, MAX_REPEAT), Some((fit_cols, fit_rows)));
            row(ui, "Padding x, y", ("Padding X", &mut f.gap_x, 0, MAX_GAP), ("Padding Y", &mut f.gap_y, 0, MAX_GAP), None);
        });
        ui.add_space(6.0);
        ui.label("Region name (optional)");
        ui.add(TextEdit::singleline(&mut f.name).char_limit(32).hint_text("e.g. walk")).accessible_name("Region name");
        ui.add_space(6.0);

        let (count, kept) = (f.count(), fitted.count());
        let last = f.bounds();
        let mut text = format!("{} of {}×{}", plural(count, "frame"), f.w, f.h);
        if kept < count {
            text += &format!(". {} start past the edge of the sheet and will be left out.", count - kept);
        } else if last.x + last.w > sw || last.y + last.h > sh {
            text += ". Some tiles hang over the edge of the sheet (red).";
        }
        ui.label(text);
        ui.add_space(6.0);
        if self.has_regions && !self.only {
            ui.checkbox(&mut self.replace, "Replace this sheet's regions").on_hover_text("Off: add this as another region");
        }
        ui.checkbox(&mut self.make_idle, "Set \"idle\" to all frames");
    }
}
