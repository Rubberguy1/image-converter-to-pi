//! Slow work off the UI thread: file dialogs, reading and writing files, talking
//! to the Pi. Each job sends one message back.

use crate::sync::{Pi, Push};
use eframe::egui::Context;
use sprite_core::api::Sprite;
use sprite_core::aseprite::{self, Import};
use sprite_core::doc::{Doc, Sheet};
use sprite_core::pixels::SHEET_EXTENSIONS;
use sprite_core::project::{self, EXTENSION, Link};
use sprite_core::{MAX_SHEET_BYTES, new_id};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{Receiver, Sender, channel};
use std::time::{Duration, Instant};

/// What files are wanted for.
#[derive(Clone, Debug, PartialEq)]
pub enum Want {
    /// Projects, or sheets to make new sprites of.
    Open,
    /// More sheets for an open sprite.
    Sheets(u64),
    /// Aseprite's JSON for one of its sheets.
    Aseprite(u64, Arc<str>),
    /// A place to save this sprite.
    Save(u64),
}

pub enum Msg {
    Picked(Want, Vec<PathBuf>),
    /// Saving here would replace a file the dialog hasn't asked about.
    Exists(u64, PathBuf),
    /// The dialog was closed without a choice.
    Dismissed(Want),
    /// This system has no file dialog to show.
    NoDialog(Want),
    Opened(PathBuf, Result<(Box<Doc>, Option<Link>), String>),
    /// A sheet read for `Want::Open` (as a new sprite) or `Want::Sheets`.
    Sheet(Want, Result<Sheet, String>),
    Aseprite(u64, Arc<str>, Result<Import, String>),
    Saved { doc: u64, rev: u64, path: PathBuf, error: Option<String> },
    Listed(Result<(String, Vec<Sprite>), String>),
    Pulled(Result<(Box<Doc>, Link), String>),
    Pushed { doc: u64, rev: u64, result: Result<Push, String> },
}

pub struct Jobs {
    tx: Sender<Msg>,
    rx: Receiver<Msg>,
    ctx: Context,
    /// Jobs running, by what they are.
    pub busy: Vec<&'static str>,
    started: usize,
}

impl Jobs {
    pub fn new(ctx: &Context) -> Jobs {
        let (tx, rx) = channel();
        Jobs { tx, rx, ctx: ctx.clone(), busy: vec![], started: 0 }
    }

    pub fn poll(&mut self) -> Vec<Msg> {
        let got: Vec<Msg> = self.rx.try_iter().collect();
        self.started -= got.len();
        for m in &got {
            let kind = kind(m);
            if let Some(i) = self.busy.iter().position(|b| *b == kind) {
                self.busy.remove(i);
            }
        }
        got
    }

    pub fn idle(&self) -> bool {
        self.started == 0
    }
    pub fn is_busy(&self, kind: &str) -> bool {
        self.busy.contains(&kind)
    }

    fn run(&mut self, kind: &'static str, f: impl FnOnce() -> Msg + Send + 'static) {
        self.started += 1;
        self.busy.push(kind);
        let (tx, ctx) = (self.tx.clone(), self.ctx.clone());
        std::thread::spawn(move || {
            let _ = tx.send(f());
            ctx.request_repaint();
        });
    }

    /// Ask for files. One dialog at a time.
    pub fn dialog(&mut self, want: Want, suggested: &str, parent: Option<&eframe::Frame>) {
        if self.is_busy("dialog") {
            return;
        }
        let mut d = rfd::FileDialog::new();
        if let Some(p) = parent {
            d = d.set_parent(p);
        }
        d = match &want {
            Want::Open => {
                let all: Vec<&str> = SHEET_EXTENSIONS.iter().copied().chain([EXTENSION]).collect();
                d.set_title("Open sprites").add_filter("Sprites and sheets", &all)
            }
            Want::Sheets(_) => d.set_title("Add sheets").add_filter("Images", &SHEET_EXTENSIONS),
            Want::Aseprite(..) => d.set_title("Import Aseprite JSON").add_filter("Aseprite JSON", &["json"]),
            Want::Save(_) => d.set_title("Save sprite").add_filter("Sprite project", &[EXTENSION]).set_file_name(file_name(suggested)),
        };
        self.run("dialog", move || {
            let t = Instant::now();
            let mut typed = None;
            let got = match want {
                Want::Save(_) => d.save_file().map(|p| {
                    typed = Some(p.clone());
                    vec![with_extension(p)]
                }),
                Want::Aseprite(..) => d.pick_file().map(|p| vec![p]),
                _ => d.pick_files(),
            };
            match got {
                Some(paths) if !paths.is_empty() => match want {
                    // The dialog saw the name without the extension we add.
                    Want::Save(doc) if typed.is_some_and(|t| t != paths[0]) && paths[0].exists() => Msg::Exists(doc, paths[0].clone()),
                    _ => Msg::Picked(want, paths),
                },
                // Nobody cancels this fast: no portal and no zenity on this Linux.
                _ if cfg!(target_os = "linux") && t.elapsed() < Duration::from_millis(400) => Msg::NoDialog(want),
                _ => Msg::Dismissed(want),
            }
        });
    }

