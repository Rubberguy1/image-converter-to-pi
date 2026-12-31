//! One open sprite: its undo history, where it is saved, and what is selected.

use crate::view::View;
use sprite_core::doc::{Clip, Doc, FrameTable, Sheet};
use sprite_core::geom::Region;
use sprite_core::history::History;
use sprite_core::project::Link;
use std::collections::HashMap;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::Arc;

#[derive(Clone, Copy, PartialEq, Eq, Default, Debug)]
pub enum Tool {
    /// Draw, move and resize crop regions.
    #[default]
    Regions,
    /// Click frames to add them to the selected animation.
    Frames,
}

/// Changes a panel wants, applied after the frame is drawn: (tag, change). Quick
/// changes with the same tag become one undo step.
#[derive(Default)]
pub struct Edits(pub Vec<Edit>);
pub type Edit = (String, Box<dyn FnOnce(&mut Doc)>);
impl Edits {
    pub fn push(&mut self, tag: impl Into<String>, f: impl FnOnce(&mut Doc) + 'static) {
        self.0.push((tag.into(), Box::new(f)));
    }
}

/// What is selected. Each part falls back to something sensible when it names
/// something that's gone, so undo needs no clean-up.
#[derive(Default)]
pub struct Selection {
    pub sheet: Option<Arc<str>>,
    /// `None`: the sheet's first; `Some(None)`: nothing.
    pub region: Option<Option<Arc<str>>>,
    pub clip: Option<u64>,
    /// Position in the selected animation.
    pub step: Option<usize>,
    pub tool: Tool,
}

impl Selection {
    pub fn sheet<'a>(&self, d: &'a Doc) -> Option<&'a Sheet> {
        self.sheet.as_ref().and_then(|id| d.sheet(id)).or(d.sheets.first())
    }
    pub fn region<'a>(&self, d: &'a Doc) -> Option<&'a Region> {
        let sheet = self.sheet(d)?;
        let mut here = d.regions.iter().filter(|r| r.sheet == sheet.id);
        match &self.region {
            None => here.next(),
            Some(id) => here.find(|r| Some(&r.id) == id.as_ref()),
        }
    }
    pub fn clip<'a>(&self, d: &'a Doc) -> Option<&'a Clip> {
        d.clips.iter().find(|c| Some(c.uid) == self.clip).or(d.clips.first())
    }
    pub fn tool(&self, d: &Doc) -> Tool {
        if d.clips.is_empty() { Tool::Regions } else { self.tool }
    }
    pub fn pick_clip(&mut self, uid: u64) {
        if self.clip != Some(uid) {
            self.step = None;
        }
        self.clip = Some(uid);
        self.tool = Tool::Frames;
    }
}

/// Playback of one animation preview. Times are in ms.
#[derive(Clone, Copy, Default)]
pub struct Player {
    pub start: f64,
    pub index: usize,
    pub paused: bool,
}

pub struct Document {
    pub id: u64,
    pub history: History<Doc>,
    pub path: Option<PathBuf>,
    pub link: Option<Link>,
    /// The state (history revision) in the file and on the Pi.
    file_rev: Option<u64>,
    pi_rev: Option<u64>,
    pub sel: Selection,
    pub view: View,
    pub players: HashMap<u64, Player>,
    table: (u64, Rc<FrameTable>),
}

impl Document {
    pub fn new(doc: Doc) -> Document {
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
        Document {
            id: NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed),
            table: (0, Rc::new(doc.table())),
            history: History::new(doc),
            path: None,
            link: None,
            file_rev: None,
            pi_rev: None,
            sel: Selection::default(),
            view: View::default(),
            players: HashMap::new(),
        }
    }
    pub fn doc(&self) -> &Doc {
        self.history.get()
    }
    pub fn table(&mut self) -> Rc<FrameTable> {
        if self.table.0 != self.history.rev() {
            self.table = (self.history.rev(), Rc::new(self.doc().table()));
        }
        self.table.1.clone()
    }

    pub fn saved_to_file(&mut self, rev: u64, path: PathBuf) {
        self.path = Some(path);
        self.file_rev = Some(rev);
        self.history.mark_saved(rev);
    }
    pub fn saved_to_pi(&mut self, rev: u64, link: Link) {
        self.link = Some(link);
        self.pi_rev = Some(rev);
        self.history.mark_saved(rev);
    }
    pub fn in_file(&self, rev: u64) -> bool {
        self.file_rev == Some(rev)
    }
    /// Has changes that are neither in its file nor on the Pi.
    pub fn is_dirty(&self) -> bool {
        let now = Some(self.history.rev());
        self.file_rev != now && self.pi_rev != now
    }
    pub fn status(&self) -> String {
        let now = Some(self.history.rev());
        let mut s = vec![];
        if let Some(p) = &self.path {
            let name = p.file_name().unwrap_or_default().to_string_lossy();
            s.push(if self.file_rev == now { format!("Saved in {name}") } else { format!("Changes not in {name}") });
        }
        if self.link.is_some() {
            s.push(if self.pi_rev == now { "Same on the Pi".into() } else { "Changes not on the Pi".into() });
        }
        if s.is_empty() { "Not saved yet".into() } else { s.join(" · ") }
    }
}
