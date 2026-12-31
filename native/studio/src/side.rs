//! The left side: open sprites, and the selected one's settings, sheets and
//! regions.

use crate::app::Cmd;
use crate::document::{Document, Edits, Selection};
use crate::jobs::Want;
use crate::sheets::Sheets;
use crate::theme;
use crate::widgets::{hint, link, name_field, num, plural, section, thumb};
use eframe::egui::{Align, Button, ComboBox, Grid, Id, Layout, Rect, Sense, Ui, Vec2, vec2};
use sprite_core::doc::{Doc, FrameTable, Sheet};
use sprite_core::geom::{ANCHORS, Order, Rect as Px, Region};
use sprite_core::{MAX_GAP, MAX_REPEAT, pixels};

/// Rows of open sprites.
pub fn documents(ui: &mut Ui, docs: &[Document], cur: u64, cmds: &mut Vec<Cmd>) {
    ui.strong("Sprites");
    for d in docs {
        ui.push_id(d.id, |ui| {
            ui.horizontal(|ui| {
                let dirty = d.is_dirty();
                let name = d.doc().name.as_str();
                let text = if dirty { format!("{name}  (unsaved)") } else { name.to_owned() };
                let w = ui.available_width() - 34.0;
                let r = ui.add(Button::selectable(d.id == cur, text).right_text("").truncate().min_size(vec2(w, 26.0)));
                if r.on_hover_text(d.status()).clicked() {
                    cmds.push(Cmd::Show(d.id));
                }
                if ui.add(Button::new("×").small()).on_hover_text("Close").accessible_name(format!("Close {name}")).clicked() {
                    cmds.push(Cmd::Close(d.id));
                }
            });
        });
    }
}

pub struct Side<'a> {
    pub id: u64,
    pub doc: &'a Doc,
    pub table: &'a FrameTable,
    pub sel: &'a mut Selection,
    pub sheets: &'a mut Sheets,
    pub edits: &'a mut Edits,
    pub cmds: &'a mut Vec<Cmd>,
}

