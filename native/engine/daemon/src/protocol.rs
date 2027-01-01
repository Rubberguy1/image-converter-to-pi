//! What goes over the socket: one line of JSON per message. A message with pixels says
//! how many bytes of them follow its line. See ../../README.md.

use std::io::{self, BufRead, ErrorKind, Read};

use pixel_draw::{Cell, Clip, Content, Overlay, Update};
use serde::Deserialize;

pub const VERSION: u32 = 2;

const LONGEST_LINE: u64 = 2 * 1024 * 1024;
const MOST_BYTES: usize = 64 * 1024 * 1024;

#[derive(Debug)]
pub enum Message {
    Content(Content),
    Overlay(Option<Overlay>),
    Brightness(u8),
    /// Which panel hangs where.
    Map(Vec<Cell>),
    /// A change to the scene, or what's wrong with it.
    Scene(Result<Box<Update>, String>),
    /// What's on the panel right now?
    Snapshot {
        /// The way people see it, not the way the panels are wired.
        logical: bool,
        /// Only for that: answer when it's another one than this, or after a moment.
        after: Option<u64>,
    },
    Health,
    /// Start over, with the settings that are in the file by now.
    Restart,
    /// Something this version doesn't know.
    Unknown(String),
}

#[derive(Deserialize)]
struct Header {
    #[serde(rename = "type")]
    kind: String,
    #[serde(default)]
    bytes: usize,
    #[serde(default)]
    width: usize,
    #[serde(default)]
    height: usize,
    /// Milliseconds per frame. None at all: a blank panel.
    #[serde(default)]
    durations: Vec<u32>,
    #[serde(default)]
    physical: bool,
    #[serde(default)]
    logical: bool,
    after: Option<u64>,
    #[serde(default)]
    value: u8,
    #[serde(default)]
    cells: Vec<MapCell>,
}

#[derive(Deserialize)]
struct MapCell {
    physical: usize,
    rot: u32,
}

/// The next message, or None when the other side has hung up.
pub fn read(from: &mut impl BufRead) -> io::Result<Option<Message>> {
    let mut line = Vec::new();
    from.by_ref()
        .take(LONGEST_LINE)
        .read_until(b'\n', &mut line)?;
    if line.is_empty() {
        return Ok(None);
    }
    if line.last() != Some(&b'\n') {
        return Err(bad("a line that's too long or cut off"));
    }
    let header: Header = serde_json::from_slice(&line).map_err(|e| bad(&e.to_string()))?;
    if header.bytes > MOST_BYTES {
        return Err(bad("too many pixels"));
    }
    let mut pixels = vec![0; header.bytes];
    from.read_exact(&mut pixels)?;

    let (width, height) = (header.width, header.height);
    Ok(Some(match header.kind.as_str() {
        "content" if header.durations.is_empty() => Message::Content(Content::Blank),
        "content" => {
            let clip = Clip::new(width, height, &header.durations, pixels)
                .ok_or_else(|| bad("content of the wrong size"))?;
            Message::Content(if header.physical {
                Content::Physical(clip)
            } else {
                Content::Clip(clip)
            })
        }
        "overlay" if pixels.is_empty() => Message::Overlay(None),
        "overlay" => {
            if width.checked_mul(height).and_then(|n| n.checked_mul(4)) != Some(pixels.len()) {
                return Err(bad("an overlay of the wrong size"));
            }
            Message::Overlay(Some(Overlay {
                width,
                height,
                rgba: pixels,
            }))
        }
        "brightness" => Message::Brightness(header.value),
        "map" => {
            let cells = header.cells.iter();
            Message::Map(
                cells
                    .map(|c| Cell {
                        physical: c.physical,
                        rot: c.rot,
                    })
                    .collect(),
            )
        }
        "scene" => Message::Scene(Update::parse(&line, &pixels).map(Box::new)),
        "snapshot" => Message::Snapshot {
            logical: header.logical,
            after: header.after,
        },
        "health" => Message::Health,
        "restart" => Message::Restart,
        _ => Message::Unknown(header.kind),
    }))
}

fn bad(what: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, what)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn all(mut bytes: &[u8]) -> Vec<io::Result<Option<Message>>> {
        let mut out = vec![];
        loop {
            let message = read(&mut bytes);
            let last = !matches!(message, Ok(Some(_)));
            out.push(message);
            if last {
                return out;
            }
        }
    }

    #[test]
    fn reads_messages_with_pixels_in_a_row() {
        let stream = [
            &br#"{"type":"content","width":1,"height":1,"durations":[50,50],"bytes":6}"#[..],
            b"\n\n\x01\n\x02\x03\n",
            br#"{"type":"from the future","bytes":2}"#,
            b"\nxx",
            br#"{"type":"content"}"#,
            b"\n",
            br#"{"type":"overlay"}"#,
            b"\n",
            br#"{"type":"brightness","value":30}"#,
            b"\n",
        ]
        .concat();
        let messages = all(&stream);
        assert!(
            matches!(&messages[0], Ok(Some(Message::Content(Content::Clip(c)))) if c.width == 1)
        );
        assert!(matches!(&messages[1], Ok(Some(Message::Unknown(_)))));
        assert!(matches!(
            &messages[2],
            Ok(Some(Message::Content(Content::Blank)))
        ));
        assert!(matches!(&messages[3], Ok(Some(Message::Overlay(None)))));
        assert!(matches!(&messages[4], Ok(Some(Message::Brightness(30)))));
        assert!(matches!(&messages[5], Ok(None)));
    }

    #[test]
    fn refuses_nonsense() {
        for stream in [
            &b"hello\n"[..],
            b"{\"type\":\"content\"",
            b"{\"type\":\"content\",\"width\":2,\"height\":1,\"durations\":[1],\"bytes\":3}\nabc",
            b"{\"type\":\"overlay\",\"width\":2,\"height\":1,\"bytes\":3}\nabc",
            b"{\"type\":\"content\",\"bytes\":99999999999}\n",
            b"{\"type\":\"brightness\",\"value\":300}\n",
            b"{\"type\":\"overlay\",\"width\":1,\"height\":1,\"bytes\":4}\nabc",
        ] {
            assert!(
                all(stream).last().unwrap().is_err(),
                "{:?}",
                String::from_utf8_lossy(stream)
            );
        }
        assert!(read(&mut io::BufReader::new(io::repeat(b'x'))).is_err()); // never ends
    }
}
