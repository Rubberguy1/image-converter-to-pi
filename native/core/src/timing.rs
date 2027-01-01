//! Which frame of an animation shows when. `ms` holds each frame's own duration;
//! 0 means the animation's fps. Times are milliseconds.

fn frame_ms(ms: u32, fps: f64) -> f64 {
    if ms > 0 { f64::from(ms) } else { 1000.0 / fps.max(0.5) }
}

/// When frame `i` starts.
pub fn frame_start(ms: impl Iterator<Item = u32>, i: usize, fps: f64) -> f64 {
    ms.take(i).map(|d| frame_ms(d, fps)).sum()
}

/// The frame showing `t` ms after the start, and in how many ms that changes
/// (`None`: never). An animation that doesn't loop holds its last frame.
pub fn play_at(ms: impl Iterator<Item = u32> + Clone, fps: f64, looping: bool, mut t: f64) -> (usize, Option<f64>) {
    let n = ms.clone().count();
    if n <= 1 {
        return (0, None);
    }
    if ms.clone().all(|d| d == 0) {
        let fps = fps.max(0.5);
        let step = (t / 1000.0 * fps).floor();
        if !looping && step >= (n - 1) as f64 {
            return (n - 1, None);
        }
        return (step as usize % n, Some((step + 1.0) * 1000.0 / fps - t));
    }
    if looping {
        t %= frame_start(ms.clone(), n, fps);
    }
    for (i, d) in ms.enumerate() {
        t -= frame_ms(d, fps);
        if t < 0.0 {
            return (i, (looping || i < n - 1).then_some(-t));
        }
    }
    (n - 1, None)
}
