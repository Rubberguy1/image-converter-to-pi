use serde_json::json;
use sprite_core::api::Sprite;
use sprite_core::doc::{Doc, Sheet, SliceScope};
use sprite_core::geom::{Rect, Region};
use sprite_core::history::History;
use sprite_core::project::{self, Link};
use sprite_core::{aseprite, pixels};
use std::io::{Cursor, Write};
use std::sync::Arc;

fn png(w: u32, h: u32) -> Arc<[u8]> {
    let mut out = Cursor::new(vec![]);
    image::RgbaImage::from_pixel(w, h, image::Rgba([9, 8, 7, 255])).write_to(&mut out, image::ImageFormat::Png).unwrap();
    out.into_inner().into()
}
fn sheet(id: &str, w: u32, h: u32) -> Sheet {
    Sheet::from_bytes(id.into(), id, png(w, h)).unwrap()
}
fn sprite() -> Sprite {
    serde_json::from_value(json!({
        "name": "s", "sheets": [{"id": "A", "name": "a"}, {"id": "B", "name": "b"}],
        "regions": [
            {"id": "ra", "sheet": "A", "x": 0, "y": 0, "w": 16, "h": 16, "cols": 4, "rows": 1, "gap_x": 0, "gap_y": 0, "order": "rows"},
            {"id": "rb", "sheet": "B", "x": 0, "y": 0, "w": 16, "h": 16, "cols": 2, "rows": 1, "gap_x": 0, "gap_y": 0, "order": "rows"},
        ],
        "clips": {"attack": {"frames": [4, 5, 4], "fps": 8, "durations": [0, 90, 0], "flip": true}, "walk": {"frames": [0, 3]}},
        "triggers": [{"id": "t1", "event": "music", "clip": "walk", "params": {}}, {"id": "t2", "event": "say", "clip": "attack", "params": {"x": 1}}],
        "idle_clip": "walk", "anchor": "center", "transparent": "none", "version": 7,
    }))
    .unwrap()
}
fn doc() -> Doc {
    Doc::from_api(&sprite(), vec![sheet("A", 64, 16), sheet("B", 32, 16)]).unwrap()
}
fn frames(d: &Doc, clip: &str) -> serde_json::Value {
    d.normalized().to_api(str::to_owned).clips[clip]["frames"].clone()
}

#[test]
fn round_trips_through_the_api_format() {
    let d = doc();
    let p = serde_json::to_value(d.to_api(|s| format!("srv-{s}"))).unwrap();
    assert_eq!(p["clips"]["attack"], json!({"frames": [4, 5, 4], "fps": 8.0, "loop": true, "flip": true, "durations": [0, 90, 0]}));
    assert_eq!(p["clips"]["walk"], json!({"frames": [0, 3], "fps": 6.0, "loop": true, "flip": false, "durations": []}));
    assert_eq!(p["sheets"][1], json!({"id": "srv-B", "name": "B"}));
    assert_eq!(p["regions"][1]["sheet"], "srv-B");
    assert_eq!(p["triggers"][0]["id"], "t2", "say comes before music");
    assert_eq!((&p["idle_clip"], &p["anchor"], &p["transparent"]), (&json!("walk"), &json!("center"), &json!("none")));
    assert!(p.get("version").is_none() && p.get("id").is_none());
}

#[test]
fn animations_follow_their_tiles() {
    let mut d = doc();
    d.regions.remove(0);
    assert_eq!(frames(&d, "attack"), json!([0, 1, 0]));
    assert_eq!(frames(&d, "walk"), json!([]));

    // Shrinking a grid and growing it back loses nothing.
    let mut d = doc();
    d.regions[0].cols = 1;
    assert_eq!(frames(&d, "walk"), json!([0]));
    d.regions[0].cols = 4;
    assert_eq!(frames(&d, "walk"), json!([0, 3]));

    let mut d = doc();
    d.remove_sheet("A");
    assert_eq!((frames(&d, "attack"), d.regions.len(), d.sheets.len()), (json!([0, 1, 0]), 1, 1));
}

