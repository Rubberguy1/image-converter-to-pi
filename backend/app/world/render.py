"""Draw a world's tile layers once, then cut camera views out of them per tick."""
from __future__ import annotations

import io
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from PIL import Image, ImageOps

from .tiled import FLIP_MASK

_FLIP_H, _FLIP_V = 0x80000000, 0x40000000
log = logging.getLogger(__name__)


def _tile_lookup(world, store):
    """gid → tile image (unflipped), lazily cut from the tileset images."""
    sheets = []
    for ts in world.data["tilesets"]:
        with Image.open(store.tileset_path(world, ts["file"])) as im:
            sheets.append((ts, im.convert("RGBA")))
    sheets.sort(key=lambda s: s[0]["firstgid"], reverse=True)
    cache: dict[int, Image.Image | None] = {}

    def get(gid: int):
        if gid not in cache:
            cache[gid] = None
            for ts, im in sheets:
                if gid >= ts["firstgid"]:
                    i = gid - ts["firstgid"]
                    if i < ts["tilecount"]:
                        c, r = i % ts["columns"], i // ts["columns"]
                        x = ts["margin"] + c * (ts["tile_w"] + ts["spacing"])
                        y = ts["margin"] + r * (ts["tile_h"] + ts["spacing"])
                        cache[gid] = im.crop((x, y, x + ts["tile_w"], y + ts["tile_h"]))
                    break
        return cache[gid]

    return get


def _render(world, store) -> tuple[Image.Image, Image.Image]:
    d = world.data
    below = Image.new("RGBA", (world.w_px, world.h_px), (0, 0, 0, 0))
    above = Image.new("RGBA", below.size, (0, 0, 0, 0))
    tile = _tile_lookup(world, store)
    cols, tw, th = d["cols"], d["tile_w"], d["tile_h"]
    for layer in d["layers"]:
        dst = above if layer["above"] else below
        for k, raw in enumerate(layer["data"]):
            if not raw:
                continue
            im = tile(raw & ~FLIP_MASK)
            if im is None:
                continue
            if raw & _FLIP_H:
                im = ImageOps.mirror(im)
            if raw & _FLIP_V:
                im = ImageOps.flip(im)
            # Tiled anchors taller tiles at the bottom-left of their cell.
            x, y = (k % cols) * tw, (k // cols) * th + th - im.height
            dst.alpha_composite(im, (x, max(0, y)))
    return below, above


class WorldRenderer:
    """Pre-rendered (below, above) layers per world version, least-recently-used,
    at most two worlds kept. A big map takes seconds on a Pi, so the compositor
    asks with `ready()`, which renders on a worker thread and never blocks."""

    def __init__(self, store) -> None:
        self._store = store
        self._cache: dict[tuple, tuple[Image.Image, Image.Image]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="world-render")
        self._pending: dict[tuple, Future] = {}

    def _get(self, key):
        with self._lock:
            hit = self._cache.pop(key, None)
            if hit:
                self._cache[key] = hit  # move to most-recent
            return hit

    def _put(self, key, value) -> None:
        with self._lock:
            while len(self._cache) >= 2:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = value

    def layers(self, world) -> tuple[Image.Image, Image.Image]:
        """Blocking: render now if not cached (off-loop callers and tests)."""
        key = (world.id, world.version)
        hit = self._get(key)
        if hit:
            return hit
        out = _render(world, self._store)
        self._put(key, out)
        return out

    def ready(self, world) -> tuple[Image.Image, Image.Image] | None:
        """Non-blocking: the layers, or None while a background render runs."""
        key = (world.id, world.version)
        hit = self._get(key)
        if hit:
            return hit
        with self._lock:
            if key not in self._pending:
                self._pending[key] = self._pool.submit(self._job, world, key)
        return None

    def _job(self, world, key) -> None:
        try:
            self._put(key, _render(world, self._store))
        except Exception:
            log.warning("world %s render failed", world.id, exc_info=True)
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def wait(self) -> None:
        """Block until queued renders finish (tests)."""
        with self._lock:
            jobs = list(self._pending.values())
        for f in jobs:
            f.result()


def _segments(start: int, length: int, size: int, wrap: bool) -> list[tuple[int, int, int]]:
    """(src, dst, n) runs covering [start, start+length) of an axis of `size`."""
    if not wrap:
        s0, s1 = max(0, start), min(size, start + length)
        return [(s0, s0 - start, s1 - s0)] if s1 > s0 else []
    out, dst = [], 0
    src = start % size
    while dst < length:
        n = min(size - src, length - dst)
        out.append((src, dst, n))
        dst += n
        src = 0
    return out


def crop_view(img: Image.Image, x: int, y: int, w: int, h: int, wrap_x: bool, wrap_y: bool) -> Image.Image:
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for sx, dx, nx in _segments(x, w, img.width, wrap_x):
        for sy, dy, ny in _segments(y, h, img.height, wrap_y):
            out.paste(img.crop((sx, sy, sx + nx, sy + ny)), (dx, dy))
    return out


def overview_png(world, renderer: WorldRenderer, max_side: int = 256) -> bytes:
    # Rendered fresh, not through the shared cache, so browsing the Worlds tab
    # never evicts the world that's live on the panel.
    below, above = renderer._get((world.id, world.version)) or _render(world, renderer._store)
    im = Image.new("RGBA", below.size, (0, 0, 0, 255))
    im.alpha_composite(below)
    im.alpha_composite(above)
    k = max_side / max(im.size)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.NEAREST)
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "PNG")
    return buf.getvalue()
