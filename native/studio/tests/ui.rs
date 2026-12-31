//! Drives the whole window without a screen: clicks, drags and keys in, the
//! sprite's state out.

use eframe::egui::{Event, Key, Modifiers, PointerButton, Pos2, vec2};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;
use sprite_core::doc::Doc;
use sprite_core::project;
use sprite_studio::app::Studio;
use sprite_studio::document::Tool;
use std::path::PathBuf;
use std::time::{Duration, Instant};

type H = Harness<'static, Studio>;

/// A strip of `n` differently coloured 16×16 tiles.
fn strip(n: u32) -> Vec<u8> {
    let im = image::RgbaImage::from_fn(16 * n, 16, |x, y| {
        let t = (x / 16) as u8;
        if (x % 16).min(y) < 2 { image::Rgba([0, 0, 0, 0]) } else { image::Rgba([40 * t, 255 - 30 * t, 90, 255]) }
    });
    let mut out = std::io::Cursor::new(vec![]);
    im.write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner()
}

fn tmp(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("sprite-studio-test-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    dir.join(name)
}

fn start(files: Vec<PathBuf>) -> H {
    Harness::builder().with_size(vec2(1280.0, 800.0)).with_step_dt(1.0 / 60.0).build_eframe(|cc| Studio::new(cc, files))
}

/// Step until background work has led to `done`.
fn wait(h: &mut H, what: &str, done: impl Fn(&Studio) -> bool) {
    let t = Instant::now();
    while !done(h.state()) {
        assert!(t.elapsed() < Duration::from_secs(20), "timed out waiting for {what}; message: {:?}", h.state().message());
        std::thread::sleep(Duration::from_millis(5));
        h.step();
    }
    h.run_steps(3);
}

fn open_strip(name: &str) -> H {
    let f = tmp(name);
    std::fs::write(&f, strip(4)).unwrap();
    let mut h = start(vec![f]);
    wait(&mut h, "the sheet", |s| s.docs.len() == 1 && s.jobs.idle());
    h
}

fn doc(h: &H) -> &Doc {
    let s = h.state();
    s.docs[s.index(s.cur).unwrap()].doc()
}
/// The frame numbers of an animation.
fn frames(h: &H, name: &str) -> Vec<usize> {
    let d = doc(h);
    let t = d.table();
    d.clips.iter().find(|c| c.name == name).unwrap().steps.iter().map(|s| t.index_of(s).unwrap()).collect()
}
fn click(h: &mut H, label: &str) {
    h.get_by_label(label).scroll_to_me();
    h.run_steps(30);
    h.get_by_label(label).click();
    h.run_steps(3);
}
fn key(h: &mut H, m: Modifiers, k: Key) {
    h.key_press_modifiers(m, k);
    h.run_steps(3);
}
fn button(h: &mut H, at: Pos2, pressed: bool) {
    h.event(Event::PointerButton { pos: at, button: PointerButton::Primary, pressed, modifiers: Modifiers::NONE });
    h.step();
}
fn drag(h: &mut H, a: Pos2, b: Pos2) {
    h.hover_at(a);
    h.step();
    button(h, a, true);
    for i in 1..=4 {
        h.hover_at(a + (b - a) * (i as f32 / 4.0));
        h.step();
    }
    button(h, b, false);
    h.run_steps(2);
}
fn canvas_at(h: &H, x: f32, y: f32) -> Pos2 {
    let s = h.state();
    s.docs[s.index(s.cur).unwrap()].view.to_screen(x, y)
}
/// Replace what's in a field and leave it.
fn set_field(h: &mut H, label: &str, text: &str) {
    h.get_by_label(label).scroll_to_me();
    h.run_steps(30);
    h.get_by_label(label).click();
    h.run_steps(2);
    h.key_press_modifiers(Modifiers::COMMAND, Key::A);
    h.step();
    h.event(Event::Text(text.into()));
    h.step();
    h.key_press(Key::Enter);
    h.run_steps(3);
}

#[test]
fn starts_empty_and_opens_a_sheet() {
    let mut h = start(vec![]);
    h.run_steps(2);
    assert!(h.query_by_label("Drop a sprite sheet here").is_some());

    let h = open_strip("open.png");
    assert_eq!(doc(&h).name, "open");
    assert_eq!(doc(&h).table().count, 4);
    assert_eq!(frames(&h, "idle"), [0, 1, 2, 3]);
    assert!(h.state().docs[0].is_dirty());
}

#[test]
fn a_bad_file_is_explained() {
    let f = tmp("notes.png");
    std::fs::write(&f, b"not a picture").unwrap();
    let mut h = start(vec![f]);
    wait(&mut h, "the error", |s| s.message().is_some());
    assert!(h.state().message().unwrap().starts_with("notes.png: "), "{:?}", h.state().message());
    assert!(h.state().docs.is_empty());
    click(&mut h, "Dismiss");
    assert_eq!(h.state().message(), None);
}

#[test]
fn builds_an_animation_and_undoes_it() {
    let mut h = open_strip("anim.png");
    click(&mut h, "wave");
    assert!(frames(&h, "wave").is_empty());
    assert_eq!(h.state().docs[0].sel.tool, Tool::Frames);

    // Two from the strip, one from the sheet.
    click(&mut h, "Frame 2");
    click(&mut h, "Frame 0");
    let at = canvas_at(&h, 3.0 * 16.0 + 8.0, 8.0);
    h.hover_at(at);
    h.step();
    button(&mut h, at, true);
    button(&mut h, at, false);
    h.run_steps(2);
    assert_eq!(frames(&h, "wave"), [2, 0, 3]);

    // Select the first, hold it, move it right by keys, delete it.
    click(&mut h, "1: frame 2");
    set_field(&mut h, "Frame duration", "250");
    let steps = |h: &H| doc(h).clips.iter().find(|c| c.name == "wave").unwrap().steps.iter().map(|s| s.ms).collect::<Vec<_>>();
    assert_eq!(steps(&h), [250, 0, 0]);
    click(&mut h, "1: frame 2");
    key(&mut h, Modifiers::ALT, Key::ArrowRight);
    assert_eq!((frames(&h, "wave"), steps(&h)), (vec![0, 2, 3], vec![0, 250, 0]));
    key(&mut h, Modifiers::NONE, Key::Delete);
    assert_eq!(frames(&h, "wave"), [0, 3]);

    // Drag the last before the first.
    let (a, b) = (h.get_by_label("2: frame 3").rect().center(), h.get_by_label("1: frame 0").rect().center());
    drag(&mut h, a, b);
    assert_eq!(frames(&h, "wave"), [3, 0]);

    click(&mut h, "All frames");
    click(&mut h, "Ping-pong");
    assert_eq!(frames(&h, "wave"), [0, 1, 2, 3, 2, 1]);

    let seen = [vec![0, 1, 2, 3], vec![3, 0], vec![0, 3], vec![0, 2, 3]];
    for want in seen {
        key(&mut h, Modifiers::COMMAND, Key::Z);
        assert_eq!(frames(&h, "wave"), want);
    }
    key(&mut h, Modifiers::COMMAND | Modifiers::SHIFT, Key::Z);
    assert_eq!(frames(&h, "wave"), [0, 3]);
    click(&mut h, "Redo");
    assert_eq!(frames(&h, "wave"), [3, 0]);
}

#[test]
fn names_commit_when_left_and_refuse_duplicates() {
    let mut h = open_strip("names.png");
    click(&mut h, "talk");
    set_field(&mut h, "Name of talk", "ch at!");
    let names = |h: &H| doc(h).clips.iter().map(|c| c.name.clone()).collect::<Vec<_>>();
    assert_eq!(names(&h), ["idle", "chat"]);
    assert_eq!(doc(&h).triggers[0]["clip"], "chat"); // the rule follows the rename

    set_field(&mut h, "Name of chat", "idle");
    assert_eq!(names(&h), ["idle", "chat"]);
    assert!(h.state().message().unwrap().contains("already"));

    // Escape puts the old name back.
    h.get_by_label("Sprite name").click();
    h.run_steps(2);
    h.event(Event::Text("zzz".into()));
    h.step();
    key(&mut h, Modifiers::NONE, Key::Escape);
    assert_eq!(doc(&h).name, "names");

    // Ctrl+Z while typing belongs to the text, not the sprite.
    let rev = h.state().docs[0].history.rev();
    h.get_by_label("New animation name").click();
    h.run_steps(2);
    h.event(Event::Text("ab".into()));
    h.step();
    key(&mut h, Modifiers::COMMAND, Key::Z);
    assert_eq!(h.state().docs[0].history.rev(), rev);
}

#[test]
fn regions_are_drawn_moved_resized_and_nudged() {
    let mut h = open_strip("regions.png");
    click(&mut h, "Regions");
    click(&mut h, "Remove region");
    assert_eq!(doc(&h).regions.len(), 0);

    let (a, b) = (canvas_at(&h, 2.5, 3.5), canvas_at(&h, 11.5, 12.5));
    drag(&mut h, a, b);
    let r = |h: &H| { let r = &doc(h).regions[0]; [r.x, r.y, r.w, r.h] };
    assert_eq!(r(&h), [2, 3, 10, 10]);

    let (a, b) = (canvas_at(&h, 7.0, 7.0), canvas_at(&h, 27.0, 6.0));
    drag(&mut h, a, b);
    assert_eq!(r(&h), [22, 2, 10, 10]);

    // Its bottom-right corner; the sheet's edge stops it.
    let (a, b) = (canvas_at(&h, 32.0, 12.0), canvas_at(&h, 40.0, 90.0));
    drag(&mut h, a, b);
    assert_eq!(r(&h), [22, 2, 18, 14]);

    key(&mut h, Modifiers::NONE, Key::ArrowLeft);
    key(&mut h, Modifiers::SHIFT, Key::ArrowLeft);
    assert_eq!(r(&h), [13, 2, 18, 14]);
    key(&mut h, Modifiers::COMMAND, Key::Z);
    assert_eq!(r(&h), [22, 2, 18, 14]); // both nudges are one step

    set_field(&mut h, "columns", "2");
    assert_eq!(doc(&h).table().count, 2);
    set_field(&mut h, "columns", "9999");
    assert_eq!(doc(&h).regions[0].cols, 256);
}

#[test]
fn slices_and_keeps_animations_on_their_tiles() {
    let mut h = open_strip("slice.png");
    click(&mut h, "Slice into frames…");
    assert!(h.query_by_label("Slice \"slice\"").is_some());
    set_field(&mut h, "Width", "8");
    click(&mut h, "Fit Columns");
    click(&mut h, "Slice");
    assert_eq!(doc(&h).table().count, 8);
    assert_eq!(frames(&h, "idle"), [0, 1, 2, 3]);

    // Escape in a number leaves the number; the next one closes the slicer.
    click(&mut h, "Slice into frames…");
    h.get_by_label("Rows").click();
    h.run_steps(2);
    key(&mut h, Modifiers::NONE, Key::Escape);
    assert!(h.query_by_label("Slice \"slice\"").is_some());
    key(&mut h, Modifiers::NONE, Key::Escape);
    assert!(h.query_by_label("Slice \"slice\"").is_none());
}

#[test]
fn saves_and_reopens_a_project() {
    let mut h = open_strip("buddy.png");
    set_field(&mut h, "Sprite name", "Buddy");
    let path = tmp("buddy.ppsprite");
    let id = h.state().cur;
    h.state_mut().save_to(id, path.clone());
    wait(&mut h, "the save", |s| s.jobs.idle());
    assert!(!h.state().docs[0].is_dirty());
    click(&mut h, "talk");
    assert!(h.state().docs[0].is_dirty());
    click(&mut h, "Undo");
    assert!(!h.state().docs[0].is_dirty()); // back to what's in the file

    // Ctrl+S takes along what's still being typed.
    h.get_by_label("Sprite name").click();
    h.run_steps(2);
    h.key_press_modifiers(Modifiers::COMMAND, Key::A);
    h.step();
    h.event(Event::Text("Pal".into()));
    h.step();
    key(&mut h, Modifiers::COMMAND, Key::S);
    wait(&mut h, "the save", |s| s.jobs.idle());
    assert_eq!(project::load(&path).unwrap().0.name, "Pal");

    let mut h = start(vec![path]);
    wait(&mut h, "the project", |s| s.docs.len() == 1);
    assert_eq!(doc(&h).name, "Pal");
    assert!(!h.state().docs[0].is_dirty());
}

#[test]
fn closing_unsaved_work_asks() {
    let mut h = open_strip("close.png");
    click(&mut h, "Close close");
    assert!(h.query_by_label("Save \"close\"?").is_some());
    click(&mut h, "Cancel");
    assert_eq!(h.state().docs.len(), 1);
    click(&mut h, "Close close");
    click(&mut h, "Don't save");
    assert!(h.state().docs.is_empty());
    assert!(h.query_by_label("Drop a sprite sheet here").is_some());
}

#[test]
fn zoom_keeps_the_point_under_the_pointer() {
    let mut h = open_strip("zoom.png");
    let at = canvas_at(&h, 40.0, 4.0);
    h.hover_at(at);
    h.step();
    let before = h.state().docs[0].view.zoom;
    h.event(Event::MouseWheel { unit: eframe::egui::MouseWheelUnit::Point, delta: vec2(0.0, 120.0), modifiers: Modifiers::NONE, phase: eframe::egui::TouchPhase::Move, source: eframe::egui::MouseWheelSource::Wheel });
    h.run_steps(30);
    let v = &h.state().docs[0].view;
    assert!(v.zoom > before * 1.2, "{} → {}", before, v.zoom);
    assert!((v.to_screen(40.0, 4.0) - at).length() < 0.5);
}

/// Nothing changes: nothing should be drawn. A paused or still sprite must not
/// keep the computer busy.
#[test]
fn rests_when_nothing_moves() {
    let mut h = open_strip("rest.png");
    click(&mut h, "Pause");
    h.remove_cursor();
    // The note about the guess goes away after 6 s; then all is quiet.
    h.run_steps(500);
    let wait = h.output().viewport_output.values().map(|v| v.repaint_delay).min().unwrap();
    assert!(wait > Duration::from_secs(3600), "asks to be redrawn in {wait:?}");
}

/// 65,536 frames, all in one playing animation: a frame must stay well inside a
/// screen refresh even in a debug build.
#[test]
fn a_huge_tileset_stays_quick() {
    let f = tmp("huge.png");
    let im = image::RgbaImage::from_fn(2048, 2048, |x, y| image::Rgba([(x / 8) as u8, (y / 8) as u8, 99, 255]));
    im.save(&f).unwrap();
    let mut h = start(vec![f]);
    wait(&mut h, "the sheet", |s| s.docs.len() == 1 && s.jobs.idle());
    click(&mut h, "Slice into frames…");
    set_field(&mut h, "Width", "8");
    set_field(&mut h, "Height", "8");
    click(&mut h, "Fit Columns");
    click(&mut h, "Fit Rows");
    click(&mut h, "Set \"idle\" to all frames");
    click(&mut h, "Slice");
    assert_eq!((doc(&h).table().count, frames(&h, "idle").len()), (65_536, 65_536));
    let time = |h: &mut H, what: &str, n: u32, mut f: Box<dyn FnMut(&mut H, u32)>| {
        let t = Instant::now();
        for i in 0..n {
            f(h, i);
            h.step();
        }
        let ms = t.elapsed().as_secs_f64() * 1000.0 / f64::from(n);
        println!("{what}: {ms:.2} ms a frame");
        ms
    };
    let playing = time(&mut h, "playing", 60, Box::new(|_, _| {}));
    let at = canvas_at(&h, 1024.0, 1024.0);
    let zooming = time(&mut h, "zooming", 60, Box::new(move |h, i| {
        h.hover_at(at);
        let d = if i < 30 { 60.0 } else { -60.0 };
        h.event(Event::MouseWheel { unit: eframe::egui::MouseWheelUnit::Point, delta: vec2(0.0, d), modifiers: Modifiers::NONE, phase: eframe::egui::TouchPhase::Move, source: eframe::egui::MouseWheelSource::Wheel });
    }));
    click(&mut h, "Regions");
    let editing = time(&mut h, "changing a field", 10, Box::new(|h, i| set_field(h, "padding x", &(i % 2).to_string())));
    assert!(playing < 50.0 && zooming < 80.0, "{playing} {zooming} {editing}");
}
