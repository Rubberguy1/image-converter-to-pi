//! The window: which sprites are open, the panels around them, and what the
//! commands do. Panels only read the sprite and queue changes; they are applied
//! once the frame is drawn.

use crate::anims::{self, Playlists};
use crate::canvas::{self, Canvas};
use crate::document::{Document, Edits, Tool};
use crate::jobs::{Jobs, Msg, Want, has_extension, with_extension};
use crate::sheets::Sheets;
use crate::side::{self, Side};
use crate::slicer::{Outcome, Slicer};
use crate::sync::{Pi, Push};
use crate::theme;
use crate::widgets::{hint, modal, plural};
use eframe::egui::{self, Align, Button, CentralPanel, Id, Key, KeyboardShortcut, Layout, Modifiers, Panel, ScrollArea, TextEdit, Ui, ViewportCommand};
use sprite_core::api::Sprite;
use sprite_core::doc::Doc;
use sprite_core::project::EXTENSION;
use std::path::PathBuf;
use std::sync::Arc;

pub enum Cmd {
    Show(u64),
    Pick(Want),
    /// Save the current sprite; `true`: ask where.
    Save(bool),
    Undo,
    Redo,
    Close(u64),
    /// Open the slicer, for one region or the whole sheet.
    Slice(Option<Arc<str>>),
    ShowPi,
    Push,
}

/// Remembered between runs.
#[derive(serde::Serialize, serde::Deserialize, Default, Clone)]
#[serde(default)]
pub struct Settings {
    pub server: String,
    pub any_cert: bool,
}

enum Dialog {
    Slice(Box<Slicer>),
    Pi,
    /// Closing one sprite with unsaved changes.
    Close(u64),
    Quit,
    /// Images were dropped while a sprite is open.
    Dropped(Vec<PathBuf>),
    /// No system file dialog: type the path.
    Path(Want, String),
    Replace(u64, PathBuf),
    /// The sprite changed on the Pi (or is gone from it).
    Conflict { doc: u64, gone: bool },
}

/// What to do once everything is saved.
#[derive(PartialEq)]
enum After {
    Nothing,
    Close(u64),
    Quit,
}

struct Note {
    text: String,
    error: bool,
    /// When it goes away; errors stay until the next one.
    until: f64,
}

pub struct Studio {
    pub docs: Vec<Document>,
    pub cur: u64,
    pub settings: Settings,
    pub jobs: Jobs,
    sheets: Sheets,
    canvas: Canvas,
    playlists: Playlists,
    dialog: Option<Dialog>,
    note: Option<Note>,
    new_clip: String,
    /// The Pi's sprites as last listed, and where.
    listed: Option<(String, Vec<Sprite>)>,
    after: After,
    quitting: bool,
    title: String,
    /// A field was being typed in when the last frame ended. (By the time a frame
    /// sees Escape, the field has already lost the keyboard.)
    typing: bool,
}

const OPEN: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND, Key::O);
const SAVE: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND, Key::S);
const SAVE_AS: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND.plus(Modifiers::SHIFT), Key::S);
const CLOSE: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND, Key::W);
const UNDO: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND, Key::Z);
const REDO: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND.plus(Modifiers::SHIFT), Key::Z);
const REDO_2: KeyboardShortcut = KeyboardShortcut::new(Modifiers::COMMAND, Key::Y);

impl Studio {
    pub fn new(cc: &eframe::CreationContext<'_>, files: Vec<PathBuf>) -> Studio {
        theme::apply(&cc.egui_ctx);
        let settings = cc.storage.and_then(|s| eframe::get_value(s, eframe::APP_KEY)).unwrap_or_default();
        let mut jobs = Jobs::new(&cc.egui_ctx);
        jobs.read(Want::Open, files);
        Studio {
            docs: vec![],
            cur: 0,
            settings,
            jobs,
            sheets: Sheets::default(),
            canvas: Canvas::default(),
            playlists: Playlists::default(),
            dialog: None,
            note: None,
            new_clip: String::new(),
            listed: None,
            after: After::Nothing,
            quitting: false,
            title: String::new(),
            typing: false,
        }
    }

    pub fn index(&self, id: u64) -> Option<usize> {
        self.docs.iter().position(|d| d.id == id)
    }
    fn doc_mut(&mut self, id: u64) -> Option<&mut Document> {
        self.docs.iter_mut().find(|d| d.id == id)
    }

