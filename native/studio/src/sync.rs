//! Talking to the Pi's sprite API. Everything here blocks: call it off the UI
//! thread.

use serde_json::Value;
use sprite_core::api::Sprite;
use sprite_core::doc::{Doc, Sheet};
use sprite_core::project::Link;
use sprite_core::{MAX_SHEET_BYTES, new_id};
use std::sync::Arc;
use std::time::Duration;
use ureq::tls::{RootCerts, TlsConfig};
use ureq::{Agent, Body, Error, SendBody, http};

const PORT: &str = "8000"; // what the Pi's service listens on
const MAX_JSON: u64 = 64 * 1024 * 1024;

pub struct Pi {
    base: String,
    agent: Agent,
}

/// How sending a sprite went.
#[derive(Debug)]
pub enum Push {
    Done(Link),
    /// Someone saved it on the Pi since this copy was fetched.
    Changed,
    /// It was deleted from the Pi.
    Missing,
}

/// What the user typed as a full base address: `raspberrypi.local` means
/// `http://raspberrypi.local:8000`.
pub fn address(typed: &str) -> Result<String, String> {
    let (scheme, rest) = typed.trim().split_once("://").unwrap_or(("", typed.trim()));
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    let bad = || format!("\"{}\" isn't an address. Use something like raspberrypi.local:8000", typed.trim());
    if host.is_empty() || host.contains(char::is_whitespace) {
        return Err(bad());
    }
    let url = match scheme.to_ascii_lowercase().as_str() {
        "" if host.rsplit(']').next().unwrap_or(host).contains(':') => format!("http://{host}"),
        "" => format!("http://{host}:{PORT}"),
        s @ ("http" | "https") => format!("{s}://{host}"),
        _ => return Err(bad()),
    };
    url.parse::<http::Uri>().map(|_| url).map_err(|_| bad())
}

impl Pi {
    /// `any_cert`: accept a certificate nobody vouches for (docs/HTTPS.md, option B).
    pub fn new(typed: &str, any_cert: bool) -> Result<Pi, String> {
        let tls = TlsConfig::builder().root_certs(RootCerts::PlatformVerifier).disable_verification(any_cert).build();
        let config = Agent::config_builder()
            .tls_config(tls)
            .proxy(None) // it's on the local network
            .http_status_as_error(false)
            .timeout_connect(Some(Duration::from_secs(8)))
            .timeout_global(Some(Duration::from_secs(120)))
            .build();
        Ok(Pi { base: address(typed)?, agent: config.new_agent() })
    }

    pub fn base(&self) -> &str {
        &self.base
    }

    fn url(&self, path: &str) -> String {
        format!("{}/api/sprites{path}", self.base)
    }

    /// The body of a successful answer, `None` for 404, or the Pi's own words for
    /// what went wrong.
    fn read(&self, res: Result<http::Response<Body>, Error>, limit: u64) -> Result<Option<Vec<u8>>, String> {
        let mut res = res.map_err(|e| self.explain(&e))?;
        let status = res.status();
        let body = res.body_mut().with_config().limit(limit).read_to_vec().map_err(|e| self.explain(&e))?;
        match status.as_u16() {
            200..=299 => Ok(Some(body)),
            404 => Ok(None),
            _ => {
                let detail = serde_json::from_slice::<Value>(&body).ok().map(|v| v["detail"].clone());
                let text = match detail {
                    Some(Value::String(s)) => s,
                    Some(Value::Array(a)) => a.iter().filter_map(|e| e["msg"].as_str()).collect::<Vec<_>>().join("; "),
                    _ => String::new(),
                };
                Err(if text.is_empty() { format!("The Pi answered with error {status}") } else { format!("The Pi refused: {text}") })
            }
        }
    }

    fn explain(&self, e: &Error) -> String {
        let at = &self.base;
        let tls = match e {
            Error::Io(e) => e.get_ref().is_some_and(|e| e.is::<rustls::Error>()),
            e => matches!(e, Error::Rustls(_) | Error::Tls(_)),
        };
        match e {
            _ if tls => format!("The certificate of {at} isn't trusted. If you made it yourself, tick \"Accept a self-signed certificate\". ({e})"),
            Error::HostNotFound | Error::ConnectionFailed | Error::Io(_) => {
                format!("Can't reach {at}. Check the address, and that the Pi is on and on the same network. ({e})")
            }
            Error::Timeout(_) => format!("{at} didn't answer in time"),
            _ => format!("Couldn't talk to {at}: {e}"),
        }
    }

