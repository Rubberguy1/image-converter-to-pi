// No console window behind the app on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]

use eframe::Renderer;
use eframe::egui::ViewportBuilder;
use sprite_studio::app::Studio;
use std::path::PathBuf;

const HELP: &str = "Pixel Pusher Sprite Studio

Usage: sprite-studio [options] [files]

Files: .ppsprite projects, or images (png, gif, webp, bmp) to make sprites of.

  --renderer gl|wgpu   Draw with OpenGL, or with Vulkan / DirectX 12.
                       By default OpenGL, then the other if that doesn't work.
  --version, --help
";

fn main() {
    let mut files = vec![];
    let mut renderer = None;
    let mut args = std::env::args_os().skip(1);
    while let Some(a) = args.next() {
        match a.to_str() {
            Some("--help" | "-h") => return print!("{HELP}"),
            Some("--version" | "-V") => return println!("sprite-studio {}", env!("CARGO_PKG_VERSION")),
            Some("--renderer") => match args.next().as_deref().and_then(|v| v.to_str()) {
                Some("gl") => renderer = Some(Renderer::Glow),
                Some("wgpu") => renderer = Some(Renderer::Wgpu),
                _ => return eprint!("{HELP}"),
            },
            Some(o) if o.starts_with("--") => return eprint!("Unknown option {o}\n\n{HELP}"),
            _ => files.push(PathBuf::from(a)),
        }
    }
    sprite_studio::sync::init();

    // OpenGL runs on the oldest machines; virtual ones and remote desktops may
    // only have the other.
    let tries = renderer.map_or(vec![Renderer::Glow, Renderer::Wgpu], |r| vec![r]);
    let mut errors = vec![];
    for r in tries {
        match run(r, files.clone()) {
            Ok(()) => return,
            Err(e) => {
                eprintln!("{r}: {e}");
                errors.push(format!("{r}: {e}"));
            }
        }
    }
    rfd::MessageDialog::new()
        .set_level(rfd::MessageLevel::Error)
        .set_title("Sprite Studio can't start")
        .set_description(format!("Couldn't open a window with this computer's graphics driver.\n\n{}", errors.join("\n")))
        .show();
    std::process::exit(1);
}

fn run(renderer: Renderer, files: Vec<PathBuf>) -> eframe::Result {
    let viewport = ViewportBuilder::default()
        .with_title("Sprite Studio")
        .with_app_id("pixel-pusher-sprite-studio")
        .with_inner_size([1280.0, 800.0])
        .with_min_inner_size([860.0, 520.0])
        .with_icon(sprite_studio::icon::icon())
        .with_drag_and_drop(true);
    let options = eframe::NativeOptions { viewport, renderer, ..Default::default() };
    eframe::run_native("pixel-pusher-sprite-studio", options, Box::new(|cc| Ok(Box::new(Studio::new(cc, files)))))
}
