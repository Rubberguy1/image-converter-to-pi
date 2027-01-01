//! Project files (`.ppsprite`): a zip with `sprite.json` (the same JSON the
//! backend uses) and the sheet images exactly as imported.

use crate::api::Sprite;
use crate::doc::{Doc, Sheet};
use crate::{MAX_SHEET_BYTES, new_id};
use serde::{Deserialize, Serialize};
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Seek, Write};
use std::path::Path;
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

pub const EXTENSION: &str = "ppsprite";
const FORMAT: u32 = 1;
const MAX_SHEETS: usize = 256;
const MAX_JSON: usize = 64 * 1024 * 1024;

/// Which sprite on which Pi a document was fetched from or sent to.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Link {
    pub server: String,
    pub sprite: String,
    /// The server's version when they last agreed.
    pub version: u64,
    /// (sheet id here, sheet id there)
    pub sheets: Vec<(String, String)>,
}

#[derive(Serialize, Deserialize)]
struct Manifest {
    format: u32,
    /// Image file per sheet, in the order of `sprite.sheets`.
    files: Vec<String>,
    sprite: Sprite,
    #[serde(default)]
    link: Option<Link>,
}

pub fn write(out: impl Write + Seek, doc: &Doc, link: Option<&Link>) -> Result<(), String> {
    let doc = doc.normalized();
    let files: Vec<String> = doc.sheets.iter().enumerate().map(|(i, s)| format!("sheets/{i}.{}", s.ext)).collect();
    let manifest = Manifest { format: FORMAT, files, sprite: doc.to_api(str::to_owned), link: link.cloned() };
    let json = serde_json::to_vec_pretty(&manifest).map_err(|e| e.to_string())?;
    let mut zip = ZipWriter::new(out);
    let mut put = |name: &str, bytes: &[u8], method| {
        zip.start_file(name, SimpleFileOptions::default().compression_method(method)).map_err(|e| e.to_string())?;
        zip.write_all(bytes).map_err(|e| e.to_string())
    };
    put("sprite.json", &json, CompressionMethod::Deflated)?;
    for (name, sheet) in manifest.files.iter().zip(&doc.sheets) {
        put(name, &sheet.bytes, CompressionMethod::Stored)?; // already compressed
    }
    zip.finish().map_err(|e| e.to_string())?.flush().map_err(|e| e.to_string())
}

pub fn read(input: impl Read + Seek) -> Result<(Doc, Option<Link>), String> {
    let mut zip = ZipArchive::new(input).map_err(|e| format!("not a sprite project ({e})"))?;
    let mut get = |name: &str, limit: usize| -> Result<Vec<u8>, String> {
        let entry = zip.by_name(name).map_err(|_| format!("the project has no {name}"))?;
        // The size in the header can lie: stop reading at the limit instead.
        let mut buf = vec![];
        entry.take(limit as u64 + 1).read_to_end(&mut buf).map_err(|e| e.to_string())?;
        if buf.len() > limit { Err(format!("{name} is too large")) } else { Ok(buf) }
    };
    let m: serde_json::Value = serde_json::from_slice(&get("sprite.json", MAX_JSON)?).map_err(|e| format!("sprite.json: {e}"))?;
    if m["format"].as_u64().is_some_and(|f| f > u64::from(FORMAT)) {
        return Err("this project was made by a newer version of Sprite Studio".into());
    }
    let mut m = Manifest::deserialize(m).map_err(|e| format!("sprite.json: {e}"))?;
    if m.files.len() != m.sprite.sheets.len() || m.files.len() > MAX_SHEETS {
        return Err("the project's list of sheets is damaged".into());
    }
    let mut sheets: Vec<Sheet> = vec![];
    for (file, info) in m.files.iter().zip(&mut m.sprite.sheets) {
        if info.id.is_empty() || sheets.iter().any(|s| *s.id == *info.id) {
            info.id = new_id();
        }
        let bytes = get(file, MAX_SHEET_BYTES)?;
        sheets.push(Sheet::from_bytes(info.id.as_str().into(), &info.name, bytes.into()).map_err(|e| format!("{file}: {e}"))?);
    }
    Ok((Doc::from_api(&m.sprite, sheets)?, m.link))
}

pub fn load(path: &Path) -> Result<(Doc, Option<Link>), String> {
    read(BufReader::new(File::open(path).map_err(|e| e.to_string())?))
}

/// Written beside the target and moved into place, so a crash or a full disk
/// can't destroy the previous version.
pub fn save(path: &Path, doc: &Doc, link: Option<&Link>) -> Result<(), String> {
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(format!(".{}.tmp", new_id()));
    let tmp = Path::new(&tmp);
    let result = File::create(tmp)
        .map_err(|e| e.to_string())
        .and_then(|f| {
            write(BufWriter::new(&f), doc, link)?;
            f.sync_all().map_err(|e| e.to_string())
        })
        .and_then(|()| std::fs::rename(tmp, path).map_err(|e| e.to_string()));
    if result.is_err() {
        let _ = std::fs::remove_file(tmp);
    }
    result
}
