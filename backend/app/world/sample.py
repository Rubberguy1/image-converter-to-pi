"""A tiny built-in Tiled project so worlds can be tried without drawing a map.

Produces the same zip a user would upload (map JSON + embedded tileset + PNG),
so it exercises the real importer. 32×16 tiles of 8 px, looping horizontally.
"""
from __future__ import annotations

import io
import json
import random
import zipfile

from PIL import Image, ImageDraw

T = 8
COLS, ROWS = 32, 16
# Tile colours (also used by tests to recognise tiles in rendered layers).
GRASS = (46, 120, 62, 255)
WALL = (92, 84, 100, 255)
CANOPY = (30, 160, 70, 255)
TRUNK = (110, 70, 40, 255)
SAND = (196, 170, 110, 255)
SKY = (40, 60, 110, 255)
# Tile ids in the tileset (gid = id + 1).
G_GRASS, G_WALL, G_CANOPY, G_TRUNK, G_SAND, G_SKY = 1, 2, 3, 4, 5, 6


def _tileset_png() -> bytes:
    im = Image.new("RGBA", (6 * T, T), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, T - 1, T - 1], fill=GRASS)
    d.point([(2, 3), (5, 6)], fill=(70, 150, 80, 255))
    d.rectangle([T, 0, 2 * T - 1, T - 1], fill=WALL)
    d.line([(T, 3), (2 * T - 1, 3)], fill=(70, 64, 80, 255))
    d.ellipse([2 * T, 0, 3 * T - 1, T - 1], fill=CANOPY)  # canopy: round, transparent corners
    d.rectangle([3 * T, 0, 4 * T - 1, T - 1], fill=GRASS)
    d.rectangle([3 * T + 3, 0, 3 * T + 4, T - 1], fill=TRUNK)
    d.rectangle([4 * T, 0, 5 * T - 1, T - 1], fill=SAND)
    d.rectangle([5 * T, 0, 6 * T - 1, T - 1], fill=SKY)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _layer(name, cells, above=False):
    layer = {"type": "tilelayer", "name": name, "data": cells, "width": COLS, "height": ROWS,
             "visible": True, "opacity": 1, "x": 0, "y": 0}
    if above:
        layer["properties"] = [{"name": "above", "type": "bool", "value": True}]
    return layer


def _point(name, x, y, cls=""):
    return {"name": name, "class": cls, "x": x, "y": y, "point": True, "width": 0, "height": 0}


def sample_zip(view: str = "topdown") -> bytes:
    side = view == "side"
    ground = [G_SKY if side else G_GRASS] * (COLS * ROWS)
    canopy = [0] * (COLS * ROWS)
    idx = lambda c, r: r * COLS + c  # noqa: E731
    if side:
        for c in range(COLS):
            ground[idx(c, ROWS - 1)] = ground[idx(c, ROWS - 2)] = G_WALL
        for c in range(4, 11):
            ground[idx(c, 10)] = G_WALL
        for c in range(18, 25):
            ground[idx(c, 7)] = G_WALL
        spawns = [_point("a", 6 * T, (ROWS - 2) * T, "spawn"), _point("b", 20 * T, (ROWS - 2) * T, "spawn")]
        square = (16 * T, (ROWS - 2) * T)
    else:
        for c in range(COLS):
            ground[idx(c, 0)] = ground[idx(c, ROWS - 1)] = G_WALL
        for c in range(12, 20):
            for r in range(6, 10):
                ground[idx(c, r)] = G_SAND
        rng = random.Random(7)
        for _ in range(14):
            c, r = rng.randrange(1, COLS - 1), rng.randrange(3, ROWS - 2)
            if ground[idx(c, r)] == G_GRASS and not 11 <= c <= 20:
                ground[idx(c, r)] = G_TRUNK
                canopy[idx(c, r - 1)] = G_CANOPY
                canopy[idx(c, r - 2)] = G_CANOPY
        spawns = [_point("a", 4 * T + 4, 5 * T), _point("b", 26 * T + 4, 12 * T)]
        for s in spawns:
            s["class"] = "spawn"
        square = (16 * T, 8 * T)
    m = {
        "type": "map", "version": "1.10", "orientation": "orthogonal", "renderorder": "right-down",
        "infinite": False, "width": COLS, "height": ROWS, "tilewidth": T, "tileheight": T,
        "properties": [{"name": "view", "type": "string", "value": "side" if side else "topdown"},
                       {"name": "wrap_x", "type": "bool", "value": True}],
        "tilesets": [{
            "firstgid": 1, "name": "sample", "image": "sample_tiles.png", "imagewidth": 6 * T, "imageheight": T,
            "tilewidth": T, "tileheight": T, "columns": 6, "tilecount": 6, "margin": 0, "spacing": 0,
            "tiles": [{"id": G_WALL - 1, "objectgroup": {"objects": [{"x": 0, "y": 0, "width": T, "height": T}]}},
                      {"id": G_TRUNK - 1, "objectgroup": {"objects": [{"x": 3, "y": 0, "width": 2, "height": T}]}}],
        }],
        "layers": [
            _layer("ground", ground),
            _layer("canopy", canopy, above=True),
            {"type": "objectgroup", "name": "objects", "objects": [
                *spawns,
                _point("town_square", *square),
                {"name": "square", "class": "shot", "x": square[0] - 32, "y": square[1] - 32, "width": 64, "height": 64},
            ]},
        ],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"sample_{'side' if side else 'topdown'}.tmj", json.dumps(m))
        z.writestr("sample_tiles.png", _tileset_png())
    return buf.getvalue()
