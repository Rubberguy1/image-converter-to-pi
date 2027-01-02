//! Pixel Pusher's engine: a small program that owns the LED panel and keeps it lit,
//! whatever the app (backend/) is doing. See ../../README.md.

mod clock;
mod config;
mod panel;
mod protocol;
mod server;
mod show;

use std::{
    env, fs, io,
    os::unix::{
        fs::{FileTypeExt, PermissionsExt},
        net::UnixListener,
    },
    path::{Path, PathBuf},
    process::ExitCode,
    sync::Arc,
    thread,
};

use pixel_draw::Stage;
use serde_json::{Value, json};
use signal_hook::{
    consts::{SIGINT, SIGTERM},
    iterator::Signals,
};

use crate::{config::Config, panel::Kind, protocol::Message, show::Show};

const HELP: &str = "\
Keeps the Pixel Pusher panel lit.

  --config FILE    the panel's settings, written by the app (backend/data/engine.json).
                   engine-scene.bin next to it is the scene to start with, if it's there
  --socket PATH    where the app connects (/run/pixel-pusher/engine.sock)
  --panel KIND     hardware, or none to try things without one
  --version";

struct Options {
    config: PathBuf,
    socket: PathBuf,
    panel: Kind,
}

fn options() -> Result<Option<Options>, String> {
    let mut options = Options {
        config: "backend/data/engine.json".into(),
        socket: "/run/pixel-pusher/engine.sock".into(),
        panel: if cfg!(feature = "hardware") {
            Kind::Hardware
        } else {
            Kind::Nothing
        },
    };
    let mut args = env::args_os().skip(1);
    while let Some(arg) = args.next() {
        let mut value = || {
            args.next()
                .ok_or_else(|| format!("{} needs a value", arg.to_string_lossy()))
        };
        match arg.to_str() {
            Some("--config") => options.config = value()?.into(),
            Some("--socket") => options.socket = value()?.into(),
            Some("--panel") => {
                options.panel = match value()?.to_str() {
                    Some("hardware") => Kind::Hardware,
                    Some("none") => Kind::Nothing,
                    _ => return Err("--panel is hardware or none".into()),
                }
            }
            Some("--version") => {
                println!(
                    "pixel-engine {} (protocol {})",
                    env!("CARGO_PKG_VERSION"),
                    protocol::VERSION
                );
                return Ok(None);
            }
            Some("--help" | "-h") => {
                println!("{HELP}");
                return Ok(None);
            }
            _ => return Err(format!("unknown option: {}", arg.to_string_lossy())),
        }
    }
    Ok(Some(options))
}

fn main() -> ExitCode {
    let result = match options() {
        Ok(None) => return ExitCode::SUCCESS,
        Ok(Some(options)) => run(&options),
        Err(e) => Err(e),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("pixel-engine: {e}");
            ExitCode::FAILURE
        }
    }
}

fn run(options: &Options) -> Result<(), String> {
    // Before anything is lit: from here on, being told to stop switches the panel off
    // first.
    let mut signals = Signals::new([SIGTERM, SIGINT]).map_err(|e| format!("signals: {e}"))?;
    // While still root: opening the panel gives that up.
    let listener =
        listen(&options.socket).map_err(|e| format!("{}: {e}", options.socket.display()))?;

    // A mistake in the settings must not end the program: the app has to be able to
    // connect and say what's wrong.
    let (config, raw, mut problem) = load(&options.config);
    let mut panel = Kind::Nothing.open(&config)?;
    if problem.is_none() {
        match options.panel.open(&config) {
            Ok(opened) => panel = opened,
            Err(e) => problem = Some(e),
        }
    }
    if let Some(problem) = &problem {
        eprintln!("the panel stays off: {problem}");
    }
    let hello = json!({
        "type": "hello",
        "protocol": protocol::VERSION,
        "version": env!("CARGO_PKG_VERSION"),
        "panel": options.panel.name(),
        "config": raw,
        "problem": problem,
    });

    let show = Arc::new(Show::new(Stage::new(config.layout())));
    show_last_scene(&options.config.with_file_name("engine-scene.bin"), &show);
    let stop = show.clone();
    thread::spawn(move || {
        if signals.forever().next().is_some() {
            stop.stop();
        }
    });
    let serving = show.clone();
    thread::spawn(move || server::serve(listener, serving, hello));
    eprintln!(
        "ready: {}x{}, panel: {}",
        config.cols * config.chain,
        config.rows * config.parallel,
        options.panel.name()
    );

    show.run(&mut *panel);
    drop(panel);
    let _ = fs::remove_file(&options.socket);
    Ok(())
}

/// The settings, what the file literally says, and what's wrong with it.
fn load(path: &Path) -> (Config, Value, Option<String>) {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            return (
                Config::default(),
                Value::Null,
                Some("no settings yet; the app will write them".into()),
            );
        }
        Err(e) => {
            return (
                Config::default(),
                Value::Null,
                Some(format!("{}: {e}", path.display())),
            );
        }
    };
    let raw = serde_json::from_str(&text).unwrap_or_default();
    match Config::parse(&text) {
        Ok(config) => (config, raw, None),
        Err(e) => (
            Config::default(),
            raw,
            Some(format!("{}: {e}", path.display())),
        ),
    }
}

/// What was on before the power went, so there's something to see long before the app is
/// up. The app keeps the file: it's the message it would send.
fn show_last_scene(path: &Path, show: &Show) {
    let message = match fs::File::open(path) {
        Ok(file) => protocol::read(&mut io::BufReader::new(file)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => return,
        Err(e) => Err(e),
    };
    match message {
        Ok(Some(Message::Scene(Ok(scene)))) => {
            eprintln!("starting with the last scene");
            show.update_scene(0, *scene);
            show.gone(0); // nobody is there to make them talk
        }
        Ok(Some(Message::Scene(Err(e)))) => eprintln!("{}: {e}", path.display()),
        Ok(_) => eprintln!("{}: not a scene", path.display()),
        Err(e) => eprintln!("{}: {e}", path.display()),
    }
}

fn listen(path: &Path) -> io::Result<UnixListener> {
    if let Some(folder) = path.parent() {
        fs::create_dir_all(folder)?;
    }
    // Left over from a run that didn't end well.
    if fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_socket()) {
        if std::os::unix::net::UnixStream::connect(path).is_ok() {
            return Err(io::Error::new(
                io::ErrorKind::AddrInUse,
                "another engine is already running",
            ));
        }
        fs::remove_file(path)?;
    }
    let listener = UnixListener::bind(path)?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o660))?;
    Ok(listener)
}
