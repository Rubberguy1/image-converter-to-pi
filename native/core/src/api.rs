//! The backend's JSON for a sprite, and converting to and from [`Doc`]. Also the
//! format inside project files.

use crate::doc::{Clip, Doc, FrameTable, Sheet};
use crate::geom::{ANCHORS, Order, Region};
use crate::{MAX_FRAME_MS, MAX_GAP, MAX_REPEAT, MAX_SHEET_SIDE, clean_clip_name, new_id, short};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::HashSet;
use std::sync::Arc;

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Sprite {
    #[serde(skip_serializing_if = "String::is_empty")]
    pub id: String,
    pub name: String,
    pub sheets: Vec<SheetInfo>,
    pub regions: Vec<RegionJson>,
    /// Name → animation, in order.
    pub clips: Map<String, Value>,
    pub triggers: Vec<Value>,
    pub idle_clip: String,
    pub anchor: String,
    pub transparent: String,
    #[serde(skip_serializing)]
    pub version: u64,
    #[serde(skip_serializing)]
    pub frame_count: usize,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct SheetInfo {
    pub id: String,
    pub name: String,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct RegionJson {
    pub id: String,
    pub sheet: String,
    pub name: String,
    pub x: i64,
    pub y: i64,
    pub w: i64,
    pub h: i64,
    pub cols: i64,
    pub rows: i64,
    pub gap_x: i64,
    pub gap_y: i64,
    pub order: Order,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
struct ClipJson {
    frames: Vec<i64>,
    fps: f64,
    #[serde(rename = "loop")]
    looping: bool,
    flip: bool,
    durations: Vec<i64>,
}

impl Default for ClipJson {
    fn default() -> Self {
        ClipJson { frames: vec![], fps: 6.0, looping: true, flip: false, durations: vec![] }
    }
}

impl Doc {
    /// Build a document. `sheets` are the sprite's images, already loaded; nothing
    /// in `sp` is trusted to be in range.
    pub fn from_api(sp: &Sprite, sheets: Vec<Sheet>) -> Result<Doc, String> {
        let first = sheets.first().ok_or("the sprite has no sheets")?.id.clone();
        let mut ids = HashSet::new();
        let n = |v: i64, lo: u32, hi: u32| v.clamp(i64::from(lo), i64::from(hi)) as u32;
        let raw: Vec<Region> = sp
            .regions
            .iter()
            .map(|r| {
                let fresh = !r.id.is_empty() && ids.insert(r.id.clone());
                Region {
                    id: if fresh { r.id.as_str().into() } else { new_id().into() },
                    sheet: sheets.iter().find(|s| *s.id == *r.sheet).map_or(first.clone(), |s| s.id.clone()),
                    name: short(&r.name, 32),
                    x: n(r.x, 0, MAX_SHEET_SIDE),
                    y: n(r.y, 0, MAX_SHEET_SIDE),
                    w: n(r.w, 1, MAX_SHEET_SIDE),
                    h: n(r.h, 1, MAX_SHEET_SIDE),
                    cols: n(r.cols, 1, MAX_REPEAT),
                    rows: n(r.rows, 1, MAX_REPEAT),
                    gap_x: n(r.gap_x, 0, MAX_GAP),
                    gap_y: n(r.gap_y, 0, MAX_GAP),
                    order: r.order,
                }
            })
            .collect();
        let table = FrameTable::new(&raw);
        let mut clips: Vec<Clip> = vec![];
        for (name, v) in &sp.clips {
            let name = clean_clip_name(name);
            let Ok(c) = ClipJson::deserialize(v) else { continue };
            if name.is_empty() || clips.iter().any(|c| c.name == name) {
                continue;
            }
            let steps = c.frames.iter().enumerate().filter_map(|(i, f)| {
                let mut s = table.at(usize::try_from(*f).ok()?)?.step();
                s.ms = n(c.durations.get(i).copied().unwrap_or(0), 0, MAX_FRAME_MS);
                Some(s)
            });
            let steps = Arc::new(steps.collect());
            let fps = if c.fps.is_finite() { c.fps.clamp(0.5, 60.0) } else { 6.0 };
            clips.push(Clip { steps, fps, looping: c.looping, flip: c.flip, ..Clip::new(name) });
        }
        let or = |s: &str, d: &str| if s.is_empty() { d.to_owned() } else { s.to_owned() };
        let doc = Doc {
            name: or(&short(sp.name.trim(), 48), "sprite"),
            transparent: or(&sp.transparent, "auto"),
            anchor: if ANCHORS.contains(&sp.anchor.as_str()) { sp.anchor.clone() } else { "bottom-center".into() },
            idle_clip: or(&clean_clip_name(&sp.idle_clip), "idle"),
            sheets,
            regions: raw,
            clips,
            triggers: sp.triggers.iter().filter(|t| t.is_object()).cloned().collect(),
        };
        Ok(doc.normalized())
    }

    /// The body of a PUT for this (normalized) document. `sheet_id` maps a sheet's
    /// id here to the one it has on the server.
    pub fn to_api(&self, sheet_id: impl Fn(&str) -> String) -> Sprite {
        let table = self.table();
        let clip = |c: &Clip| {
            let kept: Vec<_> = c.steps.iter().filter_map(|s| Some((table.index_of(s)?, s.ms))).collect();
            json!(ClipJson {
                frames: kept.iter().map(|(i, _)| *i as i64).collect(),
                durations: if kept.iter().any(|k| k.1 > 0) { kept.iter().map(|k| i64::from(k.1)).collect() } else { vec![] },
                fps: c.fps,
                looping: c.looping,
                flip: c.flip,
            })
        };
        // Stored in priority order: by event kind, then as they were.
        let rank = |t: &Value| ["say", "notification", "track", "music", "value", "time"].iter().position(|e| t["event"] == **e);
        let mut triggers = self.triggers.clone();
        triggers.sort_by_key(|t| rank(t).unwrap_or(9));
        Sprite {
            name: self.name.clone(),
            sheets: self.sheets.iter().map(|s| SheetInfo { id: sheet_id(&s.id), name: s.name.clone() }).collect(),
            regions: self
                .regions
                .iter()
                .map(|r| RegionJson {
                    id: r.id.to_string(),
                    sheet: sheet_id(&r.sheet),
                    name: r.name.clone(),
                    x: r.x.into(),
                    y: r.y.into(),
                    w: r.w.into(),
                    h: r.h.into(),
                    cols: r.cols.into(),
                    rows: r.rows.into(),
                    gap_x: r.gap_x.into(),
                    gap_y: r.gap_y.into(),
                    order: r.order,
                })
                .collect(),
            clips: self.clips.iter().map(|c| (c.name.clone(), clip(c))).collect(),
            triggers,
            idle_clip: self.idle_clip.clone(),
            anchor: self.anchor.clone(),
            transparent: self.transparent.clone(),
            ..Default::default()
        }
    }
}
