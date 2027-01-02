//! From the picture as you see it to the order the panels are wired in.
//!
//! Follows `backend/app/matrix/layout.py`: the wall is `wide` × `tall` panels, drawn
//! upright. The panels hang on `parallel` chains of `chain` each, in any position and
//! rotation, and `cells` says which panel sits where.

use crate::Picture;

const BLACK: u32 = u32::MAX;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cell {
    /// Which panel hangs here, counted along the chains.
    pub physical: usize,
    /// How far to turn its picture, in degrees against the clock.
    pub rot: u32,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Layout {
    pub panel_width: usize,
    pub panel_height: usize,
    pub wide: usize,
    pub tall: usize,
    pub chain: usize,
    pub parallel: usize,
    /// Only for a single panel: how far to turn the whole picture.
    pub orientation: u32,
    /// One per panel of the wall, row by row. Missing ones hang where you'd expect.
    pub cells: Vec<Cell>,
}

/// A prepared [`Layout`]: for every pixel of the panels, which pixel of the picture.
#[derive(Clone, Debug)]
pub struct Wall {
    /// The size to draw at.
    pub width: usize,
    pub height: usize,
    /// The size the matrix library drives.
    pub physical_width: usize,
    pub physical_height: usize,
    /// None: nothing to rearrange.
    source: Option<Vec<u32>>,
}

impl Wall {
    pub fn new(layout: &Layout) -> Self {
        let (pw, ph) = (layout.panel_width, layout.panel_height);
        let single = layout.wide * layout.tall == 1;
        let sideways = single && matches!(layout.orientation, 90 | 270);
        let (width, height) = if sideways {
            (ph, pw)
        } else {
            (pw * layout.wide, ph * layout.tall)
        };
        let (physical_width, physical_height) = (pw * layout.chain, ph * layout.parallel);

        let mut source = vec![BLACK; physical_width * physical_height];
        // Turns the `w` × `h` part of the picture at (`x`, `y`) and puts it at (`to_x`, `to_y`).
        let mut place =
            |x: usize, y: usize, w: usize, h: usize, rot: u32, to_x: isize, to_y: isize| {
                let (out_w, out_h) = if matches!(rot, 90 | 270) {
                    (h, w)
                } else {
                    (w, h)
                };
                for oy in 0..out_h {
                    for ox in 0..out_w {
                        let (px, py) = (to_x + ox as isize, to_y + oy as isize);
                        if px < 0
                            || py < 0
                            || px >= physical_width as isize
                            || py >= physical_height as isize
                        {
                            continue;
                        }
                        let (sx, sy) = match rot {
                            90 => (w - 1 - oy, ox),
                            180 => (w - 1 - ox, h - 1 - oy),
                            270 => (oy, h - 1 - ox),
                            _ => (ox, oy),
                        };
                        source[py as usize * physical_width + px as usize] =
                            ((y + sy) * width + x + sx) as u32;
                    }
                }
            };
        if single {
            place(0, 0, width, height, layout.orientation, 0, 0);
        } else {
            for k in 0..layout.wide * layout.tall {
                let cell = layout.cells.get(k).copied().unwrap_or(Cell {
                    physical: k,
                    rot: 0,
                });
                let (column, row) = (cell.physical % layout.chain, cell.physical / layout.chain);
                // A panel that isn't square and is turned sideways is centred.
                let shift = if matches!(cell.rot, 90 | 270) {
                    (
                        (pw as isize - ph as isize).div_euclid(2),
                        (ph as isize - pw as isize).div_euclid(2),
                    )
                } else {
                    (0, 0)
                };
                let (to_x, to_y) = (
                    (column * pw) as isize + shift.0,
                    (row * ph) as isize + shift.1,
                );
                place(
                    k % layout.wide * pw,
                    k / layout.wide * ph,
                    pw,
                    ph,
                    cell.rot,
                    to_x,
                    to_y,
                );
            }
        }

        let as_is = (width, height) == (physical_width, physical_height)
            && source
                .iter()
                .enumerate()
                .all(|(i, &from)| from as usize == i);
        Self {
            width,
            height,
            physical_width,
            physical_height,
            source: (!as_is).then_some(source),
        }
    }

    /// `picture` has the wall's size, `out` the physical one.
    pub fn arrange(&self, picture: &Picture, out: &mut Picture) {
        let Some(source) = &self.source else {
            out.rgb.copy_from_slice(&picture.rgb);
            return;
        };
        let pixels = picture.rgb.as_chunks::<3>().0;
        for (to, &from) in out.rgb.as_chunks_mut::<3>().0.iter_mut().zip(source) {
            *to = if from == BLACK {
                [0; 3]
            } else {
                pixels[from as usize]
            };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn numbered(width: usize, height: usize) -> Picture {
        Picture {
            width,
            height,
            rgb: (0..width * height).flat_map(|i| [i as u8 + 1; 3]).collect(),
        }
    }

    fn arranged(layout: &Layout) -> Vec<u8> {
        let wall = Wall::new(layout);
        let mut out = Picture::new(wall.physical_width, wall.physical_height);
        wall.arrange(&numbered(wall.width, wall.height), &mut out);
        out.rgb.iter().step_by(3).copied().collect()
    }

    fn panel(orientation: u32) -> Layout {
        Layout {
            panel_width: 3,
            panel_height: 2,
            wide: 1,
            tall: 1,
            chain: 1,
            parallel: 1,
            orientation,
            cells: vec![],
        }
    }

    #[test]
    fn turns_a_single_panel() {
        assert_eq!(arranged(&panel(0)), [1, 2, 3, 4, 5, 6]);
        assert_eq!(arranged(&panel(180)), [6, 5, 4, 3, 2, 1]);
        // The picture is 2 wide and 3 tall here: 1 2 / 3 4 / 5 6
        assert_eq!(arranged(&panel(90)), [2, 4, 6, 1, 3, 5]);
        assert_eq!(arranged(&panel(270)), [5, 3, 1, 6, 4, 2]);
    }

    #[test]
    fn puts_panels_where_they_hang() {
        let mut layout = Layout {
            panel_width: 2,
            panel_height: 2,
            wide: 2,
            tall: 1,
            chain: 2,
            parallel: 1,
            orientation: 90, // means nothing on a wall
            cells: vec![],
        };
        assert_eq!(arranged(&layout), [1, 2, 3, 4, 5, 6, 7, 8]);
        layout.cells = vec![
            Cell {
                physical: 1,
                rot: 180,
            },
            Cell {
                physical: 0,
                rot: 0,
            },
        ];
        assert_eq!(arranged(&layout), [3, 4, 6, 5, 7, 8, 2, 1]);
        // Two rows on one long chain.
        layout.wide = 1;
        layout.tall = 2;
        layout.cells = vec![];
        assert_eq!(arranged(&layout), [1, 2, 5, 6, 3, 4, 7, 8]);
        // More panels than the wiring has room for: the rest is left out.
        layout.chain = 1;
        assert_eq!(arranged(&layout), [1, 2, 3, 4]);
    }
}