    pub fn open(&mut self, doc: Doc) -> &mut Document {
        self.docs.push(Document::new(doc));
        let d = self.docs.last_mut().expect("just added");
        self.cur = d.id;
        d
    }

    fn say(&mut self, now: f64, text: impl Into<String>) {
        self.note = Some(Note { text: text.into(), error: false, until: now + 6.0 });
    }
    fn fail(&mut self, text: impl Into<String>) {
        self.note = Some(Note { text: text.into(), error: true, until: f64::INFINITY });
    }
    pub fn message(&self) -> Option<&str> {
        self.note.as_ref().map(|n| n.text.as_str())
    }

    fn pi(&self) -> Result<Pi, String> {
        Pi::new(&self.settings.server, self.settings.any_cert)
    }

    // --- results of background work ---

    fn receive(&mut self, m: Msg, now: f64, frame: &eframe::Frame) {
        match m {
            Msg::Picked(Want::Save(id), mut paths) => self.save_to(id, paths.remove(0)),
            Msg::Picked(want, paths) => self.jobs.read(want, paths),
            Msg::Exists(id, path) => self.dialog = Some(Dialog::Replace(id, path)),
            Msg::Dismissed(want) => {
                if matches!(want, Want::Save(_)) {
                    self.after = After::Nothing;
                }
            }
            Msg::NoDialog(want) => {
                let start = match (&want, std::env::current_dir()) {
                    (Want::Save(id), Ok(dir)) => {
                        let name = self.index(*id).map_or("sprite", |i| self.docs[i].doc().name.as_str());
                        dir.join(name.replace(['/', '\\'], "-")).display().to_string() + "." + EXTENSION
                    }
                    (_, Ok(dir)) => dir.display().to_string() + std::path::MAIN_SEPARATOR_STR,
                    _ => String::new(),
                };
                self.dialog = Some(Dialog::Path(want, start));
            }
            Msg::Opened(path, Ok((doc, link))) => {
                if let Some(d) = self.docs.iter().find(|d| d.path.as_ref() == Some(&path)) {
                    self.cur = d.id; // already open: don't make a second copy
                    return self.say(now, "That sprite is already open");
                }
                let d = self.open(*doc);
                d.link = link;
                d.saved_to_file(d.history.rev(), path);
            }
            Msg::Sheet(Want::Sheets(id), Ok(sheet)) => {
                let Some(d) = self.doc_mut(id) else { return };
                d.sel.sheet = Some(sheet.id.clone());
                d.sel.region = None;
                let text = format!("Added \"{}\". Slice it into frames.", sheet.name);
                d.history.edit("", now, |d| d.sheets.push(sheet));
                self.say(now, text);
            }
            Msg::Sheet(_, Ok(sheet)) => {
                let name = sheet.name.clone();
                let n = self.open(Doc::from_sheet(&name, sheet)).table().count;
                self.say(now, format!("Cut into {} by a guess. Use Slice to change that.", plural(n, "frame")));
            }
            Msg::Aseprite(id, sheet, Ok(import)) => {
                let Some(d) = self.doc_mut(id) else { return };
                let Some((w, h)) = d.doc().sheet(&sheet).map(|s| (s.w, s.h)) else { return };
                let mut uid = None;
                d.history.edit("", now, |d| uid = d.apply_aseprite(&sheet, &import));
                d.sel.region = None;
                uid.into_iter().for_each(|u| d.sel.pick_clip(u));
                let mut text = format!("Imported {}", plural(import.clips.len(), "animation"));
                if import.size.is_some_and(|s| s != (w, h)) {
                    text += ". Careful: that JSON was made for a sheet of another size";
                } else if import.trimmed {
                    text += ". Its frames were trimmed, so they may shift: export without \"Trim\" for steady ones";
                }
                self.say(now, text);
            }
            Msg::Opened(_, Err(e)) | Msg::Sheet(_, Err(e)) | Msg::Aseprite(_, _, Err(e)) => self.fail(e),
            Msg::Saved { doc, rev, path, error: None } => {
                let name = path.file_name().unwrap_or_default().to_string_lossy().into_owned();
                if let Some(d) = self.doc_mut(doc) {
                    d.saved_to_file(rev, path);
                }
                self.say(now, format!("Saved {name}"));
                self.carry_on(frame);
            }
            Msg::Saved { error: Some(e), .. } => {
                self.after = After::Nothing;
                self.fail(e);
            }
            Msg::Listed(Ok(l)) => {
                self.note = None;
                self.listed = Some(l);
            }
            Msg::Listed(Err(e)) => {
                self.listed = None;
                self.fail(e);
            }
            Msg::Pulled(Ok((doc, link))) => {
                let text = format!("Opened \"{}\" from the Pi", doc.name);
                let d = self.open(*doc);
                d.saved_to_pi(d.history.rev(), link);
                self.dialog = None;
                self.say(now, text);
            }
            Msg::Pulled(Err(e)) => self.fail(e),
            Msg::Pushed { doc, rev, result } => match result {
                Ok(Push::Done(link)) => {
                    let Some(i) = self.index(doc) else { return };
                    let d = &mut self.docs[i];
                    d.saved_to_pi(rev, link);
                    // Its file remembers the Pi's version too, or it would look
                    // out of date the next time it's opened.
                    if let Some(path) = d.path.clone().filter(|_| d.in_file(rev)) {
                        self.jobs.save(doc, rev, d.doc().clone(), d.link.clone(), path);
                    }
                    let text = format!("\"{}\" is on the Pi", self.docs[i].doc().name);
                    self.say(now, text);
                }
                Ok(Push::Changed) => self.dialog = Some(Dialog::Conflict { doc, gone: false }),
                Ok(Push::Missing) => self.dialog = Some(Dialog::Conflict { doc, gone: true }),
                Err(e) => self.fail(e),
            },
        }
    }

