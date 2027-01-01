//! A picture with transparency, and the ways to combine two that Pillow has. Each gives
//! exactly Pillow's result, rounding included.

pub type Rgb = [u8; 3];

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Image {
    pub width: i32,
    pub height: i32,
    pub pixels: Vec<[u8; 4]>,
}

impl Image {
    /// From RGBA bytes; None if there aren't exactly enough of them.
    pub fn from_bytes(width: usize, height: usize, rgba: &[u8]) -> Option<Self> {
        let pixels = rgba.as_chunks().0;
        (width.checked_mul(height)? == pixels.len()).then(|| Self {
            width: width as i32,
            height: height as i32,
            pixels: pixels.to_vec(),
        })
    }

    /// Makes it `width` × `height` and transparent, keeping the memory.
    pub fn reset(&mut self, width: i32, height: i32) {
        (self.width, self.height) = (width.max(0), height.max(0));
        self.pixels.clear();
        self.pixels
            .resize(self.width as usize * self.height as usize, [0; 4]);
    }

    pub fn at(&mut self, x: i32, y: i32) -> Option<&mut [u8; 4]> {
        (x >= 0 && y >= 0 && x < self.width && y < self.height)
            .then(|| &mut self.pixels[y as usize * self.width as usize + x as usize])
    }

    pub fn set(&mut self, x: i32, y: i32, [r, g, b]: Rgb) {
        if let Some(pixel) = self.at(x, y) {
            *pixel = [r, g, b, 255];
        }
    }

    /// Fills columns `x0..=x1` of rows `y0..=y1`.
    pub fn fill(&mut self, x0: i32, y0: i32, x1: i32, y1: i32, color: Rgb) {
        for y in y0.max(0)..=y1.min(self.height - 1) {
            for x in x0.max(0)..=x1.min(self.width - 1) {
                self.set(x, y, color);
            }
        }
    }

    /// Calls `each` with every pixel that a `width` × `height` picture at (`x`, `y`)
    /// covers, and where in that picture it is.
    pub fn under(
        &mut self,
        (x, y): (i32, i32),
        (width, height): (i32, i32),
        mut each: impl FnMut(&mut [u8; 4], i32, i32),
    ) {
        let (left, right) = (x.max(0), (x.saturating_add(width)).min(self.width));
        for to_y in y.max(0)..(y.saturating_add(height)).min(self.height) {
            let row = to_y as usize * self.width as usize;
            for to_x in left..right {
                each(&mut self.pixels[row + to_x as usize], to_x - x, to_y - y);
            }
        }
    }

    /// Pillow's `paste(top, at, top)`: mixes by the alpha of `top`, all four channels.
    /// `scale` enlarges it by a whole number first, `flip` mirrors it.
    pub fn paste(&mut self, top: &Self, at: (i32, i32), scale: i32, flip: bool) {
        self.under(
            at,
            (top.width * scale, top.height * scale),
            |under, x, y| {
                let x = if flip {
                    top.width - 1 - x / scale
                } else {
                    x / scale
                };
                let over = top.pixels[(y / scale * top.width + x) as usize];
                mix(under, over, over[3]);
            },
        );
    }

    /// Pillow's `alpha_composite(top)` for one pixel.
    pub fn composite(under: &mut [u8; 4], over: [u8; 4]) {
        let (alpha, below) = (u32::from(over[3]), u32::from(under[3]));
        if alpha == 0 {
            return;
        }
        if alpha == 255 {
            *under = over;
            return;
        }
        let total = alpha * 255 + below * (255 - alpha);
        let share = alpha * 255 * 255 * 128 / total;
        for c in 0..3 {
            let sum = u32::from(over[c]) * share
                + u32::from(under[c]) * (255 * 128 - share)
                + (0x80 << 7);
            under[c] = ((((sum >> 8) + sum) >> 8) >> 7) as u8;
        }
        under[3] = div255(total);
    }
}

/// Moves `under` towards `over` by `amount`, which also works on the alpha.
pub fn mix(under: &mut [u8; 4], over: [u8; 4], amount: u8) {
    match amount {
        0 => {}
        255 => *under = over,
        _ => {
            let (k, rest) = (u32::from(amount), u32::from(255 - amount));
            for (under, over) in under.iter_mut().zip(over) {
                *under = div255(u32::from(*under) * rest + u32::from(over) * k);
            }
        }
    }
}

/// Pillow's `Image.blend(under, over, amount)`, for two pictures of the same size.
pub fn fade(under: &mut Image, over: &Image, amount: f32) {
    for (under, over) in under.pixels.iter_mut().zip(&over.pixels) {
        for (under, over) in under.iter_mut().zip(over) {
            let (a, b) = (f32::from(*under), f32::from(*over));
            *under = (a + amount * (b - a)) as u8;
        }
    }
}

fn div255(x: u32) -> u8 {
    let x = x + 128;
    (((x >> 8) + x) >> 8) as u8
}