    fn sprite(&self, body: Option<Vec<u8>>) -> Result<Option<Sprite>, String> {
        body.map(|b| serde_json::from_slice(&b)).transpose().map_err(|e| format!("{} gave an answer this app doesn't understand ({e})", self.base))
    }

    pub fn list(&self) -> Result<Vec<Sprite>, String> {
        #[derive(serde::Deserialize)]
        struct List {
            sprites: Vec<Sprite>,
        }
        let body = self.read(self.agent.get(self.url("")).call(), MAX_JSON)?;
        let list = body.and_then(|b| serde_json::from_slice::<List>(&b).ok());
        list.map(|l| l.sprites).ok_or_else(|| format!("{} isn't a Pixel Pusher (or it needs an update)", self.base))
    }

    fn get(&self, id: &str) -> Result<Option<Sprite>, String> {
        self.sprite(self.read(self.agent.get(self.url(&format!("/{id}"))).call(), MAX_JSON)?)
    }

    pub fn pull(&self, id: &str) -> Result<(Doc, Link), String> {
        let gone = || "That sprite is no longer on the Pi".to_owned();
        let sp = self.get(id)?.ok_or_else(gone)?;
        let mut sheets = vec![];
        for s in &sp.sheets {
            let res = self.agent.get(self.url(&format!("/{id}/sheets/{}", s.id))).call();
            let bytes = self.read(res, MAX_SHEET_BYTES as u64 + 1)?.ok_or_else(gone)?;
            sheets.push(Sheet::from_bytes(s.id.as_str().into(), &s.name, bytes.into())?);
        }
        let ids = sheets.iter().map(|s| (s.id.to_string(), s.id.to_string())).collect();
        let link = Link { server: self.base.clone(), sprite: sp.id.clone(), version: sp.version, sheets: ids };
        Ok((Doc::from_api(&sp, sheets)?, link))
    }

    /// Upload a sheet; `path` "" makes a new sprite of it.
    fn upload(&self, path: &str, sheet: &Sheet, name: &str) -> Result<Option<(Sprite, String)>, String> {
        let boundary = format!("----sprite{}{}", new_id(), new_id());
        let mut b = format!("--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{name}\r\n").into_bytes();
        // The name travels in its own field: a file name can't hold every character.
        b.extend(format!("--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"sheet.{0}\"\r\nContent-Type: image/{0}\r\n\r\n", sheet.ext).bytes());
        b.extend_from_slice(&sheet.bytes);
        b.extend(format!("\r\n--{boundary}--\r\n").bytes());
        let req = self.agent.post(self.url(path)).header("Content-Type", format!("multipart/form-data; boundary={boundary}"));
        let Some(body) = self.read(req.send(&b[..]), MAX_JSON)? else { return Ok(None) };
        let added = serde_json::from_slice::<Value>(&body).ok().and_then(|v| v["added_sheet"].as_str().map(str::to_owned));
        let sp = self.sprite(Some(body))?.expect("a body was given");
        let id = added.or_else(|| sp.sheets.last().map(|s| s.id.clone())).ok_or("The Pi didn't keep the sheet")?;
        Ok(Some((sp, id)))
    }

    fn delete(&self, path: &str) -> Result<Option<Vec<u8>>, String> {
        self.read(self.agent.delete(self.url(path)).call(), MAX_JSON)
    }

    /// Send a sprite. Without a link (or one to another Pi) it's added as a new
    /// one. `force`: overwrite what changed there meanwhile.
    pub fn push(&self, doc: &Doc, link: Option<&Link>, force: bool) -> Result<Push, String> {
        let doc = doc.normalized();
        let link = link.filter(|l| l.server == self.base);
        let mut added = vec![]; // to take back if we fail half way
        let mut new_sprite = None;
        let res = self.try_push(&doc, link, force, &mut added, &mut new_sprite);
        if res.is_err() {
            // Best effort: the Pi may be the thing that failed.
            if let Some(id) = &new_sprite {
                let _ = self.delete(&format!("/{id}"));
            } else if let Some(l) = link {
                for s in &added {
                    let _ = self.delete(&format!("/{}/sheets/{s}", l.sprite));
                }
            }
        }
        res
    }