    // --- commands ---

    fn run(&mut self, cmd: Cmd, frame: &eframe::Frame) {
        let cur = self.index(self.cur);
        match cmd {
            Cmd::Show(id) => self.cur = id,
            Cmd::Pick(want) => self.jobs.dialog(want, "", Some(frame)),
            Cmd::ShowPi => self.show_pi(),
            Cmd::Close(id) => {
                if let Some(i) = self.index(id) {
                    if self.docs[i].is_dirty() {
                        self.cur = id;
                        self.dialog = Some(Dialog::Close(id));
                    } else {
                        self.close(id);
                    }
                }
            }
            _ if cur.is_none() => {}
            Cmd::Save(ask) => self.save(self.cur, ask, frame),
            Cmd::Undo => self.docs[cur.unwrap_or(0)].history.undo(),
            Cmd::Redo => self.docs[cur.unwrap_or(0)].history.redo(),
            Cmd::Slice(region) => {
                let d = &self.docs[cur.unwrap_or(0)];
                if let Some(sheet) = d.sel.sheet(d.doc()) {
                    let region = region.and_then(|id| d.doc().regions.iter().find(|r| r.id == id));
                    self.dialog = Some(Dialog::Slice(Box::new(Slicer::new(d.id, d.doc(), sheet, region))));
                }
            }
            Cmd::Push => {
                if self.settings.server.trim().is_empty() {
                    self.show_pi();
                } else {
                    self.push(self.cur, false);
                }
            }
        }
    }

    fn show_pi(&mut self) {
        self.dialog = Some(Dialog::Pi);
        if !self.settings.server.trim().is_empty() && self.listed.is_none() {
            self.jobs.list(self.pi());
        }
    }

    fn push(&mut self, id: u64, force: bool) {
        if self.jobs.is_busy("push") {
            return;
        }
        let pi = self.pi();
        if let Some(i) = self.index(id) {
            let d = &self.docs[i];
            self.jobs.push(pi, id, d.history.rev(), d.doc().clone(), d.link.clone(), force);
        }
    }

    fn save(&mut self, id: u64, ask: bool, frame: &eframe::Frame) {
        let Some(i) = self.index(id) else { return };
        match self.docs[i].path.clone() {
            Some(p) if !ask => self.save_to(id, p),
            _ => {
                let name = self.docs[i].doc().name.clone();
                self.jobs.dialog(Want::Save(id), &name, Some(frame));
            }
        }
    }

    pub fn save_to(&mut self, id: u64, path: PathBuf) {
        if let Some(i) = self.index(id) {
            let d = &self.docs[i];
            self.jobs.save(id, d.history.rev(), d.doc().clone(), d.link.clone(), path);
        }
    }

