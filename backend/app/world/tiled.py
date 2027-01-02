"""Import a Tiled (mapeditor.org) project, zipped, into Pixel Pusher's world format.

Accepted: one JSON map (.tmj, or .json with "type": "map"), its tilesets
embedded or external (.tsj), and their PNG images. See docs/WORLDS.md for the
conventions (view, wrap_x/wrap_y, `above` layers, `collision`, spots/spawns/
paths/shots/lights). The zip is untrusted input: sizes, entry counts and every path
reference are checked before anything is read.
"""
from __future__ import annotations

import io
import json
import posixpath
import re
import zipfile

from PIL import Image

MAX_ZIP_BYTES = 10 * 1024 * 1024
MAX_ENTRIES = 64
MAX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_WORLD_PX = 2048
MAX_TILESET_PX = 4096
MAX_TILESETS = 16
MAX_TILESET_PIXELS = 4096 * 4096   # summed over all tilesets (each is decoded to RGBA to render)
MAX_CELLS = 256 * 256
MAX_TILE_LAYERS = 16
MAX_LIGHTS = 256
FLIP_MASK = 0x80000000 | 0x40000000 | 0x20000000
_READABLE = (".tmj", ".json", ".tsj", ".png")


class WorldImportError(ValueError):
    """A problem with the uploaded map; the message is shown to the user."""


def _props(obj: dict) -> dict:
    return {p.get("name"): p.get("value") for p in obj.get("properties") or [] if isinstance(p, dict)}


def _light(o: dict) -> dict:
    """An object with class `light`: a point is a lamp, a rectangle is a lit
    window. See ambience.py for how they're drawn."""
    p = _props(o)
    color = str(p.get("color") or "").lstrip("#")
    color = color[-6:]  # Tiled writes colours as #AARRGGBB
    if not re.fullmatch(r"[0-9a-fA-F]{6}", color):
        color = "FFC36B"
    try:
        radius = float(p.get("radius") or 22)
    except (TypeError, ValueError):
        radius = 22.0
    return {"x": float(o.get("x") or 0), "y": float(o.get("y") or 0),
            "w": max(0.0, float(o.get("width") or 0)), "h": max(0.0, float(o.get("height") or 0)),
            "radius": max(2.0, min(96.0, radius)), "color": f"#{color.upper()}",
            "hours": str(p.get("hours") or "")[:16]}


def _resolve(referrer: str, ref: str) -> str:
    """A path referenced from inside the zip, kept inside the zip root."""
    path = posixpath.normpath(posixpath.join(posixpath.dirname(referrer), str(ref).replace("\\", "/")))
    if path.startswith("..") or path.startswith("/") or ":" in path:
        raise WorldImportError(f"'{ref}' points outside the uploaded zip")
    return path


