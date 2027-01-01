//! Speech bubbles: where they go, their shape, and the text being typed into them.

use serde::Deserialize;

use super::{
    image::{Image, Rgb},
    python::round,
    text::Font,
};

const PAD: i32 = 2;
const TAIL: i32 = 3;
const NARROWEST: i32 = 14;
const BIGGEST: i32 = 4096;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Side {
    Auto,
    Left,
    Right,
    Above,
    Below,
    /// Across the top of the panel. Only chosen when nothing else fits.
    #[serde(skip)]
    Top,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Edge {
    Auto,
    Left,
    Right,
    Top,
    Bottom,
    None,
}

/// How a character's bubbles look.
#[derive(Clone, Debug, Deserialize)]
pub struct Style {
    pub font: String,
    pub scale: i32,
    pub side: Side,
    pub dark: bool,
    /// Put there by hand: x and y from the character, width, height.
    #[serde(rename = "box")]
    pub place: Option<[i32; 4]>,
    pub radius: i32,
    pub tail: Edge,
    /// Where along that edge, 0 to 1. None: towards the character.
    pub tail_at: Option<f64>,
    /// Characters typed per second.
    pub cps: f64,
    /// Seconds it stays after the last one.
    pub hold: f64,
}

#[derive(Clone, Copy, Debug)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

/// How many characters there are to type: line breaks don't count.
pub fn characters(text: &str) -> usize {
    text.chars().filter(|&c| c != '\n').count()
}

fn pick_side(style: &Style, who: Rect, (width, height): (i32, i32), line: i32) -> Side {
    if style.side != Side::Auto {
        return style.side;
    }
    let (right, left) = (width - (who.x + who.w) - TAIL, who.x - TAIL);
    let (beside, beside_width) = if right >= left {
        (Side::Right, right)
    } else {
        (Side::Left, left)
    };
    let (above, below) = (who.y - TAIL, height - (who.y + who.h) - TAIL);
    if beside_width >= (NARROWEST + 2 * PAD).max(round(f64::from(width) * 0.55)) {
        beside
    } else if above.max(below) >= line + 2 * PAD + 2 {
        if above >= below {
            Side::Above
        } else {
            Side::Below
        }
    } else if beside_width >= NARROWEST + 2 * PAD {
        beside
    } else {
        Side::Top
    }
}

/// Which side of the character a bubble placed by hand is on.
fn side_of(bubble: Rect, who: Rect) -> Side {
    let middle = |at: i32, size: i32| f64::from(at) + f64::from(size) / 2.0;
    if middle(who.y, who.h) >= f64::from(bubble.y + bubble.h) {
        Side::Above
    } else if middle(who.y, who.h) < f64::from(bubble.y) {
        Side::Below
    } else if middle(who.x, who.w) < f64::from(bubble.x) {
        Side::Right
    } else {
        Side::Left
    }
}

/// The lines with only the first `typed` characters, up to the one being typed.
fn typed(mut lines: Vec<String>, mut left: usize) -> Vec<String> {
    for i in 0..lines.len() {
        let length = lines[i].chars().count();
        if left > length {
            left -= length;
            continue;
        }
        let end = lines[i].char_indices().nth(left).map(|(at, _)| at);
        if let Some(end) = end {
            lines[i].truncate(end);
        }
        lines.truncate(i + 1);
        break;
    }
    lines
}

/// Draws the bubble of the character at `who`, with `reveal` characters typed so far.
pub fn draw(on: &mut Image, text: &str, who: Rect, style: &Style, font: &Font, reveal: usize) {
    if text.is_empty() {
        return;
    }
    let (fill, border, ink): (Rgb, Rgb, Rgb) = if style.dark {
        ([0; 3], [255; 3], [255; 3])
    } else {
        ([255; 3], [255; 3], [0; 3])
    };
    let (width, height, scale) = (on.width, on.height, style.scale.clamp(1, 64));
    let (line, glyph) = ((font.height + 1) * scale, font.height * scale);

    let (bubble, side, lines, most_lines);
    if let Some([dx, dy, w, h]) = style.place {
        bubble = Rect {
            x: who.x + dx,
            y: who.y + dy,
            w,
            h,
        };
        if w < 2 * PAD + 6 || h < glyph + 2 * PAD + 2 || w.max(h) > BIGGEST {
            return;
        }
        side = side_of(bubble, who);
        lines = font.wrap(text, scale, w - 2 * PAD - 2);
        most_lines = ((h - 2 * PAD - 2 + scale) / line).max(1);
    } else {
        side = pick_side(style, who, (width, height), line);
        // Where it may go.
        let (right, bottom) = (who.x + who.w, who.y + who.h);
        let area = match side {
            Side::Right => Rect {
                x: right + TAIL,
                y: 0,
                w: width - right - TAIL,
                h: height,
            },
            Side::Left => Rect {
                x: 0,
                y: 0,
                w: who.x - TAIL,
                h: height,
            },
            Side::Above => Rect {
                x: 0,
                y: 0,
                w: width,
                h: who.y - TAIL,
            },
            Side::Below => Rect {
                x: 0,
                y: bottom + TAIL,
                w: width,
                h: height - bottom - TAIL,
            },
            Side::Top | Side::Auto => Rect {
                x: 0,
                y: 0,
                w: width,
                h: height,
            },
        };
        let room = area.w - 2 * PAD - 2;
        if room < 4 || area.h < glyph + 2 * PAD + 2 {
            return;
        }
        lines = font.wrap(text, scale, room);
        // At most about 60% of the panel tall; longer text scrolls. Sized for all of
        // it, so that it doesn't grow while typing.
        let tallest = round(f64::from(height) * 0.6 / f64::from(line)).max(1);
        most_lines = ((area.h - 2 * PAD - 2) / line).min(tallest).max(1);
        let n = (lines.len() as i32).min(most_lines);
        let widest = lines.iter().map(|l| font.width(l, scale)).max();
        let w = area.w.min(widest.unwrap_or(0) + 2 * PAD + 2);
        let h = area.h.min(n * line - scale + 2 * PAD + 2);
        let (centred, beside) = (who.x + who.w / 2 - w / 2, who.y + who.h / 3 - h / 2);
        let (x, y) = match side {
            Side::Right => (area.x, beside),
            Side::Left => (area.x + area.w - w, beside),
            Side::Above => (centred, area.y + area.h - h),
            Side::Below => (centred, area.y),
            Side::Top | Side::Auto => (0, 0),
        };
        bubble = Rect {
            x: x.min(area.x + area.w - w).max(area.x),
            y: y.min(area.y + area.h - h).max(area.y),
            w,
            h,
        };
    }

    // Once full, the oldest line scrolls off the top.
    let lines = typed(lines, reveal);
    let shown = &lines[lines.len().saturating_sub(most_lines as usize)..];

    let radius = style.radius.min((bubble.w.min(bubble.h) - 1) / 2).max(0);
    let shape = Rounded::new(bubble, radius);
    for y in bubble.y..bubble.y + bubble.h {
        for x in bubble.x..bubble.x + bubble.w {
            if shape.contains(x, y) {
                let edge = [(-1, 0), (1, 0), (0, -1), (0, 1)]
                    .iter()
                    .any(|(dx, dy)| !shape.contains(x + dx, y + dy));
                on.set(x, y, if edge { border } else { fill });
            }
        }
    }
    draw_tail(on, bubble, side, who, radius, style, border, fill);

    let inside = Rounded::new(
        Rect {
            x: bubble.x + 1,
            y: bubble.y + 1,
            w: bubble.w - 2,
            h: bubble.h - 2,
        },
        if radius > 1 { radius - 1 } else { 0 },
    );
    for y in bubble.y + 1..bubble.y + bubble.h - 1 {
        for x in bubble.x + 1..bubble.x + bubble.w - 1 {
            if inside.contains(x, y) {
                on.set(x, y, fill);
            }
        }
    }
    for (i, text) in shown.iter().enumerate() {
        let at = (bubble.x + 1 + PAD, bubble.y + 1 + PAD + i as i32 * line);
        font.draw(on, at, text, ink, scale, |x, y| inside.contains(x, y));
    }
}

/// The little triangle that points at whoever is speaking.
#[allow(clippy::too_many_arguments)]
fn draw_tail(
    on: &mut Image,
    bubble: Rect,
    side: Side,
    who: Rect,
    radius: i32,
    style: &Style,
    border: Rgb,
    fill: Rgb,
) {
    let edge = match (style.tail, side) {
        (Edge::Auto, Side::Right) => Edge::Left,
        (Edge::Auto, Side::Left) => Edge::Right,
        (Edge::Auto, Side::Below) => Edge::Top,
        (Edge::Auto, _) => Edge::Bottom,
        (edge, _) => edge,
    };
    let (right, bottom) = (bubble.x + bubble.w - 1, bubble.y + bubble.h - 1);
    let sideways = matches!(edge, Edge::Left | Edge::Right);
    let (from, to, towards) = if sideways {
        (bubble.y, bottom, who.y + who.h.div_euclid(2))
    } else {
        (bubble.x, right, who.x + who.w.div_euclid(2))
    };
    // Not on the rounded corners.
    let (from, to) = (from + radius + 1, to - radius - 1);
    if to < from || edge == Edge::None {
        return;
    }
    let along = style.tail_at.map_or(towards, |at| {
        round(f64::from(from) + f64::from(to - from) * at)
    });
    let along = along.clamp(from, to);
    // How far each row away from the edge reaches to both sides. Not the same lying and
    // standing: that's how Pillow fills triangles.
    let (start, outwards) = match edge {
        Edge::Left => (bubble.x, -1),
        Edge::Right => (right, 1),
        Edge::Top => (bubble.y, -1),
        _ => (bottom, 1),
    };
    let reach = if sideways { [1, 0, 0, 0] } else { [1, 1, 0, 0] };
    for (away, reach) in (0..=TAIL).zip(reach) {
        for offset in -reach..=reach {
            let (a, b) = (start + outwards * away, along + offset);
            let (x, y) = if sideways { (a, b) } else { (b, a) };
            on.set(x, y, if away == 0 { fill } else { border });
        }
    }
}

/// A rectangle with round corners, the way Pillow rounds them.
struct Rounded {
    rect: Rect,
    /// How many pixels are missing at both ends of each row.
    insets: Vec<i32>,
}

impl Rounded {
    fn new(rect: Rect, radius: i32) -> Self {
        let mut insets = vec![0; rect.h.max(0) as usize];
        if radius > 0 {
            // When corners meet, Pillow makes them as wide as the whole side: a circle, or
            // an ellipse if they meet both ways.
            let mut size = radius * 2;
            let meet_across = size >= rect.w - 2;
            if meet_across {
                size = rect.w - 1;
            }
            let meet_down = size >= rect.h - 2;
            if meet_down {
                size = rect.h - 1;
            }
            let (w, h) = if meet_across && meet_down {
                (rect.w - 1, rect.h - 1)
            } else {
                (size, size)
            };
            let mut last = None;
            for (x, y) in quarter(w.into(), h.into()) {
                // The first step in a row is its widest.
                if last.replace(y) != Some(y) {
                    let row = ((i64::from(h) - y) / 2) as usize;
                    let inset = ((i64::from(w) - x) / 2) as i32;
                    let end = insets.len() - 1;
                    insets[row.min(end)] = inset;
                    insets[end - row.min(end)] = inset;
                }
            }
        }
        Self { rect, insets }
    }

    fn contains(&self, x: i32, y: i32) -> bool {
        let (x, y) = (x - self.rect.x, y - self.rect.y);
        y >= 0
            && y < self.rect.h
            && (self.insets[y as usize]..self.rect.w - self.insets[y as usize]).contains(&x)
    }
}

/// Walks a quarter of an ellipse of `a` × `b`, from the side to the top, always to the
/// neighbour closest to the true curve. Everything is doubled, so halves are whole.
fn quarter(a: i64, b: i64) -> Vec<(i64, i64)> {
    let off = |x: i64, y: i64| (a * a * y * y + b * b * x * x - a * a * b * b).abs();
    let (mut x, mut y) = (a, b % 2);
    let mut path = vec![(x, y)];
    while (x, y) != (a % 2, b) {
        let mut next = (x, y + 2);
        if x > 1 {
            for other in [(x - 2, y + 2), (x - 2, y)] {
                if off(next.0, next.1) > off(other.0, other.1) {
                    next = other;
                }
            }
        }
        (x, y) = next;
        path.push(next);
    }
    path
}
