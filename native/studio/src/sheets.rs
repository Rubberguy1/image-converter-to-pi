//! Sheet images on the GPU. Decoding and keying run on a worker thread, so a big
//! sheet or a colour being dragged in the picker never stalls the window.

use eframe::egui::{Color32, ColorImage, Context, Painter, Pos2, Rect, TextureHandle, TextureOptions, pos2};
use sprite_core::doc::Sheet;
use sprite_core::{geom, pixels};
use std::collections::HashMap;
use std::sync::Arc;
use std::sync::mpsc::{Receiver, Sender, channel};

/// One sheet with its transparency applied, cut into pieces no larger than the
/// graphics card takes (old ones stop at 2048 or 4096).
pub struct Tex {
    w: u32,
    h: u32,
    tiles: Vec<(geom::Rect, TextureHandle)>,
}

impl Tex {
    /// Draw part of the sheet. Whatever lies outside the sheet stays empty.
    pub fn paint(&self, p: &Painter, src: geom::Rect, dst: Rect, flip: bool) {
        let (sx, sy) = (dst.width() / src.w as f32, dst.height() / src.h as f32);
        let (right, bottom) = ((src.x + src.w).min(self.w), (src.y + src.h).min(self.h));
        for (t, tex) in &self.tiles {
            let (x0, y0) = (src.x.max(t.x), src.y.max(t.y));
            let (x1, y1) = (right.min(t.x + t.w), bottom.min(t.y + t.h));
            if x0 >= x1 || y0 >= y1 {
                continue;
            }
            let at = |x: u32, y: u32| {
                let dx = (x - src.x) as f32 * sx;
                pos2(if flip { dst.right() - dx } else { dst.left() + dx }, dst.top() + (y - src.y) as f32 * sy)
            };
            let uv = |x: u32, y: u32| pos2((x - t.x) as f32 / t.w as f32, (y - t.y) as f32 / t.h as f32);
            let (a, b, mut ua, mut ub) = (at(x0, y0), at(x1, y1), uv(x0, y0), uv(x1, y1));
            if flip {
                std::mem::swap(&mut ua.x, &mut ub.x);
            }
            p.image(tex.id(), Rect::from_two_pos(a, b), Rect { min: ua, max: ub }, Color32::WHITE);
        }
    }
}

struct Entry {
    bytes: Arc<[u8]>,
    image: Option<Arc<image::RgbaImage>>,
    /// The picture on show and the rule it was made with.
    tex: Option<(String, Arc<Tex>)>,
    busy: bool,
    error: Option<String>,
}

type Done = Result<(Arc<image::RgbaImage>, Vec<(geom::Rect, ColorImage)>), String>;

pub struct Sheets {
    map: HashMap<usize, Entry>,
    tx: Sender<(usize, String, Done)>,
    rx: Receiver<(usize, String, Done)>,
}

impl Default for Sheets {
    fn default() -> Self {
        let (tx, rx) = channel();
        Sheets { map: HashMap::new(), tx, rx }
    }
}

fn key(bytes: &Arc<[u8]>) -> usize {
    bytes.as_ptr() as usize // unique while the entry holds it
}

impl Sheets {
    /// Take finished work, and forget sheets nothing refers to any more (no open
    /// sprite and no undo step). Call once per frame.
    pub fn update(&mut self, ctx: &Context) {
        for (k, rule, done) in self.rx.try_iter() {
            let Some(e) = self.map.get_mut(&k) else { continue };
            e.busy = false;
            match done {
                Err(m) => e.error = Some(m),
                Ok((image, tiles)) => {
                    let (w, h) = image.dimensions();
                    let load = |(r, c): (geom::Rect, ColorImage)| (r, ctx.load_texture("sheet", c, TextureOptions::NEAREST));
                    e.tex = Some((rule, Arc::new(Tex { w, h, tiles: tiles.into_iter().map(load).collect() })));
                    e.image = Some(image);
                }
            }
        }
        self.map.retain(|_, e| e.busy || Arc::strong_count(&e.bytes) > 1);
    }

    /// The sheet's texture, or `None` while it is still loading. After a change of
    /// rule the previous picture stays up until the new one is ready.
    pub fn get(&mut self, ctx: &Context, sheet: &Sheet, rule: &str) -> Option<Arc<Tex>> {
        let k = key(&sheet.bytes);
        let e = self.map.entry(k).or_insert_with(|| Entry {
            bytes: sheet.bytes.clone(),
            image: None,
            tex: None,
            busy: false,
            error: None,
        });
        if !e.busy && e.error.is_none() && e.tex.as_ref().is_none_or(|t| t.0 != rule) {
            e.busy = true;
            let (bytes, image, rule) = (e.bytes.clone(), e.image.clone(), rule.to_owned());
            let (tx, ctx) = (self.tx.clone(), ctx.clone());
            let side = ctx.input(|i| i.max_texture_side).min(8192) as u32;
            std::thread::spawn(move || {
                let done = image.map_or_else(|| pixels::decode(&bytes).map(Arc::new), Ok).map(|im| {
                    let tiles = cut(&im, &rule, side);
                    (im, tiles)
                });
                let _ = tx.send((k, rule, done));
                ctx.request_repaint();
            });
        }
        e.tex.as_ref().map(|t| t.1.clone())
    }

    pub fn error(&self, sheet: &Sheet) -> Option<&str> {
        self.map.get(&key(&sheet.bytes))?.error.as_deref()
    }
}

fn cut(im: &image::RgbaImage, rule: &str, side: u32) -> Vec<(geom::Rect, ColorImage)> {
    let mut im = im.clone();
    pixels::key(&mut im, rule);
    let (w, h) = im.dimensions();
    let mut tiles = vec![];
    for y in (0..h).step_by(side as usize) {
        for x in (0..w).step_by(side as usize) {
            let r = geom::Rect { x, y, w: side.min(w - x), h: side.min(h - y) };
            let size = [r.w as usize, r.h as usize];
            let c = if (r.w, r.h) == (w, h) {
                ColorImage::from_rgba_unmultiplied(size, &im)
            } else {
                ColorImage::from_rgba_unmultiplied(size, &image::imageops::crop_imm(&im, r.x, r.y, r.w, r.h).to_image())
            };
            tiles.push((r, c));
        }
    }
    tiles
}

/// The checkerboard that stands for "transparent", inside `r` and the clip area.
pub fn checker(p: &Painter, r: Rect, cell: f32) {
    let r = r.intersect(p.clip_rect());
    if !r.is_positive() {
        return;
    }
    p.rect_filled(r, 0.0, crate::theme::PANEL);
    let mut mesh = eframe::egui::Mesh::default();
    let (cols, rows) = ((r.width() / cell).ceil() as i32, (r.height() / cell).ceil() as i32);
    for y in 0..rows {
        for x in (y % 2..cols).step_by(2) {
            let min = r.min + eframe::egui::vec2(x as f32, y as f32) * cell;
            let max: Pos2 = (min + eframe::egui::Vec2::splat(cell)).min(r.max);
            mesh.add_colored_rect(Rect { min, max }, crate::theme::PANEL_2);
        }
    }
    p.add(mesh);
}