impl Side<'_> {
    pub fn show(mut self, ui: &mut Ui) {
        self.settings(ui);
        self.sheet_list(ui);
        if let Some(sheet) = self.sel.sheet(self.doc) {
            self.regions(ui, sheet);
        }
    }

    fn settings(&mut self, ui: &mut Ui) {
        let d = self.doc;
        section(ui, "Sprite");
        ui.label("Name");
        if let Some(name) = name_field(ui, Id::unique(("sprite-name", self.id)), "Sprite name", "", &d.name, 48)
            && !name.trim().is_empty()
        {
            self.edits.push("", move |d| d.name = name.trim().to_owned());
        }
        ui.label("Transparency (all sheets)");
        let custom = pixels::parse_hex(&d.transparent);
        let text = match d.transparent.as_str() {
            "none" => "None (opaque)",
            _ if custom.is_some() => "Key a colour",
            _ => "Auto (alpha, else top-left colour)",
        };
        ui.horizontal(|ui| {
            let w = ui.available_width() - if custom.is_some() { 60.0 } else { 12.0 };
            let r = ComboBox::from_id_salt("transparency").width(w).selected_text(text).truncate().show_ui(ui, |ui| {
                for (value, label) in [("auto", "Auto (alpha, else top-left colour)"), ("none", "None (opaque)"), ("#ff00ff", "Key a colour")] {
                    let on = d.transparent == value || (value == "#ff00ff" && custom.is_some());
                    if ui.selectable_label(on, label).clicked() && !on {
                        self.edits.push("", move |d| d.transparent = value.into());
                    }
                }
            });
            r.response.accessible_name("Transparency");
            if let Some(mut rgb) = custom
                && ui.color_edit_button_srgb(&mut rgb).on_hover_text("Key colour").accessible_name("Key colour").changed()
            {
                self.edits.push("key colour", move |d| d.transparent = format!("#{:02x}{:02x}{:02x}", rgb[0], rgb[1], rgb[2]));
            }
        });
        let (bw, bh) = self.table.frame_box();
        ui.label(format!("Anchor (box {bw}×{bh})"));
        let r = ComboBox::from_id_salt("anchor").width(ui.available_width() - 12.0).selected_text(d.anchor.as_str()).show_ui(ui, |ui| {
            for a in ANCHORS {
                if ui.selectable_label(d.anchor == a, a).clicked() && d.anchor != a {
                    self.edits.push("", move |d| d.anchor = a.into());
                }
            }
        });
        r.response.accessible_name("Anchor").on_hover_text("Where smaller frames sit in the box, which is as large as the largest frame");
    }

    fn sheet_list(&mut self, ui: &mut Ui) {
        let d = self.doc;
        section(ui, &format!("Sheets ({})", d.sheets.len()));
        let selected = self.sel.sheet(d).map(|s| s.id.clone());
        for s in &d.sheets {
            ui.push_id(&s.id, |ui| {
                ui.horizontal(|ui| {
                    let (rect, r) = ui.allocate_exact_size(Vec2::splat(34.0), Sense::click());
                    let on = Some(&s.id) == selected.as_ref();
                    let p = ui.painter_at(rect);
                    p.rect_filled(rect, 4.0, theme::BG);
                    let tex = self.sheets.get(ui.ctx(), s, &d.transparent);
                    thumb(ui, &p, tex.as_deref(), Px { x: 0, y: 0, w: s.w, h: s.h }, rect.shrink(2.0), false);
                    if on {
                        p.rect_stroke(rect, 4.0, (2.0, theme::ACCENT), eframe::egui::StrokeKind::Inside);
                    }
                    let n: usize = d.regions.iter().filter(|r| r.sheet == s.id).map(Region::count).sum();
                    let w = ui.available_width() - 34.0;
                    let b = ui.add(Button::selectable(on, s.name.as_str()).right_text("").truncate().min_size(vec2(w, 34.0)));
                    let b = b.on_hover_text(format!("{}×{} px, {}", s.w, s.h, plural(n, "frame")));
                    if b.accessible_name(format!("Sheet {}, {}", s.name, plural(n, "frame"))).clicked() || r.clicked() {
                        self.sel.sheet = Some(s.id.clone());
                        self.sel.region = None;
                    }
                    let id = s.id.clone();
                    let rm = ui.add_enabled(d.sheets.len() > 1, Button::new("×").small());
                    if rm.on_hover_text("Remove this sheet, its regions and their frames").on_disabled_hover_text("A sprite needs at least one sheet").accessible_name(format!("Remove sheet {}", s.name)).clicked() {
                        self.edits.push("", move |d| d.remove_sheet(&id));
                    }
                });
            });
        }
        if let Some(s) = self.sel.sheet(d) {
            let id = s.id.clone();
            let name = ui.with_layout(Layout::right_to_left(Align::Center).with_main_wrap(false), |ui| {
                ui.set_max_height(26.0);
                hint(ui, &format!("{}×{} px", s.w, s.h));
                name_field(ui, Id::unique(("sheet-name", &s.id)), "Sheet name", "sheet name", &s.name, 48)
            });
            if let Some(name) = name.inner {
                self.edits.push("", move |d| {
                    if let Some(s) = d.sheets.iter_mut().find(|s| s.id == id) {
                        s.name = name.trim().to_owned();
                    }
                });
            }
            if ui.add_sized([ui.available_width(), 28.0], theme::primary("Slice into frames…")).clicked() {
                self.cmds.push(Cmd::Slice(None));
            }
            ui.horizontal_wrapped(|ui| {
                if link(ui, "Add a sheet…").clicked() {
                    self.cmds.push(Cmd::Pick(Want::Sheets(self.id)));
                }
                if link(ui, "Import Aseprite JSON…").on_hover_text("Frames, tags and timings that Aseprite exported with this sheet").clicked() {
                    self.cmds.push(Cmd::Pick(Want::Aseprite(self.id, s.id.clone())));
                }
            });
        }
    }

    fn regions(&mut self, ui: &mut Ui, sheet: &Sheet) {
        let d = self.doc;
        let here: Vec<&Region> = d.regions.iter().filter(|r| r.sheet == sheet.id).collect();
        section(ui, &format!("Regions on this sheet ({}), {} in all", here.len(), plural(self.table.count, "frame")));
        if here.is_empty() {
            hint(ui, "Slice the sheet above, or drag on it to crop a region by hand.");
        }
        let selected = self.sel.region(d);
        ui.horizontal_wrapped(|ui| {
            for (i, r) in here.iter().enumerate() {
                let name = if r.name.is_empty() { format!("region {}", i + 1) } else { r.name.clone() };
                if ui.selectable_label(selected.is_some_and(|s| s.id == r.id), format!("{name} · {}f", r.count())).clicked() {
                    self.sel.region = Some(Some(r.id.clone()));
                    self.sel.tool = crate::document::Tool::Regions;
                }
            }
        });
        let Some(r) = selected else { return };
        let id = r.id.clone();
        if let Some(name) = name_field(ui, Id::unique(("region-name", &r.id)), "Region name", "region name, e.g. walk", &r.name, 32) {
            let id = id.clone();
            self.edits.push("", move |d| d.region_mut(&id).into_iter().for_each(|r| r.name = name.trim().to_owned()));
        }
        type Set = fn(&mut Region, u32);
        let numbers: [(&str, [(&str, u32, u32, u32, Set); 2]); 4] = [
            ("x, y", [("x", r.x, 0, sheet.w - 1, |r, v| r.x = v), ("y", r.y, 0, sheet.h - 1, |r, v| r.y = v)]),
            ("tile w, h", [("width", r.w, 1, sheet.w - r.x.min(sheet.w - 1), |r, v| r.w = v), ("height", r.h, 1, sheet.h - r.y.min(sheet.h - 1), |r, v| r.h = v)]),
            ("columns, rows", [("columns", r.cols, 1, MAX_REPEAT, |r, v| r.cols = v), ("rows", r.rows, 1, MAX_REPEAT, |r, v| r.rows = v)]),
            ("padding x, y", [("padding x", r.gap_x, 0, MAX_GAP, |r, v| r.gap_x = v), ("padding y", r.gap_y, 0, MAX_GAP, |r, v| r.gap_y = v)]),
        ];
        Grid::new("region-numbers").num_columns(3).show(ui, |ui| {
            for (label, pair) in numbers {
                ui.label(label);
                for (name, v, lo, hi, set) in pair {
                    if let Some(n) = num(ui, name, v, lo..=hi) {
                        let id = id.clone();
                        self.edits.push(format!("region {id} {name}"), move |d| d.region_mut(&id).into_iter().for_each(|r| set(r, n)));
                    }
                }
                ui.end_row();
            }
            ui.label("numbered");
            for (o, label) in [(Order::Rows, "by rows"), (Order::Cols, "by columns")] {
                if ui.selectable_label(r.order == o, label).clicked() && r.order != o {
                    let id = id.clone();
                    self.edits.push("", move |d| d.region_mut(&id).into_iter().for_each(|r| r.order = o));
                }
            }
            ui.end_row();
        });
        let b = r.bounds();
        let over = b.x + b.w > sheet.w || b.y + b.h > sheet.h;
        hint(ui, &format!("{} · covers {}×{} px.{}", plural(r.count(), "frame"), b.w, b.h, if over { " Runs off the sheet: tiles that start past the edge are left out when you save." } else { "" }));
        ui.with_layout(Layout::left_to_right(Align::Center), |ui| {
            if ui.button("Open in slicer…").clicked() {
                self.cmds.push(Cmd::Slice(Some(id.clone())));
            }
            if ui.button("Remove region").clicked() {
                let id = id.clone();
                self.sel.region = Some(None);
                self.edits.push("", move |d| d.regions.retain(|r| r.id != id));
            }
        });
    }
}

