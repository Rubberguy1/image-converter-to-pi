//! The panel's settings that can't change while it runs. The app writes them to a file
//! (backend/app/matrix/engine.py), so the engine can start without it.

use pixel_draw::Layout;
use serde::Deserialize;

#[derive(Clone, Debug, Deserialize)]
#[serde(default)]
pub struct Config {
    /// One panel, in pixels.
    pub cols: i32,
    pub rows: i32,
    /// How the panels are wired.
    pub chain: i32,
    pub parallel: i32,
    /// How they hang: the wall in panels, and which one is where.
    pub wide: i32,
    pub tall: i32,
    pub orientation: u32,

    pub hardware_mapping: String,
    pub panel_type: String,
    pub gpio_slowdown: i32,
    /// -1: same as gpio_slowdown.
    pub slowdown_data: i32,
    pub slowdown_clock: i32,
    pub pwm_bits: i32,
    pub pwm_lsb_nanoseconds: i32,
    pub pwm_dither_bits: i32,
    pub limit_refresh_rate_hz: i32,
    pub multiplexing: i32,
    pub row_address_type: i32,
    pub show_refresh: bool,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            cols: 64,
            rows: 64,
            chain: 1,
            parallel: 1,
            wide: 1,
            tall: 1,
            orientation: 0,
            hardware_mapping: "adafruit-hat".into(),
            panel_type: String::new(),
            gpio_slowdown: 2,
            slowdown_data: -1,
            slowdown_clock: -1,
            pwm_bits: 11,
            pwm_lsb_nanoseconds: 130,
            pwm_dither_bits: 0,
            limit_refresh_rate_hz: 0,
            multiplexing: 0,
            row_address_type: 0,
            show_refresh: false,
        }
    }
}

impl Config {
    pub fn parse(text: &str) -> Result<Self, String> {
        let config: Self = serde_json::from_str(text).map_err(|e| e.to_string())?;
        for (name, value, most) in [
            ("cols", config.cols, 256),
            ("rows", config.rows, 128),
            ("chain", config.chain, 64),
            ("parallel", config.parallel, 6),
            ("wide", config.wide, 64),
            ("tall", config.tall, 64),
        ] {
            if !(1..=most).contains(&value) {
                return Err(format!("{name} is {value}, not 1 to {most}"));
            }
        }
        Ok(config)
    }

    pub fn layout(&self) -> Layout {
        Layout {
            panel_width: self.cols as usize,
            panel_height: self.rows as usize,
            wide: self.wide as usize,
            tall: self.tall as usize,
            chain: self.chain as usize,
            parallel: self.parallel as usize,
            orientation: self.orientation,
            cells: vec![],
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_settings_get_defaults_and_unknown_ones_are_ignored() {
        let config = Config::parse(r#"{"cols": 32, "from_the_future": 1}"#).unwrap();
        assert_eq!((config.cols, config.rows), (32, 64));
    }

    #[test]
    fn refuses_impossible_sizes() {
        assert!(
            Config::parse(r#"{"rows": 0}"#)
                .unwrap_err()
                .contains("rows is 0")
        );
        assert!(Config::parse(r#"{"chain": 100000}"#).is_err());
        assert!(Config::parse("{").is_err());
    }
}
