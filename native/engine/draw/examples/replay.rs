//! Draws a scene at given moments, for backend/tests/test_engine_scenes.py, which holds
//! the result against what the app draws.
//!
//! Reads lines of JSON: `{"size": [w, h]}` first, then `{"update": {...}, "bytes": n}`
//! followed by n bytes, or `{"now": seconds, "local": {...}}`, which answers with the
//! picture (RGB) and a line that says what's going on.

use std::{
    error::Error,
    io::{self, BufRead, Read, Write},
    time::Duration,
};

use pixel_draw::{Layout, Local, Stage, Update};
use serde::Deserialize;
use serde_json::{json, value::RawValue};

#[derive(Deserialize)]
struct Line<'a> {
    size: Option<(usize, usize)>,
    #[serde(borrow)]
    update: Option<&'a RawValue>,
    #[serde(default)]
    bytes: usize,
    #[serde(default)]
    now: f64,
    #[serde(default)]
    local: Local,
    #[serde(default)]
    alone: bool,
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut from = io::stdin().lock();
    let mut to = io::stdout().lock();
    let mut stage = None;
    let mut text = String::new();
    while from.read_line(&mut text)? > 0 {
        let line: Line = serde_json::from_str(&text)?;
        if let Some((panel_width, panel_height)) = line.size {
            stage = Some(Stage::new(Layout {
                panel_width,
                panel_height,
                wide: 1,
                tall: 1,
                chain: 1,
                parallel: 1,
                orientation: 0,
                cells: vec![],
            }));
        } else if let Some(stage) = &mut stage {
            if let Some(update) = line.update {
                let mut bytes = vec![0; line.bytes];
                from.read_exact(&mut bytes)?;
                stage.update_scene(Update::parse(update.get().as_bytes(), &bytes)?);
            } else if line.alone {
                stage.leave_scene_alone();
            } else {
                let mut picture = stage.output();
                let now = Duration::from_secs_f64(line.now);
                let next = stage.draw(now, &line.local, &mut picture);
                to.write_all(&picture.rgb)?;
                let next = next.map(|n| n.as_secs_f64());
                writeln!(
                    to,
                    "{}",
                    json!({"next": next, "scene": stage.scene_status()})
                )?;
                to.flush()?;
            }
        }
        text.clear();
    }
    Ok(())
}