    fn close(&mut self, id: u64) {
        let Some(i) = self.index(id) else { return };
        self.docs.remove(i);
        if self.cur == id {
            self.cur = self.docs.get(i).or(self.docs.last()).map_or(0, |d| d.id);
        }
    }

    /// After a save that was part of closing or quitting: the next step of it.
    fn carry_on(&mut self, frame: &eframe::Frame) {
        match self.after {
            After::Nothing => {}
            After::Close(id) => {
                self.after = After::Nothing;
                if self.index(id).is_some_and(|i| !self.docs[i].is_dirty()) {
                    self.close(id);
                }
            }
            After::Quit => match self.docs.iter().find(|d| d.is_dirty()).map(|d| d.id) {
                Some(id) => {
                    self.cur = id;
                    self.save(id, false, frame);
                }
                None => self.quitting = true,
            },
        }
    }

    fn dropped(&mut self, paths: Vec<PathBuf>, now: f64) {
        let (json, rest): (Vec<_>, Vec<_>) = paths.into_iter().partition(|p| has_extension(p, "json"));
        let (projects, images): (Vec<_>, Vec<_>) = rest.into_iter().partition(|p| has_extension(p, EXTENSION));
        self.jobs.read(Want::Open, projects);
        let cur = self.index(self.cur);
        match cur.and_then(|i| self.docs[i].sel.sheet(self.docs[i].doc()).map(|s| s.id.clone())) {
            Some(sheet) if !json.is_empty() => self.jobs.read(Want::Aseprite(self.cur, sheet), json),
            None if !json.is_empty() => self.say(now, "Open the sheet first, then drop its Aseprite JSON"),
            _ => {}
        }
        if !images.is_empty() {
            if cur.is_some() {
                self.dialog = Some(Dialog::Dropped(images));
            } else {
                self.jobs.read(Want::Open, images);
            }
        }
    }

    // --- drawing ---

    fn shortcuts(&mut self, ui: &Ui, cmds: &mut Vec<Cmd>) {
        let typing = ui.ctx().text_edit_focused();
        let hit = |s: &KeyboardShortcut| ui.input_mut(|i| i.consume_shortcut(s));
        // Longer ones first: Ctrl+S also matches Ctrl+Shift+S.
        let mut save = None;
        if hit(&SAVE_AS) {
            save = Some(Cmd::Save(true));
        } else if hit(&SAVE) {
            save = Some(Cmd::Save(false));
        }
        if let Some(c) = save {
            // What's being typed counts: leaving the field commits it.
            if let Some(id) = ui.memory(|m| m.focused()) {
                ui.memory_mut(|m| m.surrender_focus(id));
            }
            cmds.push(c);
        }
        if hit(&OPEN) {
            cmds.push(Cmd::Pick(Want::Open));
        }
        if hit(&CLOSE) {
            cmds.push(Cmd::Close(self.cur));
        }
        if typing {
            return; // text fields have their own undo
        }
        if hit(&REDO) || hit(&REDO_2) {
            cmds.push(Cmd::Redo);
        } else if hit(&UNDO) {
            cmds.push(Cmd::Undo);
        }
        let tool = ui.input(|i| match (i.modifiers.any(), i.key_pressed(Key::R), i.key_pressed(Key::F)) {
            (false, true, _) => Some(Tool::Regions),
            (false, _, true) => Some(Tool::Frames),
            _ => None,
        });
        if let (Some(t), Some(i)) = (tool, self.index(self.cur)) {
            self.docs[i].sel.tool = t;
        }
    }

