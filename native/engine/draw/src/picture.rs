/// An RGB picture, three bytes per pixel, rows from the top.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Picture {
    pub width: usize,
    pub height: usize,
    pub rgb: Vec<u8>,
}

/// A picture with transparency (RGBA) to lay over another one.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Overlay {
    pub width: usize,
    pub height: usize,
    pub rgba: Vec<u8>,
}

impl Picture {
    pub fn new(width: usize, height: usize) -> Self {
        Self {
            width,
            height,
            rgb: vec![0; width * height * 3],
        }
    }

    pub fn clear(&mut self) {
        self.rgb.fill(0);
    }

    pub fn set(&mut self, x: usize, y: usize, color: [u8; 3]) {
        if x < self.width && y < self.height {
            let at = (y * self.width + x) * 3;
            self.rgb[at..at + 3].copy_from_slice(&color);
        }
    }

    /// Copies `rgb` into the top left corner. What doesn't fit is cut off, what it
    /// doesn't reach stays as it was.
    pub fn copy(&mut self, width: usize, height: usize, rgb: &[u8]) {
        if (width, height) == (self.width, self.height) {
            self.rgb.copy_from_slice(rgb);
            return;
        }
        let bytes = width.min(self.width) * 3;
        if bytes == 0 {
            return;
        }
        for (to, from) in self
            .rgb
            .chunks_exact_mut(self.width * 3)
            .zip(rgb.chunks_exact(width * 3))
        {
            to[..bytes].copy_from_slice(&from[..bytes]);
        }
    }

    /// Lays `top` over the picture, rounding the way Pillow does.
    pub fn lay_over(&mut self, top: &Overlay) {
        let width = top.width.min(self.width);
        if width == 0 {
            return;
        }
        for (to, from) in self
            .rgb
            .chunks_exact_mut(self.width * 3)
            .zip(top.rgba.chunks_exact(top.width * 4))
        {
            for (to, &[r, g, b, alpha]) in to
                .as_chunks_mut::<3>()
                .0
                .iter_mut()
                .zip(from.as_chunks().0)
                .take(width)
            {
                match alpha {
                    0 => {}
                    255 => *to = [r, g, b],
                    _ => {
                        *to = [
                            blend(to[0], r, alpha),
                            blend(to[1], g, alpha),
                            blend(to[2], b, alpha),
                        ]
                    }
                }
            }
        }
    }
}

fn blend(under: u8, over: u8, alpha: u8) -> u8 {
    let sum = u32::from(under) * u32::from(255 - alpha) + u32::from(over) * u32::from(alpha) + 128;
    (((sum >> 8) + sum) >> 8) as u8
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn copies_what_fits() {
        let mut p = Picture::new(2, 2);
        p.copy(3, 1, &[1, 1, 1, 2, 2, 2, 3, 3, 3]);
        assert_eq!(p.rgb, [1, 1, 1, 2, 2, 2, 0, 0, 0, 0, 0, 0]);
        p.copy(1, 3, &[9; 9]);
        assert_eq!(p.rgb, [9, 9, 9, 2, 2, 2, 9, 9, 9, 0, 0, 0]);
        p.copy(0, 0, &[]);
        p.set(5, 5, [1; 3]); // outside: ignored
    }

    #[test]
    fn lays_over_with_transparency() {
        let mut p = Picture {
            width: 3,
            height: 1,
            rgb: vec![100; 9],
        };
        let rgba = [[200, 0, 50, 0], [200, 0, 50, 255], [200, 0, 50, 128]].concat();
        p.lay_over(&Overlay {
            width: 3,
            height: 1,
            rgba,
        });
        assert_eq!(p.rgb, [100, 100, 100, 200, 0, 50, 150, 50, 75]);
    }

    #[test]
    fn blending_never_leaves_the_two_colors() {
        for under in 0..=255u8 {
            for over in (0..=255u8).step_by(5) {
                for alpha in 0..=255 {
                    let mixed = blend(under, over, alpha);
                    assert!(mixed >= under.min(over) && mixed <= under.max(over));
                }
            }
        }
    }
}