    fn try_push(&self, doc: &Doc, link: Option<&Link>, force: bool, added: &mut Vec<String>, new_sprite: &mut Option<String>) -> Result<Push, String> {
        let first = doc.sheets.first().ok_or("A sprite needs at least one sheet")?;
        let mut ids: Vec<(Arc<str>, String)> = vec![];
        let mut there = vec![]; // the sheets on the Pi before this
        let id = match link {
            Some(l) => {
                let Some(now) = self.get(&l.sprite)? else { return Ok(Push::Missing) };
                if now.version != l.version && !force {
                    return Ok(Push::Changed);
                }
                there = now.sheets.iter().map(|s| s.id.clone()).collect();
                for s in &doc.sheets {
                    if let Some((_, t)) = l.sheets.iter().find(|(here, t)| *here == *s.id && there.contains(t)) {
                        ids.push((s.id.clone(), t.clone()));
                    }
                }
                l.sprite.clone()
            }
            None => {
                let (sp, sheet) = self.upload("", first, &doc.name)?.ok_or_else(|| format!("{} isn't a Pixel Pusher", self.base))?;
                *new_sprite = Some(sp.id.clone());
                ids.push((first.id.clone(), sheet));
                sp.id
            }
        };
        for s in &doc.sheets {
            if ids.iter().any(|x| x.0 == s.id) {
                continue;
            }
            let Some((_, t)) = self.upload(&format!("/{id}/sheets"), s, &s.name)? else { return Ok(Push::Missing) };
            added.push(t.clone());
            ids.push((s.id.clone(), t));
        }
        let to = |here: &str| ids.iter().find(|x| *x.0 == *here).map(|x| x.1.clone()).unwrap_or_default();
        let json = serde_json::to_vec(&doc.to_api(to)).map_err(|e| e.to_string())?;
        let req = self.agent.put(self.url(&format!("/{id}"))).header("Content-Type", "application/json");
        let Some(mut sp) = self.sprite(self.read(req.send(SendBody::from_owned_reader(std::io::Cursor::new(json))), MAX_JSON)?)? else {
            return Ok(Push::Missing);
        };
        added.clear(); // from here on they are in use
        *new_sprite = None;
        for old in there.iter().filter(|t| !ids.iter().any(|x| x.1 == **t)) {
            if let Some(s) = self.sprite(self.delete(&format!("/{id}/sheets/{old}"))?)? {
                sp = s;
            }
        }
        let sheets = ids.iter().map(|(a, b)| (a.to_string(), b.clone())).collect();
        Ok(Push::Done(Link { server: self.base.clone(), sprite: id, version: sp.version, sheets }))
    }
}

/// Call once at start-up.
pub fn init() {
    // ring lacks post-quantum key exchange, which the Pi's server lacks as well; in
    // return it builds everywhere without cmake.
    #[allow(deprecated)]
    let _ = rustls::crypto::ring::default_provider().install_default();
}

#[cfg(test)]
mod tests {
    use super::address;

    #[test]
    fn addresses() {
        for (typed, want) in [
            ("raspberrypi.local", "http://raspberrypi.local:8000"),
            (" 192.168.1.20 ", "http://192.168.1.20:8000"),
            ("192.168.1.20:80", "http://192.168.1.20:80"),
            ("http://pi.local:8000/#/sprites", "http://pi.local:8000"),
            ("https://panel.example/", "https://panel.example"),
            ("[fe80::1]", "http://[fe80::1]:8000"),
            ("[fe80::1]:9000", "http://[fe80::1]:9000"),
        ] {
            assert_eq!(address(typed).as_deref(), Ok(want), "{typed}");
        }
        for bad in ["", "  ", "ftp://pi", "my pi", "http://"] {
            assert!(address(bad).is_err(), "{bad}");
        }
    }
}