/// The strip of every frame below the canvas; a click appends the frame to the
/// selected animation. Only what's on screen is drawn.
pub fn strip(ui: &mut Ui, doc: &Doc, table: &FrameTable, sel: &Selection, sheets: &mut Sheets, edits: &mut Edits) {
    const TILE: Vec2 = vec2(46.0, 58.0);
    use eframe::egui::{Align2, FontId, ScrollArea};
    ScrollArea::horizontal().id_salt("strip").auto_shrink([false, true]).show_viewport(ui, |ui, view| {
        let (whole, _) = ui.allocate_exact_size(vec2(TILE.x * table.count as f32, TILE.y), Sense::hover());
        let first = (view.min.x / TILE.x).max(0.0) as usize;
        let last = ((view.max.x / TILE.x).ceil() as usize).min(table.count);
        for n in first..last {
            let Some(f) = table.at(n) else { continue };
            let rect = Rect::from_min_size(whole.min + vec2(n as f32 * TILE.x, 0.0), TILE).shrink(2.0);
            let r = ui.interact(rect, Id::unique(("strip", n)), Sense::click()).accessible_name(format!("Frame {n}"));
            let p = ui.painter();
            p.rect_filled(rect, 4.0, theme::BG);
            p.rect_stroke(rect, 4.0, (1.0, if r.hovered() || r.has_focus() { theme::GREEN } else { theme::BORDER }), eframe::egui::StrokeKind::Inside);
            if let Some(s) = doc.sheet(&f.sheet) {
                let tex = sheets.get(ui.ctx(), s, &doc.transparent);
                thumb(ui, p, tex.as_deref(), f.rect, Rect::from_min_size(rect.min + vec2(3.0, 3.0), Vec2::splat(rect.width() - 6.0)), false);
            }
            p.text(rect.center_bottom() - vec2(0.0, 1.0), Align2::CENTER_BOTTOM, n, FontId::monospace(10.0), theme::MUTED);
            if r.clicked()
                && let Some(c) = sel.clip(doc)
            {
                crate::canvas::add_frame(table, n, c, edits);
            }
        }
    });
}