class _Zip:
    def __init__(self, data: bytes) -> None:
        if len(data) > MAX_ZIP_BYTES:
            raise WorldImportError("zip is too large (max 10 MB)")
        try:
            self.z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise WorldImportError("not a zip file — zip your Tiled map, tilesets and images together")
        infos = [i for i in self.z.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRIES:
            raise WorldImportError(f"too many files in the zip (max {MAX_ENTRIES})")
        if sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
            raise WorldImportError("zip contents are too large (max 50 MB uncompressed)")
        self.names = {posixpath.normpath(i.filename.replace("\\", "/")): i for i in infos}

    def read(self, name: str) -> bytes:
        info = self.names.get(name)
        if info is None:
            raise WorldImportError(f"'{name}' is missing from the zip")
        if not name.lower().endswith(_READABLE):
            raise WorldImportError(f"'{name}' isn't a supported file type")
        return self.z.read(info)

    def json(self, name: str) -> dict:
        try:
            data = json.loads(self.read(name))
        except (ValueError, UnicodeDecodeError):
            raise WorldImportError(f"'{name}' isn't valid JSON (save the map as JSON in Tiled)")
        if not isinstance(data, dict):
            raise WorldImportError(f"'{name}' isn't a Tiled file")
        return data


def _find_map(zf: _Zip) -> str:
    maps = [n for n in zf.names if n.lower().endswith(".tmj")]
    if not maps:
        for n in zf.names:
            if n.lower().endswith(".json"):
                try:
                    if json.loads(zf.z.read(zf.names[n])).get("type") == "map":
                        maps.append(n)
                except (ValueError, AttributeError, UnicodeDecodeError):
                    pass
    if not maps:
        raise WorldImportError("no Tiled map found — save it as JSON (.tmj) and include it in the zip")
    if len(maps) > 1:
        raise WorldImportError(f"the zip has more than one map ({', '.join(sorted(maps))}); upload one at a time")
    return maps[0]


def _flatten_layers(layers: list) -> list:
    out = []
    for layer in layers or []:
        if layer.get("type") == "group":
            out.extend(_flatten_layers(layer.get("layers")))
        else:
            out.append(layer)
    return out


def import_tiled_zip(data: bytes) -> tuple[dict, dict[str, bytes]]:
    try:
        return _import(data)
    except WorldImportError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, IndexError,
            zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise WorldImportError(f"the map file is malformed ({type(exc).__name__}: {exc})")


def _import(data: bytes) -> tuple[dict, dict[str, bytes]]:
    zf = _Zip(data)
    map_name = _find_map(zf)
    m = zf.json(map_name)
    if m.get("infinite"):
        raise WorldImportError("infinite maps aren't supported — turn off 'Infinite' in Tiled's map properties")
    if m.get("orientation", "orthogonal") != "orthogonal":
        raise WorldImportError("only orthogonal maps are supported")
    cols, rows = int(m.get("width") or 0), int(m.get("height") or 0)
    tw, th = int(m.get("tilewidth") or 0), int(m.get("tileheight") or 0)
    if min(cols, rows, tw, th) <= 0:
        raise WorldImportError("the map has no size")
    if cols * tw > MAX_WORLD_PX or rows * th > MAX_WORLD_PX:
        raise WorldImportError(f"the map is {cols * tw}×{rows * th} px; the limit is {MAX_WORLD_PX}×{MAX_WORLD_PX}")
    if cols * rows > MAX_CELLS:
        raise WorldImportError(f"the map has {cols * rows:,} tiles; the limit is {MAX_CELLS:,} (e.g. 256×256)")
    if len(m.get("tilesets") or []) > MAX_TILESETS:
        raise WorldImportError(f"too many tilesets (max {MAX_TILESETS})")

    # --- tilesets ---
    tilesets, images, solid_gids, total_px = [], {}, set(), 0
    for i, ref in enumerate(m.get("tilesets") or []):
        firstgid = int(ref.get("firstgid") or 1)
        ts, where = ref, map_name
        if ref.get("source"):
            where = _resolve(map_name, ref["source"])
            ts = zf.json(where)
        if not ts.get("image"):
            raise WorldImportError("image-collection tilesets aren't supported — use a single tileset image")
        img_path = _resolve(where, ts["image"])
        raw = zf.read(img_path)
        try:
            with Image.open(io.BytesIO(raw)) as im:
                iw, ih = im.size
                if im.format != "PNG":
                    raise WorldImportError(f"'{img_path}' must be a PNG")
        except WorldImportError:
            raise
        except Exception:
            raise WorldImportError(f"'{img_path}' isn't a readable image")
        if iw > MAX_TILESET_PX or ih > MAX_TILESET_PX:
            raise WorldImportError(f"'{img_path}' is too large (max {MAX_TILESET_PX} px a side)")
        total_px += iw * ih
        if total_px > MAX_TILESET_PIXELS:
            raise WorldImportError("the tileset images are too large in total (max 4096×4096 px combined)")
        file = f"ts{i}.png"
        images[file] = raw
        stw, sth = int(ts.get("tilewidth") or tw), int(ts.get("tileheight") or th)
        margin, spacing = int(ts.get("margin") or 0), int(ts.get("spacing") or 0)
        columns = int(ts.get("columns") or max(1, (iw - 2 * margin + spacing) // (stw + spacing)))
        tilecount = int(ts.get("tilecount") or columns * max(1, (ih - 2 * margin + spacing) // (sth + spacing)))
        tilesets.append({"file": file, "firstgid": firstgid, "columns": columns, "tilecount": tilecount,
                         "tile_w": stw, "tile_h": sth, "margin": margin, "spacing": spacing})
        for t in ts.get("tiles") or []:
            if (t.get("objectgroup") or {}).get("objects"):
                solid_gids.add(firstgid + int(t.get("id", 0)))

    # --- layers ---
    n = cols * rows
    layers, solid = [], [0] * n
    spots, spawns, paths, shots, lights = {}, {}, {}, {}, []
    for layer in _flatten_layers(m.get("layers")):
        props = _props(layer)
        if layer.get("type") == "tilelayer":
            cells = layer.get("data")
            if not isinstance(cells, list) or len(cells) != n:
                raise WorldImportError(f"layer '{layer.get('name')}' must use CSV/array encoding (Tiled: Map → Tile Layer Format → CSV)")
            cells = [int(c) for c in cells]
            if layer.get("name", "").lower() == "collision" or props.get("collision"):
                for k, c in enumerate(cells):
                    if c:
                        solid[k] = 1
                continue
            for k, c in enumerate(cells):
                if c and (c & ~FLIP_MASK) in solid_gids:
                    solid[k] = 1
            if layer.get("visible", True):
                if len(layers) >= MAX_TILE_LAYERS:
                    raise WorldImportError(f"too many tile layers (max {MAX_TILE_LAYERS})")
                layers.append({"name": str(layer.get("name") or ""), "above": bool(props.get("above")), "data": cells})
        elif layer.get("type") == "objectgroup":
            for o in layer.get("objects") or []:
                name = str(o.get("name") or "").strip()
                kind = str(o.get("class") or o.get("type") or "").lower()
                if kind == "light":  # lights don't need names
                    if len(lights) >= MAX_LIGHTS:
                        raise WorldImportError(f"too many lights (max {MAX_LIGHTS})")
                    lights.append(_light(o))
                    continue
                if not name:
                    continue
                x, y = float(o.get("x") or 0), float(o.get("y") or 0)
                if o.get("polyline") or o.get("polygon"):
                    pts = o.get("polyline") or o.get("polygon")
                    paths[name] = {"points": [[x + float(p["x"]), y + float(p["y"])] for p in pts],
                                   "closed": bool(o.get("polygon"))}
                    continue
                w, h = float(o.get("width") or 0), float(o.get("height") or 0)
                if kind == "shot":
                    shots[name] = [x + w / 2, y + h / 2]
                elif o.get("point"):
                    (spawns if kind == "spawn" else spots)[name] = [x, y]

    mp = _props(m)
    view = str(mp.get("view") or "topdown").lower()
    world = {
        "name": posixpath.splitext(posixpath.basename(map_name))[0],
        "view": "side" if view == "side" else "topdown",
        "wrap_x": bool(mp.get("wrap_x")), "wrap_y": bool(mp.get("wrap_y")),
        "tile_w": tw, "tile_h": th, "cols": cols, "rows": rows,
        "tilesets": tilesets, "layers": layers, "solid": solid,
        "spots": spots, "spawns": spawns, "paths": paths, "shots": shots, "lights": lights,
    }
    return world, images