#[test]
fn hostile_numbers_are_brought_into_range() {
    let mut sp = sprite();
    sp.regions[0].w = 0;
    sp.regions[0].cols = i64::MAX;
    sp.regions[0].x = -5;
    sp.regions[1].id = "ra".into(); // duplicate
    sp.clips.insert("bad".into(), json!({"frames": [-1, 999_999_999, 0], "fps": 1e9, "durations": [i64::MAX]}));
    sp.clips.insert("worse".into(), json!({"frames": "x"}));
    let d = Doc::from_api(&sp, vec![sheet("A", 64, 16), sheet("B", 32, 16)]).unwrap();
    assert_eq!((d.regions[0].w, d.regions[0].x, d.regions[0].cols), (1, 0, 64));
    assert_ne!(d.regions[0].id, d.regions[1].id);
    let bad = d.clips.iter().find(|c| c.name == "bad").unwrap();
    assert_eq!((bad.fps, bad.steps.len()), (60.0, 1));
    assert!(!d.clips.iter().any(|c| c.name == "worse"));
}

#[test]
fn slicer_scopes() {
    let mut d = doc();
    let grid = |cols| Region { id: "ra".into(), cols, ..Region::new(&"A".into(), Rect { x: 0, y: 0, w: 8, h: 8 }) };
    let id = d.apply_slice(grid(1), SliceScope::Add, false);
    assert_eq!(d.regions.len(), 3);
    assert!(*id != *"ra", "an added region gets its own id");
    d.apply_slice(grid(2), SliceScope::Region, false);
    assert_eq!((d.regions.len(), d.regions[0].cols), (3, 2));
    d.apply_slice(grid(3), SliceScope::Sheet, true);
    assert_eq!(d.regions.iter().map(|r| &*r.id).collect::<Vec<_>>(), ["ra", "rb"]);
    assert_eq!(frames(&d, "idle"), json!([0, 1, 2, 3, 4]));
    assert_eq!(d.idle_clip, "idle");
}

#[test]
fn aseprite_onto_one_sheet_keeps_the_other() {
    let json = json!({"frames": (0..4).map(|i| json!({"frame": {"x": i * 16, "y": 0, "w": 16, "h": 16}, "duration": 100})).collect::<Vec<_>>(),
        "meta": {"frameTags": [{"name": "hop", "from": 1, "to": 2, "direction": "forward"}]}});
    let mut d = doc();
    d.apply_aseprite(&"A".into(), &aseprite::parse(&json).unwrap()).unwrap();
    assert_eq!(frames(&d, "attack"), json!([0, 1, 0]));
    assert_eq!(frames(&d, "hop"), json!([3, 4]));
    assert!(!d.clips.iter().any(|c| c.name == "walk"), "it only used replaced tiles");
    assert_eq!(d.idle_clip, "attack");
    for bad in [json!(null), json!({}), json!({"frames": []}), json!({"frames": [1]}), json!({"frames": [{"rotated": true, "frame": {}}]})] {
        assert!(aseprite::parse(&bad).is_err());
    }
}

#[test]
fn clips_rename_and_remove() {
    let mut d = doc();
    let walk = d.clips[1].uid;
    assert!(d.rename_clip(walk, "attack").is_err());
    d.rename_clip(walk, " st roll!").unwrap();
    assert_eq!((d.clips[1].name.as_str(), d.idle_clip.as_str(), &d.triggers[0]["clip"]), ("stroll", "stroll", &json!("stroll")));
    d.rename_clip(walk, "??").unwrap();
    assert_eq!(d.clips[1].name, "stroll");
    d.remove_clip(walk);
    assert_eq!((d.idle_clip.as_str(), d.triggers.len()), ("attack", 1));
    assert_eq!(d.add_clip("attack"), Some(d.clips[0].uid));
    assert_eq!(d.add_clip("!"), None);
}

