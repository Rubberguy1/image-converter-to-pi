//! Import an Aseprite "Export Sprite Sheet → JSON Data" file: frame rectangles
//! become regions, frame tags become animations with their own frame durations.
//! Mirrors `frontend/src/components/studio/aseprite.js`.

use crate::doc::{Clip, Doc, FrameTable, Step};
use crate::geom::{Order, Rect, Region};
use crate::{MAX_FRAME_MS, MAX_REPEAT, clean_clip_name, new_id};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Arc;

pub struct Import {
    /// Without ids, sheet or name.
    pub regions: Vec<Region>,
    pub clips: Vec<ImportClip>,
    /// The sheet size the file describes.
    pub size: Option<(u32, u32)>,
    pub trimmed: bool,
}

#[derive(Debug, PartialEq)]
pub struct ImportClip {
    pub name: String,
    /// Frame numbers within the import.
    pub frames: Vec<usize>,
    pub fps: f64,
    pub durations: Vec<u32>,
}

fn int(v: &Value) -> i64 {
    v.as_f64().or_else(|| v.as_str()?.trim().parse().ok()).map_or(0, |f| f.round() as i64)
}

pub fn parse(json: &Value) -> Result<Import, String> {
    let list: Vec<&Value> = match &json["frames"] {
        Value::Array(a) => a.iter().collect(),
        Value::Object(o) => o.values().collect(),
        _ => vec![],
    };
    if list.is_empty() || !list.iter().all(|f| f["frame"].is_object()) {
        return Err("not an Aseprite sprite sheet JSON (no frames in it)".into());
    }
    if list.iter().any(|f| f["rotated"] == true) {
        return Err("rotated frames aren't supported — export without rotation".into());
    }

    // Exports can merge duplicate frames: several frames, one rectangle.
    let mut rects: Vec<Rect> = vec![];
    let mut seen = HashMap::new();
    let rect_of: Vec<usize> = list
        .iter()
        .map(|f| {
            let v = |k: &str, lo: i64| int(&f["frame"][k]).clamp(lo, 1 << 20) as u32;
            let r = Rect { x: v("x", 0), y: v("y", 0), w: v("w", 1), h: v("h", 1) };
            *seen.entry(r).or_insert_with(|| {
                rects.push(r);
                rects.len() - 1
            })
        })
        .collect();
    let ms: Vec<u32> = list
        .iter()
        .map(|f| match int(&f["duration"]) {
            0 => 100,
            d => d.clamp(1, i64::from(MAX_FRAME_MS)) as u32,
        })
        .collect();

    let whole = serde_json::json!([{"name": "idle", "from": 0, "to": list.len() - 1}]);
    let tags = json["meta"]["frameTags"].as_array().filter(|t| !t.is_empty()).or(whole.as_array());
    let mut clips: Vec<ImportClip> = vec![];
    for tag in tags.into_iter().flatten() {
        let (from, to) = (int(&tag["from"]).max(0) as usize, int(&tag["to"]).min(list.len() as i64 - 1));
        if to < from as i64 {
            continue;
        }
        let mut order: Vec<usize> = (from..=to as usize).collect();
        let dir = tag["direction"].as_str().unwrap_or("forward");
        if matches!(dir, "reverse" | "pingpong_reverse") {
            order.reverse();
        }
        if dir.starts_with("pingpong") && order.len() > 2 {
            let back: Vec<_> = order[1..order.len() - 1].iter().rev().copied().collect();
            order.extend(back);
        }
        let words: Vec<_> = tag["name"].as_str().unwrap_or("").split_whitespace().collect();
        let mut base: String = clean_clip_name(&words.join("_")).chars().take(28).collect();
        if base.is_empty() {
            base = "clip".into();
        }
        let mut name = base.clone();
        let mut n = 2;
        while clips.iter().any(|c| c.name == name) {
            name = format!("{base}-{n}");
            n += 1;
        }
        let (fps, durations) = speed(&order.iter().map(|i| ms[*i]).collect::<Vec<_>>());
        clips.push(ImportClip { name, frames: order.iter().map(|i| rect_of[*i]).collect(), fps, durations });
    }
    let size = &json["meta"]["size"];
    let size = (int(&size["w"]), int(&size["h"]));
    Ok(Import {
        regions: group(&rects),
        clips,
        size: (size.0 > 0 && size.1 > 0).then_some((size.0 as u32, size.1 as u32)),
        trimmed: list.iter().any(|f| f["trimmed"] == true),
    })
}

