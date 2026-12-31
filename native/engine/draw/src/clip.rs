use std::time::Duration;

/// No frame is shown for less than this, however short the file says it is.
const SHORTEST: Duration = Duration::from_millis(20);

/// One picture, or several that play in a loop.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Clip {
    pub width: usize,
    pub height: usize,
    frames: Vec<u8>,
    /// When each frame ends, counted from the start of the loop.
    ends: Vec<Duration>,
}

impl Clip {
    /// `frames` is one RGB picture after another. None if the sizes don't add up.
    pub fn new(width: usize, height: usize, durations_ms: &[u32], frames: Vec<u8>) -> Option<Self> {
        let expected = width
            .checked_mul(height)?
            .checked_mul(3)?
            .checked_mul(durations_ms.len())?;
        if expected == 0 || frames.len() != expected {
            return None;
        }
        let ends = durations_ms.iter().scan(Duration::ZERO, |end, &ms| {
            *end += Duration::from_millis(ms.into()).max(SHORTEST);
            Some(*end)
        });
        Some(Self {
            width,
            height,
            ends: ends.collect(),
            frames,
        })
    }

    /// The picture `elapsed` after the start, and how long until the next one (None
    /// if there is only one).
    pub fn at(&self, elapsed: Duration) -> (&[u8], Option<Duration>) {
        let size = self.width * self.height * 3;
        if self.ends.len() == 1 {
            return (&self.frames, None);
        }
        let total = self.ends[self.ends.len() - 1];
        let elapsed = Duration::from_nanos((elapsed.as_nanos() % total.as_nanos()) as u64);
        let index = self.ends.partition_point(|end| *end <= elapsed);
        (
            &self.frames[index * size..][..size],
            Some(self.ends[index] - elapsed),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MS: Duration = Duration::from_millis(1);

    #[test]
    fn plays_in_a_loop() {
        let clip = Clip::new(1, 1, &[100, 5, 50], vec![1, 1, 1, 2, 2, 2, 3, 3, 3]).unwrap();
        let at = |ms: u32| {
            let (rgb, next) = clip.at(MS * ms);
            (rgb[0], next.unwrap().as_millis())
        };
        assert_eq!(at(0), (1, 100));
        assert_eq!(at(99), (1, 1));
        assert_eq!(at(100), (2, 20)); // 5 ms is too short, so 20
        assert_eq!(at(120), (3, 50));
        assert_eq!(at(170), (1, 100));
        assert_eq!(at(170 * 100_000 + 125), (3, 45));
    }

    #[test]
    fn a_single_picture_never_changes() {
        let clip = Clip::new(1, 1, &[100], vec![7; 3]).unwrap();
        assert_eq!(clip.at(MS * 5000), (&[7u8; 3][..], None));
    }

    #[test]
    fn refuses_sizes_that_do_not_add_up() {
        assert!(Clip::new(1, 1, &[10, 10], vec![0; 3]).is_none());
        assert!(Clip::new(1, 1, &[], vec![]).is_none());
        assert!(Clip::new(0, 5, &[10], vec![]).is_none());
        assert!(Clip::new(usize::MAX, 2, &[10], vec![0; 3]).is_none());
    }
}