    /// Read files that were picked, dropped or named on the command line.
    pub fn read(&mut self, want: Want, paths: Vec<PathBuf>) {
        for path in paths {
            let want = want.clone();
            self.run("read", move || match want {
                Want::Aseprite(doc, sheet) => Msg::Aseprite(doc, sheet, read_aseprite(&path)),
                Want::Sheets(_) => Msg::Sheet(want, read_sheet(&path)),
                Want::Open if has_extension(&path, EXTENSION) => {
                    let r = project::load(&path).map(|(d, l)| (Box::new(d), l)).map_err(|e| in_file(&path, &e));
                    Msg::Opened(path, r)
                }
                _ => Msg::Sheet(want, read_sheet(&path)),
            });
        }
    }

    pub fn save(&mut self, doc: u64, rev: u64, d: Doc, link: Option<Link>, path: PathBuf) {
        self.run("save", move || {
            let error = project::save(&path, &d, link.as_ref()).err().map(|e| in_file(&path, &e));
            Msg::Saved { doc, rev, path, error }
        });
    }

    pub fn list(&mut self, pi: Result<Pi, String>) {
        self.run("list", move || Msg::Listed(pi.and_then(|pi| Ok((pi.base().to_owned(), pi.list()?)))));
    }
    pub fn pull(&mut self, pi: Result<Pi, String>, id: String) {
        self.run("pull", move || Msg::Pulled(pi.and_then(|pi| pi.pull(&id)).map(|(d, l)| (Box::new(d), l))));
    }
    pub fn push(&mut self, pi: Result<Pi, String>, doc: u64, rev: u64, d: Doc, link: Option<Link>, force: bool) {
        self.run("push", move || Msg::Pushed { doc, rev, result: pi.and_then(|pi| pi.push(&d, link.as_ref(), force)) });
    }
}

fn kind(m: &Msg) -> &'static str {
    match m {
        Msg::Picked(..) | Msg::Exists(..) | Msg::Dismissed(_) | Msg::NoDialog(_) => "dialog",
        Msg::Opened(..) | Msg::Sheet(..) | Msg::Aseprite(..) => "read",
        Msg::Saved { .. } => "save",
        Msg::Listed(_) => "list",
        Msg::Pulled(_) => "pull",
        Msg::Pushed { .. } => "push",
    }
}

pub fn has_extension(p: &Path, ext: &str) -> bool {
    p.extension().is_some_and(|e| e.eq_ignore_ascii_case(ext))
}

/// Add ".ppsprite" unless it's there (Linux dialogs don't).
pub fn with_extension(p: PathBuf) -> PathBuf {
    if has_extension(&p, EXTENSION) {
        return p;
    }
    let mut name = p.into_os_string();
    name.push(".");
    name.push(EXTENSION);
    name.into()
}

/// A sprite's name as a file name that Windows accepts too.
fn file_name(name: &str) -> String {
    let clean: String = name.chars().map(|c| if c.is_control() || r#"<>:"/\|?*"#.contains(c) { '-' } else { c }).collect();
    let clean = clean.trim().trim_matches('.');
    format!("{}.{EXTENSION}", if clean.is_empty() { "sprite" } else { clean })
}

fn in_file(p: &Path, e: &str) -> String {
    format!("{}: {e}", p.file_name().unwrap_or(p.as_os_str()).to_string_lossy())
}

fn read_sheet(p: &Path) -> Result<Sheet, String> {
    let size = std::fs::metadata(p).map_err(|e| in_file(p, &e.to_string()))?.len();
    if size > MAX_SHEET_BYTES as u64 {
        return Err(in_file(p, "larger than 25 MB, the most the Pi takes"));
    }
    let bytes = std::fs::read(p).map_err(|e| in_file(p, &e.to_string()))?;
    let name = p.file_stem().unwrap_or_default().to_string_lossy();
    Sheet::from_bytes(new_id().into(), &name, bytes.into()).map_err(|e| in_file(p, &e))
}

fn read_aseprite(p: &Path) -> Result<Import, String> {
    let text = std::fs::read(p).map_err(|e| in_file(p, &e.to_string()))?;
    let text = text.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&text);
    let json = serde_json::from_slice(text).map_err(|e| in_file(p, &format!("not JSON ({e})")))?;
    aseprite::parse(&json).map_err(|e| in_file(p, &e))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_and_extensions() {
        assert_eq!(file_name("Buddy: the 2nd?"), "Buddy- the 2nd-.ppsprite");
        assert_eq!(file_name(" .. "), "sprite.ppsprite");
        assert_eq!(with_extension("a/buddy".into()), PathBuf::from("a/buddy.ppsprite"));
        assert_eq!(with_extension("a/v1.2".into()), PathBuf::from("a/v1.2.ppsprite"));
        assert_eq!(with_extension("a/b.PPSPRITE".into()), PathBuf::from("a/b.PPSPRITE"));
    }
}