    fn toolbar(&self, ui: &mut Ui, cmds: &mut Vec<Cmd>) {
        let d = self.index(self.cur).map(|i| &self.docs[i]);
        ui.horizontal_wrapped(|ui| {
            if ui.button("Open…").on_hover_text("Open sprites, or images to make sprites of (Ctrl+O). Dropping files on the window works too.").clicked() {
                cmds.push(Cmd::Pick(Want::Open));
            }
            let on = d.is_some();
            if ui.add_enabled(on, Button::new("Save")).on_hover_text("Save to a file (Ctrl+S)").clicked() {
                cmds.push(Cmd::Save(false));
            }
            if ui.add_enabled(on, Button::new("Save as…")).on_hover_text("Ctrl+Shift+S").clicked() {
                cmds.push(Cmd::Save(true));
            }
            ui.separator();
            if ui.add_enabled(d.is_some_and(|d| d.history.can_undo()), Button::new("Undo")).on_hover_text("Ctrl+Z").clicked() {
                cmds.push(Cmd::Undo);
            }
            if ui.add_enabled(d.is_some_and(|d| d.history.can_redo()), Button::new("Redo")).on_hover_text("Ctrl+Shift+Z").clicked() {
                cmds.push(Cmd::Redo);
            }
            ui.separator();
            if ui.button("Raspberry Pi…").on_hover_text("Open sprites from the Pi, or change which Pi").clicked() {
                cmds.push(Cmd::ShowPi);
            }
            let busy = self.jobs.is_busy("push");
            if ui.add_enabled(on && !busy, theme::primary(if busy { "Sending…" } else { "Send to Pi" })).clicked() {
                cmds.push(Cmd::Push);
            }
        });
    }

