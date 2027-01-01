//! Talks to a real backend. Skipped unless SPRITE_TEST_SERVER names one, e.g.
//! `SPRITE_TEST_SERVER=http://localhost:8000 cargo test -p sprite-studio --test pi`
//! It only touches sprites it makes itself.

use sprite_core::doc::{Doc, Sheet};
use sprite_core::geom::{Rect, Region};
use sprite_core::new_id;
use sprite_core::project::Link;
use sprite_studio::sync::{Pi, Push, init};
use std::sync::Arc;

fn sheet(name: &str, w: u32, h: u32) -> Sheet {
    let im = image::RgbaImage::from_fn(w, h, |x, y| image::Rgba([x as u8, y as u8, 77, 255]));
    let mut out = std::io::Cursor::new(vec![]);
    im.write_to(&mut out, image::ImageFormat::Png).unwrap();
    Sheet::from_bytes(new_id().into(), name, out.into_inner().into()).unwrap()
}

fn done(p: Result<Push, String>) -> Link {
    match p {
        Ok(Push::Done(l)) => l,
        other => panic!("{other:?}"),
    }
}

/// Everything but the ids, which the Pi hands out.
fn shape(d: &Doc) -> impl PartialEq + std::fmt::Debug {
    let t = d.table();
    let clips: Vec<_> = d.clips.iter().map(|c| (c.name.clone(), c.fps, c.looping, c.flip, c.steps.iter().map(|s| (t.index_of(s), s.ms)).collect::<Vec<_>>())).collect();
    let regions: Vec<_> = d.regions.iter().map(|r| (r.name.clone(), r.bounds(), r.cols, r.rows, d.sheets.iter().position(|s| s.id == r.sheet))).collect();
    let sheets: Vec<_> = d.sheets.iter().map(|s| (s.name.clone(), s.bytes.clone())).collect();
    (d.name.clone(), d.transparent.clone(), d.anchor.clone(), d.idle_clip.clone(), clips, regions, sheets)
}

#[test]
fn round_trip() {
    let Ok(server) = std::env::var("SPRITE_TEST_SERVER") else { return eprintln!("skipped: SPRITE_TEST_SERVER isn't set") };
    init();
    let pi = Pi::new(&server, false).unwrap();

    // A new sprite with two sheets, timings and a mirrored animation.
    let mut d = Doc::from_sheet("Prüfling 猫 \"1\"", sheet("walk", 64, 16));
    let second = sheet("Zweites \r\nBlatt", 32, 48);
    let mut r = Region::new(&second.id, Rect { x: 1, y: 2, w: 10, h: 12 });
    (r.cols, r.rows, r.gap_x, r.name) = (2, 3, 1, "extra".into());
    d.sheets.push(second);
    d.regions.push(r);
    d.transparent = "#4d4d4d".into();
    let uid = d.add_clip("turn").unwrap();
    let mut steps = d.table().all_steps();
    steps.reverse();
    steps[1].ms = 333;
    let c = d.clip_mut(uid).unwrap();
    (c.steps, c.flip, c.fps, c.looping) = (Arc::new(steps), true, 12.5, false);
    let link = done(pi.push(&d, None, false));
    assert!(pi.list().unwrap().iter().any(|s| s.id == link.sprite && s.frame_count == 10));

    let (back, link2) = pi.pull(&link.sprite).unwrap();
    assert_eq!(link2.version, link.version);
    let clean = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ");
    let (mut a, mut b) = (d.clone(), back.clone());
    a.sheets.iter_mut().chain(b.sheets.iter_mut()).for_each(|s| s.name = clean(&s.name));
    assert_eq!(shape(&a), shape(&b));

    // Drop the first sheet, add another, send again: same sprite, no left-overs.
    let gone = d.sheets[0].id.clone();
    d.remove_sheet(&gone);
    d.sheets.push(sheet("third", 8, 8));
    let link3 = done(pi.push(&d, Some(&link), false));
    assert_eq!(link3.sprite, link.sprite);
    let (back, _) = pi.pull(&link.sprite).unwrap();
    assert_eq!(back.sheets.len(), 2);
    assert_eq!(back.table().count, 6);
    assert_eq!(back.clips.iter().find(|c| c.name == "turn").unwrap().steps.len(), 6);

    // An old link means someone saved in between.
    assert!(matches!(pi.push(&d, Some(&link), false), Ok(Push::Changed)));
    let link4 = done(pi.push(&d, Some(&link3), false));

    // Something the Pi refuses: nothing is left behind, and its words come through.
    let count = pi.list().unwrap().len();
    let mut bad = d.clone();
    bad.clips[0].fps = 1000.0;
    let e = pi.push(&bad, None, false).unwrap_err();
    assert!(e.starts_with("The Pi refused: "), "{e}");
    assert_eq!(pi.list().unwrap().len(), count);

    // Deleted there.
    let agent = ureq::Agent::new_with_defaults();
    agent.delete(format!("{}/api/sprites/{}", pi.base(), link4.sprite)).call().unwrap();
    assert!(matches!(pi.push(&d, Some(&link4), true), Ok(Push::Missing)));
    assert!(pi.pull(&link4.sprite).unwrap_err().contains("no longer"));
}

#[test]
fn failures_are_explained() {
    init();
    for at in ["http://127.0.0.1:9", "http://no-such-host.invalid"] {
        let e = Pi::new(at, false).unwrap().list().unwrap_err();
        assert!(e.starts_with(&format!("Can't reach {at}.")), "{e}");
    }
}

/// `SPRITE_TEST_TLS`: a backend with a self-signed certificate.
#[test]
fn self_signed_only_when_asked() {
    let Ok(server) = std::env::var("SPRITE_TEST_TLS") else { return eprintln!("skipped: SPRITE_TEST_TLS isn't set") };
    init();
    let e = Pi::new(&server, false).unwrap().list().unwrap_err();
    assert!(e.contains("isn't trusted"), "{e}");
    Pi::new(&server, true).unwrap().list().unwrap();
}
