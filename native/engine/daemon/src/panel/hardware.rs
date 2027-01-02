//! Real panels, through rpi-rgb-led-matrix.

use std::{
    ffi::{CString, c_char, c_int},
    ptr::{NonNull, null},
};

use super::Panel;
use crate::config::Config;

#[repr(C)]
struct MatrixOptions {
    hardware_mapping: *const c_char,
    panel_type: *const c_char,
    rows: c_int,
    cols: c_int,
    chain: c_int,
    parallel: c_int,
    brightness: c_int,
    pwm_bits: c_int,
    pwm_lsb_nanoseconds: c_int,
    pwm_dither_bits: c_int,
    limit_refresh_rate_hz: c_int,
    gpio_slowdown: c_int,
    slowdown_data: c_int,
    slowdown_clock: c_int,
    multiplexing: c_int,
    row_address_type: c_int,
    show_refresh: c_int,
}

#[repr(C)]
struct Matrix {
    _private: [u8; 0],
}

unsafe extern "C" {
    fn matrix_open(options: *const MatrixOptions) -> *mut Matrix;
    fn matrix_width(matrix: *const Matrix) -> c_int;
    fn matrix_height(matrix: *const Matrix) -> c_int;
    fn matrix_show(matrix: *mut Matrix, rgb: *const u8, bytes: usize);
    fn matrix_wait(matrix: *mut Matrix);
    fn matrix_set_brightness(matrix: *mut Matrix, percent: u8);
    fn matrix_close(matrix: *mut Matrix);
}

pub struct Hardware {
    matrix: NonNull<Matrix>,
    bytes: usize,
    // The library keeps pointers to these.
    _names: [CString; 2],
}

impl Hardware {
    pub fn open(config: &Config) -> Result<Self, String> {
        let name = |s: &str| CString::new(s).map_err(|_| format!("not a name: {s:?}"));
        let names = [name(&config.hardware_mapping)?, name(&config.panel_type)?];
        let options = MatrixOptions {
            hardware_mapping: names[0].as_ptr(),
            panel_type: if config.panel_type.is_empty() {
                null()
            } else {
                names[1].as_ptr()
            },
            rows: config.rows,
            cols: config.cols,
            chain: config.chain,
            parallel: config.parallel,
            brightness: 100, // set before the first picture
            pwm_bits: config.pwm_bits,
            pwm_lsb_nanoseconds: config.pwm_lsb_nanoseconds,
            pwm_dither_bits: config.pwm_dither_bits,
            limit_refresh_rate_hz: config.limit_refresh_rate_hz,
            gpio_slowdown: config.gpio_slowdown,
            slowdown_data: config.slowdown_data,
            slowdown_clock: config.slowdown_clock,
            multiplexing: config.multiplexing,
            row_address_type: config.row_address_type,
            show_refresh: config.show_refresh.into(),
        };
        // SAFETY: the options and names outlive the call, and the names the matrix.
        let matrix = NonNull::new(unsafe { matrix_open(&options) }).ok_or(
            "the matrix library refused these settings or can't reach the pins; the log says why",
        )?;
        // SAFETY: just opened.
        let (width, height) = unsafe {
            (
                matrix_width(matrix.as_ptr()),
                matrix_height(matrix.as_ptr()),
            )
        };
        let panel = Self {
            matrix,
            bytes: width as usize * height as usize * 3,
            _names: names,
        };
        let expected = (config.cols * config.chain, config.rows * config.parallel);
        if (width, height) != expected {
            return Err(format!(
                "the matrix is {width}x{height}, not {}x{}",
                expected.0, expected.1
            ));
        }
        Ok(panel)
    }
}

impl Panel for Hardware {
    fn show(&mut self, rgb: &[u8]) {
        assert_eq!(rgb.len(), self.bytes);
        // SAFETY: open until drop, and the size is what the library will read.
        unsafe { matrix_show(self.matrix.as_ptr(), rgb.as_ptr(), rgb.len()) }
    }

    fn set_brightness(&mut self, percent: u8) {
        // SAFETY: open until drop.
        unsafe { matrix_set_brightness(self.matrix.as_ptr(), percent.clamp(1, 100)) }
    }

    fn wait_refresh(&mut self) -> bool {
        // SAFETY: open until drop.
        unsafe { matrix_wait(self.matrix.as_ptr()) }
        true
    }
}

impl Drop for Hardware {
    fn drop(&mut self) {
        // SAFETY: not used after this.
        unsafe { matrix_close(self.matrix.as_ptr()) }
    }
}