    fn status(&mut self, ui: &mut Ui) {
        ui.horizontal(|ui| {
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if let Some(i) = self.index(self.cur) {
                    hint(ui, &self.docs[i].status());
                }
                ui.with_layout(Layout::left_to_right(Align::Center), |ui| {
                    let mut dismiss = false;
                    if let Some(n) = &self.note {
                        if n.error {
                            ui.colored_label(theme::DANGER, "Problem:");
                            dismiss = ui.add(Button::new("×").small()).accessible_name("Dismiss").clicked();
                        }
                        ui.add(egui::Label::new(&n.text).truncate());
                    } else if !self.jobs.idle() {
                        hint(ui, "Working…");
                    }
                    if dismiss {
                        self.note = None;
                    }
                });
            });
        });
    }

    fn welcome(&self, ui: &mut Ui, cmds: &mut Vec<Cmd>) {
        ui.vertical_centered(|ui| {
            ui.add_space((ui.available_height() * 0.32).max(20.0));
            ui.heading("Drop a sprite sheet here");
            ui.label("PNG, GIF, WebP or BMP, or a saved .ppsprite");
            ui.add_space(12.0);
            if ui.add(theme::primary("Open a file…")).clicked() {
                cmds.push(Cmd::Pick(Want::Open));
            }
            if ui.button("Open from the Raspberry Pi…").clicked() {
                cmds.push(Cmd::ShowPi);
            }
        });
    }

    fn panels(&mut self, ui: &mut Ui, now: f64, cmds: &mut Vec<Cmd>) {
        let bar = egui::Frame::side_top_panel(ui.style()).inner_margin(egui::Margin::symmetric(10, 7));
        Panel::top("toolbar").frame(bar).show(ui, |ui| self.toolbar(ui, cmds));
        Panel::bottom("status").frame(bar).show(ui, |ui| self.status(ui));
        let Some(i) = self.index(self.cur) else {
            CentralPanel::default().show(ui, |ui| self.welcome(ui, cmds));
            return;
        };
        let mut edits = Edits::default();
        let table = self.docs[i].table();
        Panel::left("left").default_size(280.0).size_range(230.0..=420.0).resizable(true).show(ui, |ui| {
            ScrollArea::vertical().auto_shrink(false).show(ui, |ui| {
                side::documents(ui, &self.docs, self.cur, cmds);
                let d = &mut self.docs[i];
                Side { id: d.id, doc: d.history.get(), table: &table, sel: &mut d.sel, sheets: &mut self.sheets, edits: &mut edits, cmds }.show(ui);
            });
        });
        let d = &mut self.docs[i];
        let doc = d.history.get();
        let mut problem = None;
        Panel::right("right").default_size(330.0).size_range(290.0..=520.0).resizable(true).show(ui, |ui| {
            let panel = anims::Panel {
                doc,
                of: (d.id, d.history.rev()),
                table: &table,
                sel: &mut d.sel,
                players: &mut d.players,
                playlists: &mut self.playlists,
                sheets: &mut self.sheets,
                edits: &mut edits,
                new_name: &mut self.new_clip,
            };
            problem = panel.show(ui);
        });
        CentralPanel::default().show(ui, |ui| {
            canvas::toolbar(ui, doc, &mut d.sel, &mut d.view);
            if table.count > 0 {
                Panel::bottom("strip").frame(egui::Frame::NONE.inner_margin(egui::Margin { top: 6, ..Default::default() })).show_separator_line(false).show(ui, |ui| {
                    side::strip(ui, doc, &table, &d.sel, &mut self.sheets, &mut edits);
                });
            }
            if let Some(sheet) = d.sel.sheet(doc) {
                let of = (d.id, d.history.rev());
                let (sel, view) = (&mut d.sel, &mut d.view);
                CentralPanel::no_frame().show(ui, |ui| self.canvas.show(ui, of, doc, &table, sheet, sel, view, &mut self.sheets, &mut edits));
            }
        });
        for (tag, f) in edits.0 {
            d.history.edit(&tag, now, f);
        }
        if let Some(p) = problem {
            self.fail(p);
        }
    }

    fn dialogs(&mut self, ui: &mut Ui, now: f64, frame: &eframe::Frame) {
        let Some(mut dialog) = self.dialog.take() else { return };
        let ctx = ui.ctx().clone();
        let mut keep = true;
        let ask = |title: &str, text: &str, buttons: &[&str]| -> Option<usize> {
            let mut hit = None;
            let r = modal(&ctx, "ask").show(&ctx, |ui| {
                ui.set_width(420.0);
                ui.heading(title);
                ui.label(text);
                ui.add_space(8.0);
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    for (i, b) in buttons.iter().enumerate() {
                        let b = if i == 0 { theme::primary(b) } else { Button::new(*b) };
                        if ui.add(b).clicked() {
                            hit = Some(i);
                        }
                    }
                });
            });
            // Escape means the last button, which is always Cancel.
            if r.is_top_modal && ctx.input(|i| i.key_pressed(Key::Escape)) { Some(buttons.len() - 1) } else { hit }
        };
        match &mut dialog {
            Dialog::Slice(s) => match s.show(&ctx, &mut self.sheets, self.typing) {
                Outcome::Open => {}
                Outcome::Cancel => keep = false,
                Outcome::Apply { region, scope, make_idle } => {
                    keep = false;
                    let n = region.count();
                    let id = s.doc;
                    if let Some(d) = self.doc_mut(id) {
                        let mut at = None;
                        d.history.edit("", now, |d| at = Some(d.apply_slice(region, scope, make_idle)));
                        d.sel.region = Some(at);
                        if make_idle && let Some(c) = d.history.get().clips.iter().find(|c| c.name == "idle") {
                            d.sel.pick_clip(c.uid);
                        }
                        self.say(now, format!("Sliced into {}", plural(n, "frame")));
                    }
                }
            },
            Dialog::Pi => keep = self.pi_dialog(&ctx),
            Dialog::Close(id) => {
                let id = *id;
                let name = self.index(id).map(|i| self.docs[i].doc().name.clone()).unwrap_or_default();
                match ask(&format!("Save \"{name}\"?"), "It has changes that aren't saved. Closing it throws them away.", &["Save…", "Don't save", "Cancel"]) {
                    None => {}
                    Some(0) => {
                        keep = false;
                        self.after = After::Close(id);
                        self.save(id, false, frame);
                    }
                    Some(1) => {
                        keep = false;
                        self.close(id);
                    }
                    _ => keep = false,
                }
            }
            Dialog::Quit => {
                let names: Vec<_> = self.docs.iter().filter(|d| d.is_dirty()).map(|d| format!("\"{}\"", d.doc().name)).collect();
                match ask("Quit?", &format!("Unsaved changes in {}.", names.join(", ")), &["Save and quit", "Quit without saving", "Cancel"]) {
                    None => {}
                    Some(0) => {
                        keep = false;
                        self.after = After::Quit;
                        self.carry_on(frame);
                    }
                    Some(1) => self.quitting = true,
                    _ => keep = false,
                }
            }
            Dialog::Dropped(paths) => {
                let name = self.index(self.cur).map(|i| self.docs[i].doc().name.clone()).unwrap_or_default();
                let new = if paths.len() == 1 { "New sprite" } else { "New sprites" };
                let hit = ask(&format!("Add {}", plural(paths.len(), "image")), "Add to the open sprite as more sheets, or make something new?", &[&format!("Add to \"{name}\""), new, "Cancel"]);
                if let Some(h) = hit {
                    keep = false;
                    let paths = std::mem::take(paths);
                    match h {
                        0 => self.jobs.read(Want::Sheets(self.cur), paths),
                        1 => self.jobs.read(Want::Open, paths),
                        _ => {}
                    }
                }
            }
            Dialog::Replace(id, path) => {
                let name = path.file_name().unwrap_or_default().to_string_lossy();
                if let Some(h) = ask("Replace the file?", &format!("There is already a file called {name} here."), &["Replace", "Cancel"]) {
                    keep = false;
                    if h == 0 { self.save_to(*id, path.clone()) } else { self.after = After::Nothing }
                }
            }
            Dialog::Conflict { doc, gone } => {
                let (doc, gone) = (*doc, *gone);
                let hit = if gone {
                    ask("No longer on the Pi", "This sprite was deleted from the Pi since you opened it. Send it as a new one?", &["Send as new", "Cancel"]).map(|h| if h == 0 { 1 } else { 2 })
                } else {
                    ask("Changed on the Pi", "Someone saved this sprite on the Pi since you opened it here. Sending yours replaces their changes.", &["Replace theirs", "Send as new", "Cancel"])
                };
                if let Some(h) = hit {
                    keep = false;
                    if h == 1 && let Some(d) = self.doc_mut(doc) {
                        d.link = None;
                    }
                    if h < 2 {
                        self.push(doc, true);
                    }
                }
            }
            Dialog::Path(want, text) => {
                let mut go = None;
                let r = modal(&ctx, "path").show(&ctx, |ui| {
                    ui.set_width(520.0);
                    let saving = matches!(want, Want::Save(_));
                    ui.heading(if saving { "Save as" } else { "Open" });
                    hint(ui, "This system has no file dialog (install xdg-desktop-portal or zenity to get one), so type the path. Dropping files on the window works too.");
                    let e = ui.add(TextEdit::singleline(text).desired_width(f32::INFINITY)).accessible_name("Path");
                    let enter = e.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if ui.add(theme::primary(if saving { "Save" } else { "Open" })).clicked() || enter {
                            go = Some(true);
                        }
                        if ui.button("Cancel").clicked() {
                            go = Some(false);
                        }
                    });
                });
                if r.is_top_modal && ctx.input(|i| i.key_pressed(Key::Escape)) {
                    go = Some(false);
                }
                if let Some(go) = go {
                    keep = false;
                    let path = PathBuf::from(text.trim());
                    match want.clone() {
                        Want::Save(id) if go => {
                            let path = with_extension(path);
                            if path.exists() {
                                self.dialog = Some(Dialog::Replace(id, path));
                            } else {
                                self.save_to(id, path);
                            }
                        }
                        want if go => self.jobs.read(want, vec![path]),
                        _ => self.after = After::Nothing,
                    }
                }
            }
        }
        if keep && self.dialog.is_none() {
            self.dialog = Some(dialog);
        }
    }

    /// Returns false to close it.
    fn pi_dialog(&mut self, ctx: &egui::Context) -> bool {
        let mut keep = true;
        let r = modal(ctx, "pi").show(ctx, |ui| {
            ui.set_width(460.0);
            ui.heading("Raspberry Pi");
            hint(ui, "The address you open Pixel Pusher at in a browser.");
            let before = self.settings.clone();
            let mut connect = false;
            let listing = self.jobs.is_busy("list");
            ui.horizontal(|ui| {
                let e = ui.add(TextEdit::singleline(&mut self.settings.server).hint_text("raspberrypi.local:8000").desired_width(ui.available_width() - 100.0));
                connect = e.accessible_name("Address of the Pi").lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
                connect |= ui.add_enabled(!listing, Button::new(if listing { "Connecting…" } else { "Connect" })).clicked();
            });
            ui.checkbox(&mut self.settings.any_cert, "Accept a self-signed certificate").on_hover_text("Only for a Pi you set up with HTTPS yourself. Without a checked certificate, anyone on the network could pose as the Pi.");
            if before.server != self.settings.server || before.any_cert != self.settings.any_cert {
                self.listed = None;
            }
            if connect && !listing {
                self.jobs.list(self.pi());
            }
            if let Some(n) = self.note.as_ref().filter(|n| n.error) {
                ui.colored_label(theme::DANGER, &n.text);
            }
            let mut pull = None;
            if let Some((_, sprites)) = &self.listed {
                ui.separator();
                ui.strong(format!("Sprites on it ({})", sprites.len()));
                let busy = self.jobs.is_busy("pull");
                ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                    for s in sprites {
                        ui.push_id(&s.id, |ui| {
                            ui.horizontal(|ui| {
                                if ui.add_enabled(!busy, Button::new("Open")).accessible_name(format!("Open {}", s.name)).clicked() {
                                    pull = Some(s.id.clone());
                                }
                                ui.add(egui::Label::new(&s.name).truncate());
                                hint(ui, &format!("{}, {}", plural(s.frame_count, "frame"), plural(s.clips.len(), "animation")));
                            });
                        });
                    }
                });
            }
            if let Some(id) = pull {
                let base = self.listed.as_ref().map(|l| l.0.as_str());
                let open = self.docs.iter().find(|d| d.link.as_ref().is_some_and(|l| l.sprite == id && Some(l.server.as_str()) == base));
                if let Some(d) = open.filter(|d| d.is_dirty()) {
                    self.cur = d.id;
                    self.note = Some(Note { text: "That sprite is open here with unsaved changes. Send or close it first.".into(), error: true, until: f64::INFINITY });
                } else {
                    let old = open.map(|d| d.id);
                    self.jobs.pull(self.pi(), id);
                    old.into_iter().for_each(|id| self.close(id)); // replaced by the fresh copy
                }
            }
            ui.separator();
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                keep &= !ui.button("Close").clicked();
            });
        });
        keep && !(r.is_top_modal && !self.typing && ctx.input(|i| i.key_pressed(Key::Escape)))
    }

    /// One frame. Separate from eframe so tests can drive it.
    pub fn frame(&mut self, ui: &mut Ui, frame: &eframe::Frame) {
        let now = ui.input(|i| i.time);
        self.sheets.update(ui.ctx());
        for m in self.jobs.poll() {
            self.receive(m, now, frame);
        }
        if let Some(n) = &self.note {
            if n.until <= now {
                self.note = None;
            } else if n.until.is_finite() {
                ui.ctx().request_repaint_after(std::time::Duration::from_secs_f64(n.until - now));
            }
        }
        let files: Vec<PathBuf> = ui.input(|i| i.raw.dropped_files.iter().map(|f| f.path().to_owned()).collect());
        if !files.is_empty() && self.dialog.is_none() {
            self.dropped(files, now);
        }

        let mut cmds = vec![];
        if self.dialog.is_none() {
            self.shortcuts(ui, &mut cmds);
        }
        self.panels(ui, now, &mut cmds);
        self.dialogs(ui, now, frame);
        for c in cmds {
            self.run(c, frame);
        }
        if ui.input(|i| !i.raw.hovered_files.is_empty()) {
            let p = ui.ctx().layer_painter(egui::LayerId::new(egui::Order::Foreground, Id::unique("drop")));
            let r = ui.ctx().content_rect();
            p.rect_filled(r, 0.0, theme::BG.gamma_multiply(0.85));
            p.text(r.center(), egui::Align2::CENTER_CENTER, "Drop to open", egui::FontId::proportional(24.0), theme::ACCENT);
        }
        self.typing = ui.ctx().text_edit_focused();
        self.window(ui.ctx());
    }

    /// The title, and asking before the window closes on unsaved work.
    fn window(&mut self, ctx: &egui::Context) {
        let title = match self.index(self.cur) {
            Some(i) => format!("{}{} - Sprite Studio", self.docs[i].doc().name, if self.docs[i].is_dirty() { " (unsaved)" } else { "" }),
            None => "Sprite Studio".into(),
        };
        if title != self.title {
            ctx.send_viewport_cmd(ViewportCommand::Title(title.clone()));
            self.title = title;
        }
        if ctx.input(|i| i.viewport().close_requested()) && !self.quitting && self.docs.iter().any(Document::is_dirty) {
            ctx.send_viewport_cmd(ViewportCommand::CancelClose);
            self.dialog = Some(Dialog::Quit);
        } else if self.quitting && !ctx.input(|i| i.viewport().close_requested()) {
            ctx.send_viewport_cmd(ViewportCommand::Close);
        }
    }
}

impl eframe::App for Studio {
    fn ui(&mut self, ui: &mut Ui, frame: &mut eframe::Frame) {
        self.frame(ui, frame);
    }
    fn save(&mut self, storage: &mut dyn eframe::Storage) {
        eframe::set_value(storage, eframe::APP_KEY, &self.settings);
    }
}
