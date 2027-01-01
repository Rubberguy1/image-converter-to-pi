//! Talks to the app over a local socket.

use std::{
    io::{self, BufReader, Write},
    os::unix::net::{UnixListener, UnixStream},
    sync::Arc,
    thread,
    time::Duration,
};

use serde_json::{Value, json};

use crate::{
    protocol::{self, Message},
    show::Show,
};

pub fn serve(listener: UnixListener, show: Arc<Show>, hello: Value) {
    let hello = Arc::new(hello);
    for id in 1..=u64::MAX {
        let stream = match listener.accept() {
            Ok((stream, _)) => stream,
            Err(e) => {
                eprintln!("can't accept a connection: {e}");
                thread::sleep(Duration::from_secs(1));
                continue;
            }
        };
        let (show, hello) = (show.clone(), hello.clone());
        thread::spawn(move || {
            let result = talk(id, stream, &show, &hello);
            show.gone(id);
            match result {
                Ok(()) => {
                    eprintln!("app {id} disconnected; the panel keeps showing what it showed")
                }
                Err(e) => eprintln!("app {id} disconnected: {e}"),
            }
        });
    }
}

fn talk(id: u64, stream: UnixStream, show: &Show, hello: &Value) -> io::Result<()> {
    stream.set_write_timeout(Some(Duration::from_secs(5)))?;
    let mut to = stream.try_clone()?;
    let mut from = BufReader::with_capacity(64 * 1024, stream);
    eprintln!("app {id} connected");
    send(&mut to, hello, &[])?;
    while let Some(message) = protocol::read(&mut from)? {
        match message {
            Message::Content(content) => show.set_content(content),
            Message::Overlay(overlay) => show.set_overlay(id, overlay),
            Message::Brightness(percent) => show.set_brightness(percent),
            Message::Map(cells) => show.set_map(cells),
            Message::Scene(Ok(update)) => show.update_scene(id, *update),
            Message::Scene(Err(reason)) => {
                eprintln!("app {id} sent a scene that doesn't make sense: {reason}");
                let answer = json!({"type": "refused", "reason": reason});
                send(&mut to, &answer, &[])?;
            }
            Message::Snapshot { logical } => {
                let picture = if logical {
                    show.canvas()
                } else {
                    show.shown()
                };
                let header = json!({
                    "type": "snapshot",
                    "width": picture.width,
                    "height": picture.height,
                    "bytes": picture.rgb.len(),
                });
                send(&mut to, &header, &picture.rgb)?;
            }
            Message::Health => {
                let scene = show.scene_status();
                let health = show.health();
                let round = |x: f64| (x * 100.0).round() / 100.0;
                let hz = health.refresh_hz();
                let answer = json!({
                    "type": "health",
                    "frames": health.frames,
                    "draw_ms": round(health.draw_ms()),
                    "refresh_hz": hz.map(|(average, _)| round(average)),
                    "lowest_refresh_hz": hz.map(|(_, lowest)| round(lowest)),
                    "scene": scene,
                });
                drop(health);
                send(&mut to, &answer, &[])?;
            }
            Message::Restart => {
                eprintln!("app {id} asks for a restart");
                show.stop();
            }
            Message::Unknown(kind) => {
                eprintln!("app {id} sent {kind:?}, which this version doesn't know")
            }
        }
    }
    Ok(())
}

fn send(to: &mut UnixStream, header: &Value, bytes: &[u8]) -> io::Result<()> {
    let mut message = header.to_string().into_bytes();
    message.push(b'\n');
    message.extend_from_slice(bytes);
    to.write_all(&message)
}