#[test]
fn undo_redo_and_saved_state() {
    let mut h = History::new(0);
    h.edit("", 0.0, |n| *n = 0);
    assert!(!h.can_undo() && !h.is_dirty());
    for (i, n) in [1, 2, 3].iter().enumerate() {
        h.edit("drag", i as f64 * 0.1, |v| *v = *n);
    }
    assert_eq!((*h.get(), h.is_dirty()), (3, true));
    let sent = h.rev();
    h.edit("drag", 0.35, |v| *v = 4); // while saving
    h.mark_saved(sent);
    assert!(h.is_dirty());
    h.undo();
    assert_eq!((*h.get(), h.is_dirty()), (0, true));
    h.redo();
    assert_eq!(*h.get(), 4);
    let saved = h.rev();
    h.mark_saved(saved);
    h.edit("drag", 0.4, |v| *v = 5); // must not merge into the saved state
    h.undo();
    assert_eq!((*h.get(), h.is_dirty()), (4, false));
}

#[test]
fn project_files_round_trip() {
    let dir = std::env::temp_dir().join(format!("sprite-core-{}", sprite_core::new_id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("a.ppsprite");
    let link = Link { server: "http://pi".into(), sprite: "x".into(), version: 3, sheets: vec![("A".into(), "1".into())] };
    let d = doc();
    project::save(&path, &d, Some(&link)).unwrap();
    project::save(&path, &d, Some(&link)).unwrap(); // over the old one
    let (back, l) = project::load(&path).unwrap();
    assert_eq!(l.unwrap(), link);
    assert_eq!(serde_json::to_value(back.to_api(str::to_owned)).unwrap(), serde_json::to_value(d.to_api(str::to_owned)).unwrap());
    assert_eq!(back.sheets, d.sheets);
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1, "no temporary file left");
    assert!(project::save(&dir.join("no/such/dir.ppsprite"), &d, None).is_err());
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn damaged_projects_are_refused() {
    assert!(project::read(Cursor::new(b"nope")).is_err());
    let zip = |json: &str| {
        let mut z = zip::ZipWriter::new(Cursor::new(vec![]));
        z.start_file("sprite.json", zip::write::SimpleFileOptions::default()).unwrap();
        z.write_all(json.as_bytes()).unwrap();
        z.finish().unwrap()
    };
    let err = |json: &str| project::read(zip(json)).err().unwrap();
    assert!(err("{").contains("sprite.json"));
    assert!(err(r#"{"format": 99}"#).contains("newer version"));
    assert!(err(r#"{"format": 1, "files": ["../../etc/passwd"], "sprite": {"sheets": [{"id": "a"}]}}"#).contains("has no"));
    assert!(err(r#"{"format": 1, "files": [], "sprite": {"sheets": [{"id": "a"}]}}"#).contains("damaged"));
}

#[test]
fn oversized_and_non_images_are_refused() {
    assert!(pixels::probe(b"hello").is_err());
    assert_eq!(pixels::probe(&png(3, 5)).unwrap(), (3, 5, "png"));
    // A PNG header claiming 60000×60000 is refused before decoding.
    let mut big = png(3, 5).to_vec();
    big[16..24].copy_from_slice(&[0, 0, 0xea, 0x60, 0, 0, 0xea, 0x60]);
    let crc = { let mut c = 0xffff_ffffu32; for b in &big[12..29] { c ^= u32::from(*b); for _ in 0..8 { c = if c & 1 == 1 { c >> 1 ^ 0xedb8_8320 } else { c >> 1 }; } } !c };
    big[29..33].copy_from_slice(&crc.to_be_bytes());
    assert!(pixels::decode(&big).unwrap_err().contains("too large"));
}

#[test]
fn a_fresh_sheet_is_sliced_by_a_guess() {
    let d = Doc::from_sheet("hero", sheet("A", 64, 16));
    assert_eq!((d.regions[0].w, d.regions[0].cols, d.clips[0].steps.len()), (16, 4, 4));
    let d = Doc::from_sheet("odd", sheet("A", 7, 5));
    assert_eq!((d.regions[0].w, d.regions[0].h, d.clips[0].steps.len()), (7, 5, 1));
}
