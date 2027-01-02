//! What's on the panel at a given moment.
//!
//! Nothing here reads a file, a clock or a pin: the time is passed in, so the same
//! input always draws the same picture, on the Pi, in a test and in a browser.

mod clip;
mod picture;
mod scene;
mod stage;
mod wall;

pub use clip::Clip;
pub use picture::{Overlay, Picture};
pub use scene::{Local, Update};
pub use stage::{Content, Stage};
pub use wall::{Cell, Layout, Wall};
