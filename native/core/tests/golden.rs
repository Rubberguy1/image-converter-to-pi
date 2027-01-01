//! Runs `testdata/sprite-golden.json`, which the backend's and the browser
//! studio's tests run too.

use serde_json::Value;
use sprite_core::geom::{Order, Rect, Region, anchor_offset};
use sprite_core::{aseprite, pixels, timing};

fn golden(section: &str) -> Vec<Value> {
    let all: Value = serde_json::from_str(include_str!("../../../testdata/sprite-golden.json")).unwrap();
    all[section].as_array().unwrap().clone()
}
fn ints(v: &Value) -> Vec<i64> {
    v.as_array().unwrap().iter().map(|n| n.as_i64().unwrap()).collect()
}
fn region(v: &[u32]) -> Region {
    let r = Region::new(&"".into(), Rect { x: v[0], y: v[1], w: v[2], h: v[3] });
    Region { cols: v[4], rows: v[5], gap_x: v[6], gap_y: v[7], ..r }
}
fn values(r: &Region) -> Vec<i64> {
    [r.x, r.y, r.w, r.h, r.cols, r.rows, r.gap_x, r.gap_y].map(i64::from).to_vec()
}
fn list(v: &Value) -> Vec<u32> {
    ints(v).iter().map(|n| *n as u32).collect()
}

#[test]
fn cells() {
    for c in golden("cells") {
        let v = ["x", "y", "w", "h", "cols", "rows", "gap_x", "gap_y"].map(|k| c["region"][k].as_u64().unwrap() as u32);
        let order = if c["region"]["order"] == "cols" { Order::Cols } else { Order::Rows };
        let r = Region { order, ..region(&v) };
        for (i, want) in c["rects"].as_array().unwrap().iter().enumerate() {
            let (col, row) = r.col_row(i);
            let b = r.cell(col, row);
            assert_eq!([b.x, b.y, b.w, b.h].to_vec(), list(want));
            assert_eq!(r.number(col, row), i);
            assert_eq!(r.tile_at(b.x as f32 + 0.5, b.y as f32 + 0.5), Some((col, row)));
        }
    }
}

#[test]
fn fitted() {
    for c in golden("fitted") {
        let s = list(&c["sheet"]);
        assert_eq!(values(&region(&list(&c["region"])).fitted(s[0], s[1])), ints(&c["want"]), "{}", c["why"]);
    }
}

#[test]
fn anchor() {
    for c in golden("anchor") {
        let (b, f) = (list(&c["box"]), list(&c["frame"]));
        let (x, y) = anchor_offset(c["anchor"].as_str().unwrap(), b[0], b[1], f[0], f[1]);
        assert_eq!(vec![i64::from(x), i64::from(y)], ints(&c["want"]), "{c}");
    }
}

#[test]
fn play_at() {
    for c in golden("timing") {
        let mut ms = list(&c["durations"]);
        ms.resize(c["frames"].as_u64().unwrap() as usize, 0);
        let play = |t| timing::play_at(ms.iter().copied(), c["fps"].as_f64().unwrap(), c["loop"] == true, t);
        for at in c["at"].as_array().unwrap() {
            let (t, want) = (at[0].as_f64().unwrap(), at[1].as_u64().unwrap() as usize);
            let (index, next) = play(t);
            assert_eq!(index, want, "{} at {t}", c["why"]);
            if let Some(next) = next {
                assert_ne!(play(t + next + 1e-6).0, want, "{} next at {t}", c["why"]);
            }
        }
    }
}

#[test]
fn key() {
    let bytes = |v: &Value| -> Vec<u8> {
        v.as_array().unwrap().iter().flat_map(|p| u32::from_str_radix(p.as_str().unwrap(), 16).unwrap().to_be_bytes()).collect()
    };
    for c in golden("key") {
        let mut px = bytes(&c["in"]);
        pixels::key(&mut px, c["transparent"].as_str().unwrap());
        assert_eq!(px, bytes(&c["want"]), "{}", c["why"]);
    }
}

#[test]
fn aseprite_import() {
    for c in golden("aseprite") {
        let got = aseprite::parse(&c["json"]).unwrap();
        let want: Vec<_> = c["regions"].as_array().unwrap().iter().map(ints).collect();
        assert_eq!(got.regions.iter().map(values).collect::<Vec<_>>(), want, "{}", c["why"]);
        let want: Vec<_> = c["clips"]
            .as_array()
            .unwrap()
            .iter()
            .map(|w| aseprite::ImportClip {
                name: w["name"].as_str().unwrap().into(),
                frames: ints(&w["frames"]).iter().map(|n| *n as usize).collect(),
                fps: w["fps"].as_f64().unwrap(),
                durations: list(&w["durations"]),
            })
            .collect();
        assert_eq!(got.clips, want, "{}", c["why"]);
    }
}
