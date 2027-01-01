//! Python's arithmetic and random numbers, where Rust's differ. With these, the same
//! scene at the same moment comes out the same as in the app, which is how the two are
//! kept from drifting apart (backend/tests/test_engine_scenes.py).

/// To the nearest whole number, halves to the even one.
pub fn round(x: f64) -> i32 {
    x.round_ties_even() as i32
}

/// The remainder with the sign of a positive `size`, so it wraps around.
pub fn wrap(x: f64, size: f64) -> f64 {
    x.rem_euclid(size)
}

/// Adds up without losing the last digits, like Python's `sum` since 3.12.
pub fn sum(numbers: &[f64]) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0);
    for &x in numbers {
        let next = total + x;
        lost += if total.abs() >= x.abs() {
            (total - next) + x
        } else {
            (x - next) + total
        };
        total = next;
    }
    total + lost
}

/// `random.Random(seed)`: the Mersenne Twister.
#[derive(Clone)]
pub struct Random {
    state: [u32; Self::N],
    next: usize,
}

impl Random {
    const N: usize = 624;
    const M: usize = 397;

    pub fn new(seed: u64) -> Self {
        let mut state = [0u32; Self::N];
        state[0] = 19_650_218;
        for i in 1..Self::N {
            state[i] = twist(state[i - 1])
                .wrapping_mul(1_812_433_253)
                .wrapping_add(i as u32);
        }
        let digits = [seed as u32, (seed >> 32) as u32];
        let key = &digits[..if digits[1] == 0 { 1 } else { 2 }];
        let (mut i, mut j) = (1, 0);
        let mut step = |state: &mut [u32; Self::N], factor: u32, add: u32| {
            state[i] = (state[i] ^ twist(state[i - 1]).wrapping_mul(factor)).wrapping_add(add);
            i += 1;
            if i == Self::N {
                state[0] = state[Self::N - 1];
                i = 1;
            }
            i
        };
        for _ in 0..Self::N {
            step(&mut state, 1_664_525, key[j].wrapping_add(j as u32));
            j = (j + 1) % key.len();
        }
        let mut at = (Self::N % (Self::N - 1)) + 1;
        for _ in 1..Self::N {
            at = step(&mut state, 1_566_083_941, (at as u32).wrapping_neg());
        }
        state[0] = 0x8000_0000;
        Self {
            state,
            next: Self::N,
        }
    }

    fn bits(&mut self) -> u32 {
        if self.next == Self::N {
            for i in 0..Self::N {
                let y =
                    (self.state[i] & 0x8000_0000) | (self.state[(i + 1) % Self::N] & 0x7fff_ffff);
                let odd = if y & 1 == 1 { 0x9908_b0df } else { 0 };
                self.state[i] = self.state[(i + Self::M) % Self::N] ^ (y >> 1) ^ odd;
            }
            self.next = 0;
        }
        let mut y = self.state[self.next];
        self.next += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^ (y >> 18)
    }

    /// 0 up to, not including, 1.
    pub fn random(&mut self) -> f64 {
        let (a, b) = (self.bits() >> 5, self.bits() >> 6);
        (f64::from(a) * 67_108_864.0 + f64::from(b)) * (1.0 / 9_007_199_254_740_992.0)
    }

    pub fn uniform(&mut self, from: f64, to: f64) -> f64 {
        from + (to - from) * self.random()
    }

    /// A whole number from 0 up to, not including, `n` (at least 1).
    pub fn below(&mut self, n: u32) -> u32 {
        let shift = n.leading_zeros();
        loop {
            let r = self.bits() >> shift;
            if r < n {
                return r;
            }
        }
    }

    pub fn choice<'a, T>(&mut self, from: &'a [T]) -> &'a T {
        &from[self.below(from.len() as u32) as usize]
    }
}

fn twist(x: u32) -> u32 {
    x ^ (x >> 30)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn same_numbers_as_python() {
        // r = random.Random(seed); r.random(), r.uniform(2, 22), r.randint(0, 6), r.choice(range(4))
        for (seed, a, b, c, d) in [
            (0, 0.8444218515250481, 17.15908805880605, 3, 0),
            (11, 0.4523795535098186, 13.19544772160992, 6, 3),
            (1234, 0.9664535356921388, 10.814651983507053, 0, 0),
            (88123, 0.9789009548723712, 15.038854990682108, 5, 1),
            (4294967301, 0.15727238718789782, 7.649732632923998, 4, 0),
            (
                9007199254740991,
                0.09425040007102303,
                6.45749115237348,
                1,
                1,
            ),
        ] {
            let mut r = Random::new(seed);
            assert_eq!(r.random(), a);
            assert_eq!(r.uniform(2.0, 22.0), b);
            assert_eq!((r.below(7), *r.choice(&[0, 1, 2, 3])), (c, d));
        }
    }

    #[test]
    fn rounds_and_wraps_like_python() {
        assert_eq!(
            [0.5, 1.5, 2.5, -0.5, -1.5, 2.4].map(round),
            [0, 2, 2, 0, -2, 2]
        );
        assert_eq!(sum(&[130.0, 400.0 / 3.0, 400.0 / 3.0, 400.0 / 3.0]), 530.0);
        assert_eq!(wrap(-3.0, 10.0), 7.0);
        assert_eq!(wrap(23.5, 10.0), 3.5);
    }
}
