//! Small controls used all over the window.

use crate::sheets::Tex;
use crate::view::snap;
use eframe::egui::{DragValue, Id, Key, Painter, Rect, Response, TextEdit, Ui, Vec2};
use sprite_core::geom;
use std::ops::RangeInclusive;

/// A text field that commits on Enter or when left, and reverts on Escape.
pub fn name_field(ui: &mut Ui, id: Id, label: &str, hint: &str, value: &str, max: usize) -> Option<String> {
    let mut text = ui.data(|d| d.get_temp::<String>(id)).unwrap_or_else(|| value.to_owned());
    let r = ui.add(TextEdit::singleline(&mut text).id(id).char_limit(max).hint_text(hint.to_owned()).desired_width(ui.available_width()));
    let r = r.accessible_name(label);
    if r.has_focus() {
        ui.data_mut(|d| d.insert_temp(id, text));
        return None;
    }
    ui.data_mut(|d| d.remove::<String>(id));
    (r.lost_focus() && text != value && !ui.input(|i| i.key_pressed(Key::Escape))).then_some(text)
}

/// A whole number: drag it, or click to type. Typing counts once it's finished.
pub fn num(ui: &mut Ui, label: &str, value: u32, range: RangeInclusive<u32>) -> Option<u32> {
    let mut v = value;
    let r = ui.add(DragValue::new(&mut v).range(range).speed(0.15).update_while_editing(false).clamp_existing_to_range(false));
    r.on_hover_text(label).accessible_name(label);
    (v != value).then_some(v)
}

pub fn link(ui: &mut Ui, text: &str) -> Response {
    ui.link(eframe::egui::RichText::new(text).size(12.5))
}

pub fn hint(ui: &mut Ui, text: &str) {
    ui.small(eframe::egui::RichText::new(text).color(crate::theme::MUTED));
}

pub fn section(ui: &mut Ui, title: &str) {
    ui.add_space(6.0);
    ui.separator();
    ui.strong(title);
}

/// Whole-number scale that fits `w`×`h` into a square (a fraction if it must shrink).
pub fn fit(size: f32, w: u32, h: u32) -> f32 {
    let k = (size / w as f32).min(size / h as f32);
    if k >= 1.0 { k.floor() } else { k }
}

/// Draw one frame centred in a square.
pub fn thumb(ui: &Ui, p: &Painter, tex: Option<&Tex>, src: geom::Rect, dst: Rect, flip: bool) {
    let Some(tex) = tex else { return };
    let k = fit(dst.width().min(dst.height()), src.w, src.h);
    let r = Rect::from_center_size(dst.center(), Vec2::new(src.w as f32, src.h as f32) * k);
    tex.paint(p, src, snap(ui, r), flip);
}

pub fn plural(n: usize, one: &str) -> String {
    if n == 1 { format!("1 {one}") } else { format!("{n} {one}s") }
}

/// A dialog with room around its contents.
pub fn modal(ui_ctx: &eframe::egui::Context, name: &'static str) -> eframe::egui::Modal {
    let frame = eframe::egui::Frame::popup(&ui_ctx.global_style()).inner_margin(16.0);
    eframe::egui::Modal::new(Id::unique(name)).frame(frame)
}
