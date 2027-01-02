"""The starter village: a small top-down town drawn in code, with a helper and
five neighbours who keep daily routines. It goes through the same Tiled importer
and sprite store as anything you upload, so every part can be edited or swapped.
"""
from __future__ import annotations

import io
import json
import random
import uuid
import zipfile

from PIL import Image, ImageDraw

T = 8
COLS, ROWS = 48, 32
SCENE_NAME = "Village"

INK = (38, 34, 48)
GRASS, GRASS_D, GRASS_L = (74, 142, 74), (62, 126, 68), (98, 166, 84)
DIRT, DIRT_D = (198, 164, 112), (176, 142, 96)
STONE, STONE_D = (168, 168, 176), (142, 142, 154)
WATER, WATER_L = (58, 124, 190), (104, 170, 222)
LEAF, LEAF_D, LEAF_L = (44, 120, 66), (32, 94, 56), (84, 158, 78)
WOOD, WOOD_D = (132, 88, 54), (98, 64, 42)
WALL, WALL_D = (236, 220, 188), (204, 184, 150)
GLASS = (150, 190, 214)


# --- tiles ---
class _Tiles:
    """Packs 8 px tiles into one tileset sheet and hands back their gids."""
    COLUMNS = 16

    def __init__(self) -> None:
        self.tiles: list[Image.Image] = []
        self.seen: dict[bytes, int] = {}

    def block(self, im: Image.Image) -> list[list[int]]:
        """Cut a picture into rows of gids (0 where a tile is fully transparent)."""
        rows = []
        for y in range(0, im.height, T):
            row = []
            for x in range(0, im.width, T):
                tile = im.crop((x, y, x + T, y + T))
                if tile.getchannel("A").getextrema()[1] == 0:
                    row.append(0)
                    continue
                key = tile.tobytes()
                if key not in self.seen:
                    self.tiles.append(tile)
                    self.seen[key] = len(self.tiles)
                row.append(self.seen[key])
            rows.append(row)
        return rows

    def png(self) -> tuple[bytes, int, int]:
        rows = -(-len(self.tiles) // self.COLUMNS)
        sheet = Image.new("RGBA", (self.COLUMNS * T, rows * T), (0, 0, 0, 0))
        for i, tile in enumerate(self.tiles):
            sheet.paste(tile, (i % self.COLUMNS * T, i // self.COLUMNS * T))
        buf = io.BytesIO()
        sheet.save(buf, "PNG")
        return buf.getvalue(), sheet.width, sheet.height


def _new(w: int, h: int, fill=(0, 0, 0, 0)):
    im = Image.new("RGBA", (w * T, h * T), fill)
    return im, ImageDraw.Draw(im)


def _speckled(rng, base, specks, n=5):
    im, d = _new(1, 1, base)
    for _ in range(n):
        d.point((rng.randrange(T), rng.randrange(T)), fill=rng.choice(specks))
    return im


def _cobble():
    im, d = _new(1, 1, STONE)
    d.line([(0, 3), (7, 3)], fill=STONE_D)
    d.line([(0, 7), (7, 7)], fill=STONE_D)
    d.line([(3, 0), (3, 3)], fill=STONE_D)
    d.line([(7, 4), (7, 7)], fill=STONE_D)
    return im


def _pond(rng, w=11, h=8):
    im, d = _new(w, h)
    d.ellipse([1, 1, w * T - 2, h * T - 2], fill=(214, 190, 136))  # sandy bank
    d.ellipse([4, 4, w * T - 5, h * T - 5], fill=(46, 104, 170))
    d.ellipse([5, 7, w * T - 6, h * T - 5], fill=WATER)
    for _ in range(26):
        x, y = rng.randrange(14, w * T - 18), rng.randrange(12, h * T - 12)
        d.line([(x, y), (x + rng.randrange(2, 5), y)], fill=WATER_L)
    return im


def _flower(rng, color):
    im, d = _new(1, 1)
    for x, y in ((1, 2), (5, 5)):
        d.point([(x, y - 1), (x - 1, y), (x + 1, y), (x, y + 1)], fill=color)
        d.point((x, y), fill=(255, 226, 120))
    return im


def _crop_row():
    im, d = _new(1, 1, (120, 84, 56))
    d.line([(0, 7), (7, 7)], fill=(98, 66, 46))
    for x in (1, 5):
        d.rectangle([x, 2, x + 1, 5], fill=LEAF_L)
        d.point((x, 1), fill=(236, 120, 70))
    return im


def _tree():
    """2×3 tiles: the canopy (top two rows, drawn over people) and the trunk."""
    im, d = _new(2, 3)
    d.ellipse([3, 19, 12, 23], fill=(50, 108, 58))
    d.rectangle([6, 14, 9, 21], fill=WOOD_D)
    d.line([(7, 14), (7, 21)], fill=WOOD)
    d.ellipse([0, 2, 15, 16], fill=LEAF_D)
    d.ellipse([1, 1, 14, 13], fill=LEAF)
    d.ellipse([3, 2, 9, 7], fill=LEAF_L)
    d.point([(11, 5), (12, 9), (5, 11), (9, 12)], fill=LEAF_L)
    return im


def _house(roof, sign=None):
    """5×5 tiles: three rows of roof, two of front, door in the middle."""
    dark = tuple(round(c * 0.74) for c in roof)
    light = tuple(min(255, round(c * 1.2)) for c in roof)
    im, d = _new(5, 5)
    d.rectangle([2, 20, 37, 39], fill=WALL)
    d.rectangle([2, 36, 37, 39], fill=WALL_D)
    d.line([(2, 24), (37, 24)], fill=WALL_D)
    d.line([(2, 20), (2, 39)], fill=WOOD_D)
    d.line([(37, 20), (37, 39)], fill=WOOD_D)
    d.polygon([(4, 3), (35, 3), (39, 23), (0, 23)], fill=roof)
    for i, y in enumerate((7, 11, 15, 19)):
        d.line([(4 - i, y), (35 + i, y)], fill=dark)
    d.line([(5, 3), (34, 3)], fill=light)
    d.line([(0, 23), (39, 23)], fill=dark)
    d.rectangle([27, 0, 31, 7], fill=(150, 104, 92))  # chimney
    d.line([(27, 0), (31, 0)], fill=(112, 76, 70))
    d.rectangle([16, 28, 23, 39], fill=WOOD_D)
    d.rectangle([17, 29, 22, 39], fill=WOOD)
    d.point((21, 34), fill=(244, 206, 110))
    for x in (6, 28):
        d.rectangle([x - 1, 28, x + 6, 34], fill=WOOD_D)
        d.rectangle([x, 29, x + 5, 33], fill=GLASS)
    if sign:
        d.rectangle([14, 24, 25, 27], fill=sign)
        d.rectangle([17, 25, 22, 26], fill=(255, 244, 214))
    return im


def _stall(a, b):
    """3×3 tiles: a striped awning (over people) and a counter."""
    im, d = _new(3, 3)
    d.rectangle([1, 8, 2, 23], fill=WOOD_D)
    d.rectangle([21, 8, 22, 23], fill=WOOD_D)
    d.rectangle([0, 16, 23, 22], fill=WOOD)
    d.line([(0, 16), (23, 16)], fill=(168, 118, 76))
    for x, c in ((4, (232, 92, 72)), (8, (246, 190, 82)), (12, (120, 186, 92)), (16, (232, 92, 72))):
        d.rectangle([x, 14, x + 2, 16], fill=c)
    for i in range(6):
        d.rectangle([i * 4, 2, i * 4 + 3, 9], fill=a if i % 2 else b)
        d.point([(i * 4, 10), (i * 4 + 3, 10)], fill=(0, 0, 0, 0))
        d.rectangle([i * 4 + 1, 10, i * 4 + 2, 10], fill=a if i % 2 else b)
    return im


def _fountain():
    im, d = _new(3, 3)
    d.ellipse([0, 5, 23, 23], fill=STONE_D)
    d.ellipse([0, 3, 23, 20], fill=(204, 204, 212))
    d.ellipse([3, 6, 20, 17], fill=WATER)
    d.arc([5, 8, 18, 15], 200, 340, fill=WATER_L)
    d.rectangle([10, 3, 13, 12], fill=(204, 204, 212))
    d.ellipse([7, 0, 16, 5], fill=STONE)
    d.ellipse([9, 0, 14, 3], fill=WATER_L)
    return im


def _lamp():
    im, d = _new(1, 2)
    d.rectangle([3, 5, 4, 14], fill=INK)
    d.rectangle([2, 15, 5, 15], fill=INK)
    d.rectangle([2, 1, 5, 5], fill=INK)
    d.rectangle([3, 2, 4, 4], fill=(255, 226, 150))
    return im


def _bench():
    im, d = _new(2, 1)
    d.rectangle([1, 1, 14, 2], fill=WOOD)
    d.rectangle([1, 4, 14, 5], fill=(168, 118, 76))
    d.rectangle([2, 6, 3, 7], fill=WOOD_D)
    d.rectangle([12, 6, 13, 7], fill=WOOD_D)
    return im


def _fence():
    im, d = _new(1, 1)
    d.line([(0, 3), (7, 3)], fill=(196, 160, 112))
    d.line([(0, 5), (7, 5)], fill=(170, 134, 92))
    d.rectangle([3, 1, 4, 7], fill=(196, 160, 112))
    return im


# (name, roof, column, row, sign, evening hours the windows are lit)
HOUSES = [
    ("home_wren", (196, 84, 78), 4, 5, None, "17:00-21:30"),
    ("home_moss", (92, 136, 92), 12, 5, None, "17:00-22:00"),
    ("home_helper", (74, 142, 178), 31, 5, None, "17:00-23:30"),
    ("bakery", (214, 142, 66), 39, 5, (120, 66, 52), "03:30-21:00"),
    ("home_reed", (134, 104, 164), 5, 21, None, "16:00-23:00"),
]
LAMPS = [(17, 12), (30, 12), (17, 21), (30, 21), (10, 16), (37, 16), (33, 25)]


def village_zip() -> bytes:
    rng = random.Random(5)
    tiles = _Tiles()
    one = lambda im: tiles.block(im)[0][0]  # noqa: E731
    idx = lambda c, r: r * COLS + c  # noqa: E731
    empty = lambda: [0] * (COLS * ROWS)  # noqa: E731

    grass = [one(_speckled(rng, GRASS, [GRASS_D, GRASS_L], n)) for n in (0, 3, 5, 4)]
    dirt = [one(_speckled(rng, DIRT, [DIRT_D, (212, 180, 128)], 4)) for _ in range(3)]
    ground = [rng.choice(grass) for _ in range(COLS * ROWS)]
    things, over, solid = empty(), empty(), empty()
    lights, points = [], {}
    busy: set[tuple[int, int]] = set()

    def fill(layer, c0, r0, c1, r1, pick):
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                layer[idx(c, r)] = pick() if callable(pick) else pick
                busy.add((c, r))

    def stamp(im, c, r, over_rows=0, blocks=None):
        """Place a picture: its top rows over people, the rest under them."""
        for dr, row in enumerate(tiles.block(im)):
            for dc, gid in enumerate(row):
                if gid:
                    (over if dr < over_rows else things)[idx(c + dc, r + dr)] = gid
                busy.add((c + dc, r + dr))
                if blocks and blocks(dc, dr):
                    solid[idx(c + dc, r + dr)] = 1

    # Paths first: everything else is laid on top of them.
    road = lambda: rng.choice(dirt)  # noqa: E731
    fill(ground, 3, 17, 44, 18, road)
    fill(ground, 23, 22, 24, 27, road)
    for name, _, c, r, _, _ in HOUSES:
        top, bottom = (r + 5, 17) if r < 17 else (r + 5, r + 6)
        fill(ground, c + 2, top, c + 2, bottom, road)
    fill(ground, 7, 27, 24, 27, road)
    fill(ground, 18, 13, 29, 22, one(_cobble()))

    for name, roof, c, r, sign, hours in HOUSES:
        stamp(_house(roof, sign), c, r, over_rows=3, blocks=lambda dc, dr: dr >= 1 and not (dc == 2 and dr == 4))
        points[name] = ((c + 2.5) * T, (r + 5) * T)
        for wx in (6, 28):
            lights.append({"x": c * T + wx, "y": r * T + 29, "width": 6, "height": 5, "hours": hours, "radius": 16})
    stamp(_fountain(), 22, 16, over_rows=0, blocks=lambda dc, dr: True)
    stamp(_stall((226, 86, 76), (250, 240, 224)), 19, 13, over_rows=2, blocks=lambda dc, dr: dr == 2)
    stamp(_stall((72, 132, 196), (250, 240, 224)), 26, 13, over_rows=2, blocks=lambda dc, dr: dr == 2)
    for c, r in ((20, 21), (26, 21)):
        stamp(_bench(), c, r, blocks=lambda dc, dr: True)
    for c, r in LAMPS:
        stamp(_lamp(), c, r, over_rows=1, blocks=lambda dc, dr: dr == 1)
        lights.append({"x": c * T + 4, "y": r * T + 3, "radius": 26})

    # The pond, with a jetty to fish from.
    pond = tiles.block(_pond(rng))
    for dr, row in enumerate(pond):
        for dc, gid in enumerate(row):
            c, r = 34 + dc, 21 + dr
            if gid:
                things[idx(c, r)] = gid
                # Solid where the tile's middle is water; the bank can be walked on.
                solid[idx(c, r)] = int(((dc - 5) / 5.1) ** 2 + ((dr - 3.5) / 3.6) ** 2 <= 1)
                busy.add((c, r))
    plank, d = _new(1, 1, (164, 122, 80))
    d.line([(0, 0), (7, 0)], fill=WOOD)
    d.line([(0, 4), (7, 4)], fill=WOOD)
    for c in range(34, 38):
        things[idx(c, 24)], solid[idx(c, 24)] = one(plank), 0
        busy.add((c, 24))
    fill(ground, 33, 19, 33, 24, road)

    # The vegetable garden, fenced on three sides.
    for r in range(21, 25):
        fill(ground, 12, r, 15, r, one(_crop_row()) if r % 2 else road)
    for c in range(11, 17):
        things[idx(c, 20)], solid[idx(c, 20)] = one(_fence()), 1
        busy.add((c, 20))

    # Woods round the edge, then a few trees and flowers in the open.
    canopy = _tree()

    def tree(c, r):
        cells = [(c + dc, r + dr) for dc in range(2) for dr in range(3)]
        if any(not (0 <= x < COLS and 0 <= y < ROWS) or (x, y) in busy for x, y in cells):
            return
        stamp(canopy, c, r, over_rows=2, blocks=lambda dc, dr: dr == 2)

    for c in range(0, COLS, 2):
        tree(c, 0)
        tree(c, ROWS - 3)
    for r in range(3, ROWS - 3, 3):
        tree(0, r)
        tree(COLS - 2, r)
    for c, r in ((10, 11), (20, 6), (26, 5), (28, 8), (36, 10), (40, 13), (6, 12), (13, 12), (43, 18), (27, 24), (19, 24), (30, 27), (2, 19)):
        tree(c, r)
    blooms = [one(_flower(rng, c)) for c in ((240, 110, 130), (250, 250, 250), (180, 130, 230))]
    for _ in range(70):
        c, r = rng.randrange(2, COLS - 2), rng.randrange(3, ROWS - 3)
        if (c, r) not in busy:
            things[idx(c, r)] = rng.choice(blooms)
    for c in range(COLS):  # nobody walks off the map
        solid[idx(c, 0)] = solid[idx(c, ROWS - 1)] = 1
    for r in range(ROWS):
        solid[idx(0, r)] = solid[idx(COLS - 1, r)] = 1

    points.update({
        "square": (24 * T, 20 * T), "fountain": (21.5 * T, 18 * T), "market": (20.5 * T, 17 * T),
        "bakery_stall": (27.5 * T, 17 * T), "bench": (21.5 * T, 21 * T), "garden": (14.5 * T, 24 * T),
        "jetty": (37.5 * T, 25 * T), "west_road": (8 * T, 18 * T), "east_road": (41 * T, 18 * T),
    })
    shots = {"square": (24, 17), "homes": (11, 10), "bakery": (39, 9), "pond": (38, 24), "garden": (12, 23)}

    sheet, sw, sh = tiles.png()
    objects = [{"name": n, "class": "", "x": x, "y": y, "point": True, "width": 0, "height": 0} for n, (x, y) in points.items()]
    objects += [{"name": n, "class": "shot", "x": c * T, "y": r * T, "point": True, "width": 0, "height": 0} for n, (c, r) in shots.items()]
    objects += [{
        "name": "", "class": "light", "x": li["x"], "y": li["y"], "point": "width" not in li,
        "width": li.get("width", 0), "height": li.get("height", 0),
        "properties": [{"name": "radius", "type": "float", "value": li["radius"]},
                       {"name": "hours", "type": "string", "value": li.get("hours", "")}],
    } for li in lights]
    layer = lambda name, data, **props: {  # noqa: E731
        "type": "tilelayer", "name": name, "data": data, "width": COLS, "height": ROWS, "visible": True, "opacity": 1,
        "x": 0, "y": 0, "properties": [{"name": k, "type": "bool", "value": v} for k, v in props.items()]}
    m = {
        "type": "map", "version": "1.10", "orientation": "orthogonal", "renderorder": "right-down", "infinite": False,
        "width": COLS, "height": ROWS, "tilewidth": T, "tileheight": T,
        "properties": [{"name": "view", "type": "string", "value": "topdown"}],
        "tilesets": [{"firstgid": 1, "name": "village", "image": "village_tiles.png", "imagewidth": sw, "imageheight": sh,
                      "tilewidth": T, "tileheight": T, "columns": tiles.COLUMNS, "tilecount": len(tiles.tiles),
                      "margin": 0, "spacing": 0}],
        "layers": [layer("ground", ground), layer("things", things), layer("over", over, above=True),
                   layer("collision", solid, collision=True),
                   {"type": "objectgroup", "name": "places", "objects": objects}],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("village.tmj", json.dumps(m))
        z.writestr("village_tiles.png", sheet)
    return buf.getvalue()


# --- the people ---
FW, FH = 10, 14
# Frame order in every sheet below.
F_IDLE, F_BLINK, F_DOWN1, F_DOWN2, F_UP, F_UP1, F_UP2, F_SIDE, F_SIDE1, F_SIDE2, F_TALK, F_ARMS1, F_ARMS2, F_SLEEP = range(14)
CLIPS = {
    "idle": {"frames": [F_IDLE] * 9 + [F_BLINK], "fps": 4, "loop": True},
    "walk": {"frames": [F_DOWN1, F_IDLE, F_DOWN2, F_IDLE], "fps": 7, "loop": True},
    "walk_down": {"frames": [F_DOWN1, F_IDLE, F_DOWN2, F_IDLE], "fps": 7, "loop": True},
    "walk_up": {"frames": [F_UP1, F_UP, F_UP2, F_UP], "fps": 7, "loop": True},
    "walk_side": {"frames": [F_SIDE1, F_SIDE, F_SIDE2, F_SIDE], "fps": 7, "loop": True},
    "talk": {"frames": [F_TALK, F_IDLE], "fps": 7, "loop": True},
    "dance": {"frames": [F_ARMS1, F_ARMS2], "fps": 4, "loop": True},
    "wave": {"frames": [F_ARMS1, F_IDLE], "fps": 4, "loop": True},
    "sleep": {"frames": [F_SLEEP], "fps": 1, "loop": True},
}


def _person(d, ox, look, view="down", step=0, eyes="open", mouth=False, arms=0):
    skin, hair, top, legs, hat = look
    dark = tuple(round(c * 0.75) for c in top)
    # legs: the lifted foot is a pixel shorter
    l_up, r_up = step == 1, step == 2
    if view == "side":
        d.rectangle([ox + 3 - (step == 1), 11, ox + 4 - (step == 1), 13 - (step == 2)], fill=legs)
        d.rectangle([ox + 5 + (step == 1), 11, ox + 6 + (step == 1), 13 - (step == 1)], fill=legs)
    else:
        d.rectangle([ox + 3, 11, ox + 4, 13 - l_up], fill=legs)
        d.rectangle([ox + 5, 11, ox + 6, 13 - r_up], fill=legs)
    d.rectangle([ox + 2, 7, ox + 7, 11], fill=top)
    d.line([(ox + 2, 11), (ox + 7, 11)], fill=dark)
    if arms:
        for x, lift in ((ox + 1, arms == 1), (ox + 8, arms == 2)):
            d.line([(x, 4 if lift else 8), (x, 7 if lift else 10)], fill=top)
            d.point((x, 3 if lift else 10), fill=skin)
    elif view == "side":
        d.line([(ox + 4, 8), (ox + 4, 10)], fill=dark)
        d.point((ox + 4, 10), fill=skin)
    else:
        for x in (ox + 1, ox + 8):
            d.line([(x, 8), (x, 9)], fill=dark)
            d.point((x, 10), fill=skin)
    # head
    d.rectangle([ox + 2, 2, ox + 7, 6], fill=skin)
    d.rectangle([ox + 2, 1, ox + 7, 2], fill=hair)
    if view == "up":
        d.rectangle([ox + 2, 1, ox + 7, 5], fill=hair)
    elif view == "side":
        d.rectangle([ox + 2, 1, ox + 4, 5], fill=hair)
        d.point((ox + 6, 4), fill=INK if eyes == "open" else skin)
    else:
        d.point([(ox + 2, 3), (ox + 7, 3)], fill=hair)
        if eyes == "open":
            d.point([(ox + 3, 4), (ox + 6, 4)], fill=INK)
        else:
            d.point([(ox + 3, 5), (ox + 6, 5)], fill=tuple(round(c * 0.7) for c in skin))
        if mouth:
            d.line([(ox + 4, 6), (ox + 5, 6)], fill=(150, 60, 60))
    if hat:
        d.line([(ox + 1, 2), (ox + 8, 2)], fill=hat)
        d.rectangle([ox + 3, 0, ox + 6, 1], fill=hat)


def _robot(d, ox, look, view="down", step=0, eyes="open", mouth=False, arms=0):
    """The helper: a little robot with a screen for a face and a lit antenna."""
    shell, trim, screen, glow, _ = look
    d.rectangle([ox + 3, 12, ox + 4, 13 - (step == 1)], fill=trim)
    d.rectangle([ox + 5, 12, ox + 6, 13 - (step == 2)], fill=trim)
    d.rectangle([ox + 2, 8, ox + 7, 11], fill=shell)
    d.point((ox + 4 if view != "up" else ox + 5, 10), fill=glow)
    for x, lift in ((ox + 1, arms == 1), (ox + 8, arms == 2)):
        d.line([(x, 5 if lift else 8), (x, 8 if lift else 10)], fill=trim)
    d.rectangle([ox + 1, 2, ox + 8, 7], fill=shell)
    d.line([(ox + 1, 7), (ox + 8, 7)], fill=trim)
    d.line([(ox + 5, 0), (ox + 5, 1)], fill=trim)
    d.point((ox + 5, 0), fill=(255, 196, 84))
    if view != "up":
        x0, x1 = (ox + 4, ox + 8) if view == "side" else (ox + 2, ox + 7)
        d.rectangle([x0, 3, x1, 6], fill=screen)
        ex = [(ox + 6, 4), (ox + 8, 4)] if view == "side" else [(ox + 3, 4), (ox + 6, 4)]
        d.point(ex if eyes == "open" else [(x, 5) for x, _ in ex], fill=glow)
        if mouth:
            d.line([(ox + 4, 6), (ox + 5, 6)], fill=glow)
    else:
        d.rectangle([ox + 3, 4, ox + 6, 5], fill=trim)


def character_png(draw, look) -> bytes:
    im = Image.new("RGBA", (FW * 14, FH), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    frames = [{}, {"eyes": "shut"}, {"step": 1}, {"step": 2}, {"view": "up"}, {"view": "up", "step": 1}, {"view": "up", "step": 2},
              {"view": "side"}, {"view": "side", "step": 1}, {"view": "side", "step": 2}, {"mouth": True},
              {"arms": 1, "mouth": True}, {"arms": 2, "mouth": True}, {"eyes": "shut"}]
    for i, kw in enumerate(frames):
        draw(d, i * FW, look, **kw)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _stops(*rows):
    return [{"at": at, "spot": spot, "do": do} for at, spot, do in rows]


# name, how it's drawn, colours (skin, hair, top, legs, hat), its day
CAST = [
    ("Pip (helper)", _robot, ((226, 232, 240), (122, 138, 160), (28, 40, 66), (92, 232, 255), None),
     _stops(("07:00", "square", "wander"), ("09:30", "market", "wander"), ("12:00", "bench", "stand"), ("13:00", "garden", "wander"),
            ("15:30", "east_road", "wander"), ("18:00", "square", "wander"), ("22:30", "home_helper", "inside"))),
    ("Olive the baker", _person, ((238, 194, 158), (96, 58, 44), (240, 236, 226), (120, 98, 92), (250, 250, 250)),
     _stops(("04:00", "bakery", "inside"), ("07:30", "bakery_stall", "stand"), ("13:00", "square", "wander"), ("15:00", "bakery", "inside"),
            ("17:30", "bakery_stall", "stand"), ("19:30", "bakery", "inside"))),
    ("Moss the gardener", _person, ((176, 124, 88), (60, 44, 40), (92, 146, 82), (82, 84, 120), (214, 184, 108)),
     _stops(("06:30", "garden", "wander"), ("12:00", "bench", "stand"), ("13:15", "garden", "wander"), ("18:00", "square", "wander"), ("21:30", "home_moss", "inside"))),
    ("Reed the angler", _person, ((244, 208, 176), (206, 120, 62), (70, 104, 168), (70, 66, 84), None),
     _stops(("05:30", "jetty", "stand"), ("11:00", "market", "wander"), ("14:00", "jetty", "stand"), ("19:00", "fountain", "wander"), ("23:00", "home_reed", "inside"))),
    ("Wren", _person, ((142, 96, 70), (40, 34, 44), (232, 104, 112), (62, 70, 110), None),
     _stops(("08:00", "west_road", "wander"), ("11:30", "fountain", "wander"), ("16:00", "square", "wander"), ("20:30", "home_wren", "inside"))),
    ("Ash the night watch", _person, ((220, 170, 134), (180, 180, 192), (72, 66, 104), (44, 42, 58), (52, 48, 76)),
     _stops(("07:00", "home_reed", "inside"), ("18:30", "west_road", "wander"), ("21:00", "square", "wander"), ("01:00", "east_road", "wander"), ("04:00", "square", "wander"))),
]


def create_village(worlds, sprites, size: tuple[int, int]):
    """Add the map and its people to the libraries and return a ready scene."""
    from ..scene.model import Background, Scene, Widget

    cw, ch = size
    world = worlds.add(village_zip(), "Village")
    wid = uuid.uuid4().hex[:12]
    people = []
    for name, draw, look, routine in CAST:
        sp = sprites.add(character_png(draw, look), "character.png", name)
        sprites.update(sp.id, {
            "regions": [{"id": "all", "name": "frames", "x": 0, "y": 0, "w": FW, "h": FH, "cols": 14, "rows": 1}],
            "clips": CLIPS, "transparent": "none", "anchor": "bottom-center"})
        people.append(Widget(id=uuid.uuid4().hex[:12], type="sprite", config={
            "sprite_id": sp.id, "scale": 1, "w": FW, "h": FH, "world": wid,
            "brain": {"base": "wander", "wander": {"radius": 4, "pause": [1.5, 6]}, "speed": 18, "routine": routine}}))
    widget = Widget(id=wid, type="world", config={
        "world_id": world.id, "w": cw, "h": ch, "star": people[0].id, "smoothing": 0.12,
        "clock": "real", "weather": "real", "camera": "star", "template": "village"})
    return Scene(enabled=True, background=Background(type="color", color="#000000"), widgets=[widget, *people])
