//! What time it is.

use std::{mem::MaybeUninit, ptr, time::Duration};

use pixel_draw::Local;

/// Time since the computer started. The same clock as Python's `time.monotonic()`, and
/// never set back or forth.
pub fn now() -> Duration {
    let mut time = MaybeUninit::uninit();
    // SAFETY: the call fills in `time`; it can't fail for this clock.
    let time = unsafe {
        libc::clock_gettime(libc::CLOCK_MONOTONIC, time.as_mut_ptr());
        time.assume_init()
    };
    Duration::new(time.tv_sec as u64, time.tv_nsec as u32)
}

/// The time on the wall, where this computer is.
pub fn local() -> Local {
    let mut local = MaybeUninit::<libc::tm>::zeroed();
    // SAFETY: both pointers are valid, and all zeros is a valid `tm` if the call fails.
    let local = unsafe {
        let now = libc::time(ptr::null_mut());
        libc::localtime_r(&now, local.as_mut_ptr());
        local.assume_init()
    };
    Local {
        hour: local.tm_hour,
        minute: local.tm_min,
        second: local.tm_sec,
        day_of_year: local.tm_yday + 1,
        utc_offset: local.tm_gmtoff as i32,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clocks_run() {
        let before = now();
        assert!(before > Duration::ZERO && now() >= before);
        let local = local();
        assert!((0..24).contains(&local.hour) && (1..=366).contains(&local.day_of_year));
        assert!(local.utc_offset.abs() <= 15 * 3600);
    }
}
