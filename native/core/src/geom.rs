//! Regions: a crop on a sheet repeated into a grid of frames.

use crate::{MAX_GAP, MAX_REPEAT};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub struct Rect {
    pub x: u32,
    pub y: u32,
    pub w: u32,
    pub h: u32,
}

/// How a region's tiles are numbered.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Order {
    /// Left to right, then down.
    #[default]
    Rows,
    /// Top to bottom, then right.
    Cols,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Region {
    pub id: Arc<str>,
    pub sheet: Arc<str>,
    pub name: String,
    pub x: u32,
    pub y: u32,
    pub w: u32,
    pub h: u32,
    pub cols: u32,
    pub rows: u32,
    pub gap_x: u32,
    pub gap_y: u32,
    pub order: Order,
}

impl Region {
    pub fn new(sheet: &Arc<str>, r: Rect) -> Self {
        Region {
            id: crate::new_id().into(),
            sheet: sheet.clone(),
            name: String::new(),
            x: r.x,
            y: r.y,
            w: r.w.max(1),
            h: r.h.max(1),
            cols: 1,
            rows: 1,
            gap_x: 0,
            gap_y: 0,
            order: Order::Rows,
        }
    }

    pub fn count(&self) -> usize {
        self.cols as usize * self.rows as usize
    }

    /// The tile in this column and row.
    pub fn cell(&self, col: u32, row: u32) -> Rect {
        Rect { x: self.x + col * (self.w + self.gap_x), y: self.y + row * (self.h + self.gap_y), w: self.w, h: self.h }
    }

    /// Which frame of the region a tile is.
    pub fn number(&self, col: u32, row: u32) -> usize {
        match self.order {
            Order::Rows => row as usize * self.cols as usize + col as usize,
            Order::Cols => col as usize * self.rows as usize + row as usize,
        }
    }

    /// The column and row of the i-th frame.
    pub fn col_row(&self, i: usize) -> (u32, u32) {
        let (c, r) = (self.cols as usize, self.rows as usize);
        match self.order {
            Order::Rows => ((i % c) as u32, (i / c) as u32),
            Order::Cols => ((i / r) as u32, (i % r) as u32),
        }
    }

    /// The rectangle around every tile.
    pub fn bounds(&self) -> Rect {
        let last = self.cell(self.cols - 1, self.rows - 1);
        Rect { x: self.x, y: self.y, w: last.x + last.w - self.x, h: last.y + last.h - self.y }
    }

    /// The tile under a sheet pixel; `None` in the padding or outside.
    pub fn tile_at(&self, x: f32, y: f32) -> Option<(u32, u32)> {
        let (dx, dy) = (x - self.x as f32, y - self.y as f32);
        if dx < 0.0 || dy < 0.0 {
            return None;
        }
        let (col, row) = ((dx / (self.w + self.gap_x) as f32) as u32, (dy / (self.h + self.gap_y) as f32) as u32);
        let c = self.cell(col.min(MAX_REPEAT), row.min(MAX_REPEAT));
        (col < self.cols && row < self.rows && x < (c.x + c.w) as f32 && y < (c.y + c.h) as f32).then_some((col, row))
    }

    /// This region kept on its sheet: the first tile lies on it and every repeat
    /// starts on it. (A tile may still hang over the edge.)
    pub fn fitted(&self, sheet_w: u32, sheet_h: u32) -> Region {
        let (x, y) = (self.x.min(sheet_w - 1), self.y.min(sheet_h - 1));
        let (w, h) = (self.w.clamp(1, sheet_w - x), self.h.clamp(1, sheet_h - y));
        let (gap_x, gap_y) = (self.gap_x.min(MAX_GAP), self.gap_y.min(MAX_GAP));
        let most = |total: u32, start: u32, step: u32| ((total - start - 1) / step + 1).min(MAX_REPEAT);
        Region {
            x,
            y,
            w,
            h,
            gap_x,
            gap_y,
            cols: self.cols.clamp(1, most(sheet_w, x, w + gap_x)),
            rows: self.rows.clamp(1, most(sheet_h, y, h + gap_y)),
            ..self.clone()
        }
    }
}

/// How many whole tiles fit from `start` to the edge of the sheet.
pub fn fit_count(start: u32, tile: u32, gap: u32, total: u32) -> u32 {
    ((total.saturating_sub(start) + gap) / (tile + gap).max(1)).clamp(1, MAX_REPEAT)
}

/// A first guess for a fresh sheet: a strip of squares, else the largest common
/// square size that tiles it, else one frame.
pub fn guess_grid(w: u32, h: u32) -> (u32, u32) {
    let strip = |long: u32, short: u32| long.is_multiple_of(short) && (2..=64).contains(&(long / short));
    if strip(w, h) {
        return (h, h);
    }
    if strip(h, w) {
        return (w, w);
    }
    [128, 96, 64, 48, 32, 24, 16, 8]
        .into_iter()
        .find(|s| w.is_multiple_of(*s) && h.is_multiple_of(*s) && (w / s) * (h / s) > 1)
        .map_or((w, h), |s| (s, s))
}

pub const ANCHORS: [&str; 7] =
    ["top-left", "top-center", "top-right", "center", "bottom-left", "bottom-center", "bottom-right"];

/// Where a frame sits inside the widget box (the largest frame).
pub fn anchor_offset(anchor: &str, bw: u32, bh: u32, fw: u32, fh: u32) -> (i32, i32) {
    let (dx, dy) = (bw as i32 - fw as i32, bh as i32 - fh as i32);
    let ox = if anchor.ends_with("left") {
        0
    } else if anchor.ends_with("right") {
        dx
    } else {
        dx.div_euclid(2)
    };
    let oy = if anchor.starts_with("top") {
        0
    } else if anchor.starts_with("bottom") {
        dy
    } else {
        dy.div_euclid(2)
    };
    (ox, oy)
}
