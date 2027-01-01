//! The "Signal Board" look shared with the web app (DESIGN.md).

use eframe::egui::{self, Color32, CornerRadius, Margin, Stroke, TextStyle, vec2};

pub const BG: Color32 = Color32::from_rgb(0x0b, 0x0d, 0x13);
pub const PANEL: Color32 = Color32::from_rgb(0x14, 0x18, 0x24);
pub const PANEL_2: Color32 = Color32::from_rgb(0x1e, 0x24, 0x32);
pub const BORDER: Color32 = Color32::from_rgb(0x2b, 0x32, 0x42);
pub const TEXT: Color32 = Color32::from_rgb(0xf3, 0xef, 0xe4);
pub const MUTED: Color32 = Color32::from_rgb(0x8b, 0x93, 0xa6);
pub const ACCENT: Color32 = Color32::from_rgb(0xff, 0xb6, 0x2e);
pub const ON_ACCENT: Color32 = Color32::from_rgb(0x17, 0x13, 0x0a);
pub const GREEN: Color32 = Color32::from_rgb(0x33, 0xd6, 0xa6);
pub const DANGER: Color32 = Color32::from_rgb(0xff, 0x5d, 0x5d);

pub fn apply(ctx: &egui::Context) {
    ctx.set_theme(egui::Theme::Dark);
    ctx.style_mut_of(egui::Theme::Dark, |s| {
        s.spacing.item_spacing = vec2(8.0, 6.0);
        s.spacing.button_padding = vec2(9.0, 4.0);
        s.spacing.interact_size.y = 24.0;
        s.spacing.window_margin = Margin::same(16);
        for (style, size) in [(TextStyle::Body, 14.0), (TextStyle::Button, 14.0), (TextStyle::Small, 11.5), (TextStyle::Heading, 18.0), (TextStyle::Monospace, 13.0)] {
            if let Some(f) = s.text_styles.get_mut(&style) {
                f.size = size;
            }
        }
        let v = &mut s.visuals;
        v.panel_fill = PANEL;
        v.window_fill = PANEL;
        v.window_stroke = Stroke::new(1.0, BORDER);
        v.extreme_bg_color = BG;
        v.faint_bg_color = PANEL_2;
        v.hyperlink_color = ACCENT;
        v.warn_fg_color = ACCENT;
        v.error_fg_color = DANGER;
        v.weak_text_color = Some(MUTED);
        v.selection.bg_fill = ACCENT.gamma_multiply(0.35);
        v.selection.stroke = Stroke::new(1.0, ACCENT);
        let w = &mut v.widgets;
        for (state, fill, line, text) in [
            (&mut w.noninteractive, PANEL, BORDER, TEXT),
            (&mut w.inactive, PANEL_2, BORDER, TEXT),
            (&mut w.hovered, PANEL_2, ACCENT, TEXT),
            (&mut w.active, BORDER, ACCENT, TEXT),
            (&mut w.open, PANEL_2, ACCENT, TEXT),
        ] {
            state.bg_fill = BORDER; // slider rails and check boxes
            state.weak_bg_fill = fill;
            state.bg_stroke = Stroke::new(1.0, line);
            state.fg_stroke = Stroke::new(1.0, text);
            state.corner_radius = CornerRadius::same(6);
            state.expansion = 0.0;
        }
    });
}

/// The one button that matters most here.
pub fn primary(text: &str) -> egui::Button<'_> {
    egui::Button::new(egui::RichText::new(text).color(ON_ACCENT).strong()).fill(ACCENT)
}