/// The most common duration becomes the animation's fps; only the exceptions are
/// kept as durations.
fn speed(ms: &[u32]) -> (f64, Vec<u32>) {
    let mut tally: Vec<(u32, usize)> = vec![];
    for d in ms {
        match tally.iter_mut().find(|t| t.0 == *d) {
            Some(t) => t.1 += 1,
            None => tally.push((*d, 1)),
        }
    }
    // The first of equals, as in the JS.
    let usual = tally.iter().rev().max_by_key(|t| t.1).map_or(100, |t| t.0);
    let fps = (1000.0 / f64::from(usual)).clamp(0.5, 60.0);
    let exact = (1000.0 / fps - f64::from(usual)).abs() < 1e-9; // else: outside the fps range
    let durations: Vec<u32> = ms.iter().map(|d| if exact && *d == usual { 0 } else { *d }).collect();
    let any = durations.iter().any(|d| *d > 0);
    (fps, if any { durations } else { vec![] })
}

/// Fold runs of equal, evenly spaced rectangles into repeated regions: across
/// first (columns), then equal rows below each other. Order is preserved, so the
/// n-th rectangle is the n-th frame.
fn group(rects: &[Rect]) -> Vec<Region> {
    let blank: Arc<str> = "".into();
    let mut out: Vec<Region> = vec![];
    let mut i = 0;
    while i < rects.len() {
        let a = rects[i];
        let mut r = Region { id: blank.clone(), order: Order::Rows, ..Region::new(&blank, a) };
        let mut step = 0;
        while let Some(b) = rects.get(i + r.cols as usize) {
            let dx = b.x.wrapping_sub(rects[i + r.cols as usize - 1].x);
            let left = b.x < rects[i + r.cols as usize - 1].x;
            if left || r.cols >= MAX_REPEAT || (b.y, b.w, b.h) != (a.y, a.w, a.h) || dx < a.w || (step > 0 && dx != step) {
                break;
            }
            step = dx;
            r.gap_x = dx - a.w;
            r.cols += 1;
        }
        i += r.cols as usize;
        if let Some(p) = out.last_mut()
            && (p.x, p.w, p.h, p.cols, p.gap_x) == (r.x, r.w, r.h, r.cols, r.gap_x)
            && p.rows < MAX_REPEAT
        {
            let last = p.cell(0, p.rows - 1).y;
            if r.y >= last + p.h && (p.rows == 1 || r.y - last == p.h + p.gap_y) {
                p.gap_y = r.y - last - p.h;
                p.rows += 1;
                continue;
            }
        }
        out.push(r);
    }
    out
}

impl Doc {
    /// Put an import onto one sheet: replaces that sheet's regions and same-named
    /// animations, and removes animations left with no frames. Returns the uid of
    /// the first imported animation.
    pub fn apply_aseprite(&mut self, sheet: &Arc<str>, import: &Import) -> Option<u64> {
        let made: Vec<Region> = import
            .regions
            .iter()
            .map(|r| Region { id: new_id().into(), sheet: sheet.clone(), ..r.clone() })
            .collect();
        let own = FrameTable::new(&made);
        self.regions.retain(|r| r.sheet != *sheet);
        self.regions.extend(made);
        let table = self.table();
        self.clips.retain(|c| {
            !import.clips.iter().any(|i| i.name == c.name)
                && (c.steps.is_empty() || c.steps.iter().any(|s| table.index_of(s).is_some()))
        });
        let mut first = None;
        for c in &import.clips {
            let step = |(i, f): (usize, &usize)| {
                Some(Step { ms: c.durations.get(i).copied().unwrap_or(0), ..own.at(*f)?.step() })
            };
            let steps = Arc::new(c.frames.iter().enumerate().filter_map(step).collect());
            let clip = Clip { steps, fps: c.fps, ..Clip::new(c.name.clone()) };
            first = first.or(Some(clip.uid));
            self.clips.push(clip);
        }
        if !self.clips.iter().any(|c| c.name == self.idle_clip) {
            let idle = self.clips.iter().find(|c| c.name == "idle").or(self.clips.first());
            self.idle_clip = idle.map_or("idle".into(), |c| c.name.clone());
        }
        first
    }
}
