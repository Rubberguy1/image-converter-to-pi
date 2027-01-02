//! Whatever the finished picture goes to.

#[cfg(feature = "hardware")]
mod hardware;

use crate::config::Config;

pub trait Panel {
    /// Shows a picture of exactly the panel's size, in the order it's wired in.
    fn show(&mut self, rgb: &[u8]);
    /// For pictures shown from now on.
    fn set_brightness(&mut self, percent: u8);
    /// Waits for the running refresh to end. False if there is no such thing.
    fn wait_refresh(&mut self) -> bool;
}

/// No panel at all, for trying things out on another computer.
struct Nothing;

impl Panel for Nothing {
    fn show(&mut self, _: &[u8]) {}
    fn set_brightness(&mut self, _: u8) {}
    fn wait_refresh(&mut self) -> bool {
        false
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Hardware,
    Nothing,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Hardware => "hardware",
            Self::Nothing => "none",
        }
    }

    pub fn open(self, config: &Config) -> Result<Box<dyn Panel>, String> {
        match self {
            Self::Nothing => Ok(Box::new(Nothing)),
            #[cfg(feature = "hardware")]
            Self::Hardware => Ok(Box::new(hardware::Hardware::open(config)?)),
            #[cfg(not(feature = "hardware"))]
            Self::Hardware => {
                let _ = config;
                Err("this program was built without support for real panels".into())
            }
        }
    }
}
