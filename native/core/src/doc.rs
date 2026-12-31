//! The sprite being edited.
//!
//! Animations hold *tiles* (region + column + row), not frame numbers: numbers
//! run across every region, so they shift whenever an earlier one changes.
//! Cloning is cheap (undo keeps many copies): bulk data is shared.

use crate::geom::{Rect, Region};
use crate::{clean_clip_name, new_id};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

#[derive(Clone, Debug, PartialEq)]
pub struct Sheet {
    pub id: Arc<str>,
    pub name: String,
    pub w: u32,
    pub h: u32,
    pub ext: &'static str,
    /// The image file as imported, never re-encoded.
    pub bytes: Arc<[u8]>,
}

impl Sheet {
    pub fn from_bytes(id: Arc<str>, name: &str, bytes: Arc<[u8]>) -> Result<Sheet, String> {
        let (w, h, ext) = crate::pixels::probe(&bytes)?;
        Ok(Sheet { id, name: crate::short(name, 48), w, h, ext, bytes })
    }
}

/// One frame of an animation.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Step {
    pub region: Arc<str>,
    pub col: u32,
    pub row: u32,
    /// How long it shows; 0 = the animation's fps.
    pub ms: u32,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Clip {
    /// Identity across renames, within this run.
    pub uid: u64,
    pub name: String,
    pub steps: Arc<Vec<Step>>,
    pub fps: f64,
    pub looping: bool,
    pub flip: bool,
}

impl Clip {
    pub fn new(name: impl Into<String>) -> Clip {
        static NEXT: AtomicU64 = AtomicU64::new(1);
        let uid = NEXT.fetch_add(1, Ordering::Relaxed);
        Clip { uid, name: name.into(), steps: Arc::default(), fps: 6.0, looping: true, flip: false }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Doc {
    pub name: String,
    pub transparent: String,
    pub anchor: String,
    pub idle_clip: String,
    pub sheets: Vec<Sheet>,
    pub regions: Vec<Region>,
    pub clips: Vec<Clip>,
    /// The sprite's default event rules. Edited in the scene editor; kept as they are.
    pub triggers: Vec<Value>,
}

/// A frame looked up by number.
#[derive(Clone, Debug, PartialEq)]
pub struct Frame {
    pub index: usize,
    pub sheet: Arc<str>,
    pub rect: Rect,
    pub region: Arc<str>,
    pub col: u32,
    pub row: u32,
}

impl Frame {
    pub fn step(&self) -> Step {
        Step { region: self.region.clone(), col: self.col, row: self.row, ms: 0 }
    }
}

/// Frame numbers across a sprite's regions. Frames are looked up, not listed: a
/// tileset can have tens of thousands.
#[derive(Clone, Debug, Default)]
pub struct FrameTable {
    pub regions: Vec<Region>,
    pub starts: Vec<usize>,
    by_id: HashMap<Arc<str>, usize>,
    pub count: usize,
}

impl FrameTable {
    pub fn new(regions: &[Region]) -> FrameTable {
        let mut t = FrameTable { regions: regions.to_vec(), ..Default::default() };
        for (i, r) in regions.iter().enumerate() {
            t.by_id.insert(r.id.clone(), i);
            t.starts.push(t.count);
            t.count += r.count();
        }
        t
    }

    pub fn at(&self, index: usize) -> Option<Frame> {
        if index >= self.count {
            return None;
        }
        let k = self.starts.partition_point(|s| *s <= index) - 1;
        let r = &self.regions[k];
        let (col, row) = r.col_row(index - self.starts[k]);
        Some(Frame { index, sheet: r.sheet.clone(), rect: r.cell(col, row), region: r.id.clone(), col, row })
    }

    /// A step's frame number now; `None` if that tile no longer exists.
    pub fn index_of(&self, s: &Step) -> Option<usize> {
        let k = *self.by_id.get(&s.region)?;
        let r = &self.regions[k];
        (s.col < r.cols && s.row < r.rows).then(|| self.starts[k] + r.number(s.col, s.row))
    }

    pub fn get(&self, s: &Step) -> Option<Frame> {
        self.at(self.index_of(s)?)
    }

    /// The widget box at scale 1: the largest frame.
    pub fn frame_box(&self) -> (u32, u32) {
        if self.regions.is_empty() {
            return (16, 16);
        }
        self.regions.iter().fold((1, 1), |(w, h), r| (w.max(r.w), h.max(r.h)))
    }

    pub fn all_steps(&self) -> Vec<Step> {
        (0..self.count).filter_map(|i| self.at(i)).map(|f| f.step()).collect()
    }
}

/// What the slicer's result does to a sheet.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SliceScope {
    /// Change just the region it was opened from.
    Region,
    /// Replace every region on the sheet.
    Sheet,
    /// Keep them and append another.
    Add,
}

impl Doc {
    /// A new sprite from one sheet, sliced by a first guess, all frames as "idle".
    pub fn from_sheet(name: &str, sheet: Sheet) -> Doc {
        let (w, h) = crate::geom::guess_grid(sheet.w, sheet.h);
        let mut r = Region::new(&sheet.id, Rect { x: 0, y: 0, w, h });
        r.name = "frames".into();
        (r.cols, r.rows) = (sheet.w / w, sheet.h / h);
        let regions = vec![r.fitted(sheet.w, sheet.h)];
        let mut idle = Clip::new("idle");
        idle.steps = Arc::new(FrameTable::new(&regions).all_steps());
        Doc {
            name: crate::short(name, 48),
            transparent: "auto".into(),
            anchor: "bottom-center".into(),
            idle_clip: "idle".into(),
            sheets: vec![sheet],
            regions,
            clips: vec![idle],
            triggers: default_triggers(),
        }
    }

