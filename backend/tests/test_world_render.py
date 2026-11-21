import io

from PIL import Image

from app.world import WorldStore, sample_zip
from app.world.render import WorldRenderer, crop_view, overview_png
from app.world.sample import CANOPY, WALL
from test_world_tiled import make_zip, tile_layer, tileset, tmap


def _store_world(tmp_path, data=None):
    store = WorldStore(tmp_path)
    return store, store.add(data or sample_zip(), None)


def test_layer_sizes_and_tiles(tmp_path):
    store, w = _store_world(tmp_path)
    below, above = WorldRenderer(store).layers(w)
    assert below.size == (256, 128) and above.size == (256, 128)
    assert below.getpixel((0, 0)) == WALL
    canopy = w.data["layers"][1]["data"]
    k = next(i for i, g in enumerate(canopy) if g)
    cx, cy = (k % 32) * 8 + 4, (k // 32) * 8 + 4
    assert above.getpixel((cx, cy)) == CANOPY
    assert above.getpixel((0, 0))[3] == 0


def test_layers_cached(tmp_path):
    store, w = _store_world(tmp_path)
    r = WorldRenderer(store)
    assert r.layers(w)[0] is r.layers(w)[0]


def test_flipped_tile_is_mirrored(tmp_path):
    im = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
    im.paste((0, 0, 255, 255), (4, 0, 8, 8))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    m = tmap([tile_layer("ground", [1 | 0x80000000, 1] + [0] * 10)], [tileset(w=8, h=8)])
    store, w = _store_world(tmp_path, make_zip({"map.tmj": m, "tiles.png": buf.getvalue()}))
    below, _ = WorldRenderer(store).layers(w)
    assert below.getpixel((0, 0)) == (0, 0, 255, 255)  # mirrored: blue on the left
    assert below.getpixel((8, 0)) == (255, 0, 0, 255)  # unflipped


def test_crop_outside_is_transparent():
    img = Image.new("RGBA", (10, 10), (9, 9, 9, 255))
    v = crop_view(img, -4, 0, 8, 8, False, False)
    assert v.size == (8, 8)
    assert v.getpixel((0, 0))[3] == 0 and v.getpixel((3, 5))[3] == 0
    assert v.getpixel((4, 0)) == (9, 9, 9, 255)


def test_wrap_tiles_small_world():
    img = Image.new("RGBA", (10, 10))
    for x in range(10):
        img.paste((x * 20, 0, 0, 255), (x, 0, x + 1, 10))
    v = crop_view(img, 8, 0, 35, 10, True, False)
    for i in range(35):
        assert v.getpixel((i, 3)) == img.getpixel(((8 + i) % 10, 3)), i


def test_wrap_negative_and_vertical():
    img = Image.new("RGBA", (10, 10))
    for y in range(10):
        img.paste((0, y * 20, 0, 255), (0, y, 10, y + 1))
    v = crop_view(img, -3, -23, 4, 12, True, True)
    for j in range(12):
        assert v.getpixel((0, j)) == img.getpixel((0, (-23 + j) % 10)), j


def test_overview_png(tmp_path):
    store, w = _store_world(tmp_path)
    data = overview_png(w, WorldRenderer(store), max_side=128)
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == "PNG" and max(im.size) == 128


def test_overview_does_not_evict_live_layers(tmp_path):
    store = WorldStore(tmp_path)
    worlds = [store.add(sample_zip(), None) for _ in range(3)]
    r = WorldRenderer(store)
    live = r.layers(worlds[0])
    overview_png(worlds[1], r)
    overview_png(worlds[2], r)
    assert r.layers(worlds[0]) is live


def test_cache_hit_counts_as_recent(tmp_path):
    store = WorldStore(tmp_path)
    a, b, c = (store.add(sample_zip(), None) for _ in range(3))
    r = WorldRenderer(store)
    la = r.layers(a)
    r.layers(b)
    r.layers(a)  # a is now the most recent
    r.layers(c)  # evicts b, not a
    assert r.layers(a) is la


def test_ready_renders_in_background(tmp_path):
    store = WorldStore(tmp_path)
    w = store.add(sample_zip(), None)
    r = WorldRenderer(store)
    assert r.ready(w) is None  # first ask starts the job; never blocks the caller
    r.wait()
    assert r.ready(w)[0].size == (256, 128)