    pub fn table(&self) -> FrameTable {
        FrameTable::new(&self.regions)
    }

    pub fn sheet(&self, id: &str) -> Option<&Sheet> {
        self.sheets.iter().find(|s| *s.id == *id)
    }

    pub fn clip_mut(&mut self, uid: u64) -> Option<&mut Clip> {
        self.clips.iter_mut().find(|c| c.uid == uid)
    }

    pub fn region_mut(&mut self, id: &str) -> Option<&mut Region> {
        self.regions.iter_mut().find(|r| *r.id == *id)
    }

    /// As the backend stores it: regions fitted to their sheets, frames whose tile
    /// is gone left out.
    pub fn normalized(&self) -> Doc {
        let mut d = self.clone();
        d.regions = self.regions.iter().filter_map(|r| self.sheet(&r.sheet).map(|s| r.fitted(s.w, s.h))).collect();
        let table = d.table();
        for c in &mut d.clips {
            if c.steps.iter().any(|s| table.index_of(s).is_none()) {
                Arc::make_mut(&mut c.steps).retain(|s| table.index_of(s).is_some());
            }
        }
        d
    }

    /// Remove a sheet with its regions and the frames on it.
    pub fn remove_sheet(&mut self, id: &str) {
        self.sheets.retain(|s| *s.id != *id);
        let gone: Vec<_> = self.regions.iter().filter(|r| *r.sheet == *id).map(|r| r.id.clone()).collect();
        self.regions.retain(|r| *r.sheet != *id);
        for c in &mut self.clips {
            if c.steps.iter().any(|s| gone.contains(&s.region)) {
                Arc::make_mut(&mut c.steps).retain(|s| !gone.contains(&s.region));
            }
        }
    }

    /// Add an empty animation; returns its uid (or the existing one's).
    pub fn add_clip(&mut self, raw: &str) -> Option<u64> {
        let name = clean_clip_name(raw);
        if name.is_empty() {
            return None;
        }
        if let Some(c) = self.clips.iter().find(|c| c.name == name) {
            return Some(c.uid);
        }
        self.clips.push(Clip::new(name));
        self.clips.last().map(|c| c.uid)
    }

    pub fn remove_clip(&mut self, uid: u64) {
        let Some(i) = self.clips.iter().position(|c| c.uid == uid) else { return };
        let gone = self.clips.remove(i).name;
        self.triggers.retain(|t| t["clip"] != Value::from(gone.as_str()));
        if self.idle_clip == gone
            && let Some(first) = self.clips.first()
        {
            self.idle_clip = first.name.clone();
        }
    }

    /// Rename an animation and everything that refers to it. `Err` if the name is
    /// taken; an empty name is ignored.
    pub fn rename_clip(&mut self, uid: u64, raw: &str) -> Result<(), String> {
        let name = clean_clip_name(raw);
        if name.is_empty() {
            return Ok(());
        }
        if self.clips.iter().any(|c| c.name == name && c.uid != uid) {
            return Err(format!("There is already an animation called \"{name}\""));
        }
        let Some(c) = self.clip_mut(uid) else { return Ok(()) };
        let old = std::mem::replace(&mut c.name, name.clone());
        for t in self.triggers.iter_mut().filter(|t| t["clip"] == Value::from(old.as_str())) {
            t["clip"] = name.as_str().into();
        }
        if self.idle_clip == old {
            self.idle_clip = name;
        }
        Ok(())
    }

    /// Apply the slicer's result to a sheet; returns the region's id. The result
    /// keeps the id of the region it replaces, so animations stay on the same
    /// tiles of the new grid.
    pub fn apply_slice(&mut self, mut region: Region, scope: SliceScope, make_idle: bool) -> Arc<str> {
        let sheet = region.sheet.clone();
        let on_sheet = |r: &&Region| r.sheet == sheet;
        let target = (scope != SliceScope::Add)
            .then(|| {
                let same = self.regions.iter().filter(on_sheet).find(|r| r.id == region.id);
                same.or_else(|| self.regions.iter().find(on_sheet)).map(|r| r.id.clone())
            })
            .flatten();
        region.id = target.clone().unwrap_or_else(|| new_id().into());
        let id = region.id.clone();
        if target.is_some() {
            self.regions.retain(|r| r.id == id || scope == SliceScope::Region || r.sheet != sheet);
            if let Some(r) = self.region_mut(&id) {
                *r = region;
            }
        } else {
            self.regions.push(region);
        }
        if make_idle {
            let steps = Arc::new(self.table().all_steps());
            match self.clips.iter_mut().find(|c| c.name == "idle") {
                Some(c) => c.steps = steps,
                None => self.clips.insert(0, Clip { steps, ..Clip::new("idle") }),
            }
            self.idle_clip = "idle".into();
        }
        id
    }
}

/// What the backend gives a new sprite.
fn default_triggers() -> Vec<Value> {
    let t = |event: &str, clip: &str, params: Value| serde_json::json!({"id": new_id(), "event": event, "clip": clip, "params": params});
    let none = || serde_json::json!({});
    vec![
        t("say", "talk", none()),
        t("notification", "talk", none()),
        t("track", "", serde_json::json!({"seconds": 6})),
        t("music", "dance", none()),
    ]
}
