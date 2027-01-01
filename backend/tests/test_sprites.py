"""Sprite model, renderer and API. The golden cases are shared with the browser
studio and the native app (testdata/sprite-golden.json)."""
import io
import json
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import app.scene.runner as runner_mod
import app.sprites.model as model
from app.api.routes import router
from app.scene.model import Scene, Widget
from app.scene.runner import SceneRunner
from app.sprites import Clip, Region, SpriteRenderer, SpriteStore, anchor_offset, load_sheet
from app.sprites.render import _key_transparent

GOLDEN = json.loads((Path(__file__).parents[2] / "testdata" / "sprite-golden.json").read_text(encoding="utf-8"))
RED, BLUE, PINK = (255, 0, 0, 255), (0, 0, 255, 255), (255, 0, 255, 255)


def png(w, h, color=(0, 0, 0, 0), dots=()) -> bytes:
    im = Image.new("RGBA", (w, h), color)
    for x, y, c in dots:
        im.putpixel((x, y), c)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "SPRITES_DIR", tmp_path / "sprites")
    monkeypatch.setattr(model, "_INDEX_PATH", tmp_path / "sprites.json")
    return SpriteStore()


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.sprites = store
    app.state.scene = SimpleNamespace(_sprite_renderer=SpriteRenderer(store))
    return TestClient(app)


def reg(id, **kw):
    return {"id": id, "x": 0, "y": 0, "w": 16, "h": 16, "cols": 1, "rows": 1, **kw}


# --- golden cases ---
@pytest.mark.parametrize("case", GOLDEN["cells"])
def test_golden_cells(case):
    r = Region(id="r", **case["region"])
    assert [[l, t, rt - l, b - t] for l, t, rt, b in r.cells()] == case["rects"]


@pytest.mark.parametrize("case", GOLDEN["fitted"], ids=lambda c: c["why"])
def test_golden_fitted(case):
    f = Region("r", "", "", *case["region"]).fitted(*case["sheet"])
    assert [f.x, f.y, f.w, f.h, f.cols, f.rows, f.gap_x, f.gap_y] == case["want"]


@pytest.mark.parametrize("case", GOLDEN["anchor"])
def test_golden_anchor(case):
    assert list(anchor_offset(case["anchor"], *case["box"], *case["frame"])) == case["want"]


@pytest.mark.parametrize("case", GOLDEN["timing"], ids=lambda c: c["why"])
def test_golden_timing(case):
    c = Clip(list(range(case["frames"])), case["fps"], case["loop"], case["durations"])
    assert [[t, c.index_at(t)] for t, _ in case["at"]] == case["at"]


@pytest.mark.parametrize("case", GOLDEN["key"], ids=lambda c: c["why"])
def test_golden_key(store, case):
    im = Image.new("RGBA", (len(case["in"]), 1))
    im.putdata([tuple(bytes.fromhex(p)) for p in case["in"]])
    buf = io.BytesIO()
    im.save(buf, "PNG")
    sp = store.add(buf.getvalue(), "k.png")
    store.update(sp.id, {"transparent": case["transparent"]})
    assert ["%02x%02x%02x%02x" % p for p in load_sheet(sp).getdata()] == case["want"]


# --- model ---
def test_key_transparent_only_touches_exact_matches():
    rnd = random.Random(3)
    im = Image.new("RGBA", (40, 40))
    im.putdata([(rnd.choice((1, 2)), rnd.choice((5, 6)), 9, rnd.choice((255, 80))) for _ in range(1600)])
    out = _key_transparent(im, (1, 5, 9))
    assert list(out.getdata()) == [(*p[:3], 0) if p[:3] == (1, 5, 9) else p for p in im.getdata()]


def test_bad_upload_leaves_nothing_behind(store, tmp_path):
    with pytest.raises(Exception):
        store.add(b"not an image", "x.png")
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_oversized_sheet_is_refused(store, monkeypatch):
    monkeypatch.setattr(model, "MAX_SHEET_PIXELS", 100)
    with pytest.raises(ValueError, match="limit"):
        store.add(png(16, 16), "big.png")


def test_removing_a_sheet_keeps_clips_on_their_own_tiles(store):
    sp = store.add(png(64, 16), "a.png")
    a = sp.sheets[0].id
    _, b = store.add_sheet(sp.id, png(32, 16), "b.png")
    store.update(sp.id, {
        "regions": [reg("ra", sheet=a, cols=4), reg("rb", sheet=b.id, cols=2)],
        "clips": {"attack": {"frames": [4, 5, 4], "durations": [10, 20, 30]}, "mixed": {"frames": [0, 5]}, "walk": {"frames": [0, 1]}},
    })
    store.remove_sheet(sp.id, a)
    assert sp.clips["attack"].frames == [0, 1, 0] and sp.clips["attack"].durations == [10, 20, 30]
    assert sp.clips["mixed"].frames == [1]
    assert sp.clips["walk"].frames == []


def test_changing_only_the_regions_keeps_clips_on_their_tiles(store):
    sp = store.add(png(64, 64), "a.png")
    store.update(sp.id, {"regions": [reg("a", cols=2), reg("b", y=16, cols=2)], "clips": {"c": {"frames": [2, 3]}}})
    store.update(sp.id, {"regions": [reg("a", cols=4), reg("b", y=16, cols=2)]})
    assert sp.clips["c"].frames == [4, 5]


def test_grid_past_the_edge_is_trimmed_without_renumbering_clips(store):
    sp = store.add(png(32, 32), "a.png")
    store.update(sp.id, {"regions": [reg("r", cols=3, rows=2)], "clips": {"c": {"frames": [2, 3, 4], "durations": [1, 2, 3]}}})
    assert (sp.regions[0].cols, sp.regions[0].rows) == (2, 2)
    # Tile (2, 0) is off the sheet; tiles (0, 1) and (1, 1) are now numbers 2 and 3.
    assert sp.clips["c"].frames == [2, 3] and sp.clips["c"].durations == [2, 3]


def test_duplicate_region_ids_are_split(store):
    sp = store.add(png(32, 32), "a.png")
    store.update(sp.id, {"regions": [reg("r"), reg("r", x=16)]})
    assert len({r.id for r in sp.regions}) == 2


def test_durations_and_flip_survive_a_reload(store):
    sp = store.add(png(64, 16), "a.png")
    store.update(sp.id, {"clips": {"w": {"frames": [0, 1], "durations": [100, 250], "flip": True}}})
    again = SpriteStore().get(sp.id)
    assert again.clips["w"] == Clip([0, 1], 6.0, True, [100, 250], True)
    assert again.clips["w"].period_ms == 350 and again.clips["w"].min_frame_ms == 100


# --- renderer ---
def test_tile_over_the_edge_keeps_its_size(store):
    sp = store.add(png(24, 16, dots=[(16, 0, RED)]), "a.png")
    store.update(sp.id, {"regions": [reg("r", cols=2)]})
    f = SpriteRenderer(store).frames(sp, 2, False)
    assert [im.size for im in f] == [(32, 32), (32, 32)]
    assert f[1].getpixel((0, 0)) == RED and f[1].getpixel((20, 0))[3] == 0


def test_renderer_cuts_lazily_and_follows_edits(store):
    sp = store.add(png(64, 16, dots=[(0, 0, RED), (15, 0, BLUE)]), "a.png")
    r = SpriteRenderer(store)
    f = r.frames(sp, 1, False)
    assert len(f) == 4 and not f._cache
    assert f[0].getpixel((0, 0)) == RED and len(f._cache) == 1
    assert r.frames(sp, 1, False) is f
    assert r.frames(sp, 1, True)[0].getpixel((0, 0)) == BLUE
    store.update(sp.id, {"regions": [reg("r", x=16)]})
    assert len(r.frames(sp, 1, False)) == 1


def test_frame_cache_is_bounded(store):
    sp = store.add(png(64, 16), "a.png")
    f = SpriteRenderer(store).frames(sp, 1, False)
    f.MAX_CACHED_PIXELS = 2 * 256
    assert [im.size for im in f] == [(16, 16)] * 4 and len(f._cache) == 2


def test_unreadable_sheet_is_not_retried_every_tick(store, monkeypatch):
    sp = store.add(png(16, 16), "a.png")
    sp.sheet_path().unlink()
    r, calls = SpriteRenderer(store), []
    monkeypatch.setattr("app.sprites.render.load_sheet", lambda *a: calls.append(1) or (_ for _ in ()).throw(OSError()))
    assert r.frames(sp, 1, False) is None and r.frames(sp, 1, False) is None
    assert len(calls) == 1


def test_compositor_plays_durations_and_flip(store, monkeypatch):
    monkeypatch.setattr(runner_mod, "load_scene", lambda: Scene())
    monkeypatch.setattr(runner_mod, "save_scene", lambda scene: None)
    sp = store.add(png(8, 4, dots=[(0, 0, RED), (4, 0, BLUE)]), "a.png")
    store.update(sp.id, {"regions": [reg("r", w=4, h=4, cols=2)],
                         "clips": {"idle": {"frames": [0, 1], "durations": [100, 400], "flip": True}}})
    run = SceneRunner(Mock(), Mock(), SimpleNamespace(content_size=(16, 16)), sprites=store)
    scene = Scene(widgets=[Widget(id="s", type="sprite", x=0, y=0, config={"sprite_id": sp.id, "triggers": [], "bubble": {"enabled": False}})])
    # Mirrored, so the dot is at the right edge of the 4 px tile.
    seen = [run.render(scene, at_ms=t).convert("RGB").getpixel((3, 0)) for t in (0, 99, 100, 499, 500)]
    assert seen == [RED[:3], RED[:3], BLUE[:3], BLUE[:3], RED[:3]]


# --- API ---
def test_api_list_is_light_and_detail_is_full(client):
    sid = client.post("/api/sprites", files={"file": ("a.png", png(64, 16), "image/png")}).json()["id"]
    item = client.get("/api/sprites").json()["sprites"][0]
    assert "frames" not in item and item["frame_count"] == 4
    assert len(client.get(f"/api/sprites/{sid}").json()["frames"]) == 4


def test_api_preview_uses_durations_and_flip(client):
    sid = client.post("/api/sprites", files={"file": ("a.png", png(32, 16, dots=[(0, 0, RED), (31, 0, BLUE)]), "image/png")}).json()["id"]
    r = client.put(f"/api/sprites/{sid}", json={"clips": {"idle": {"frames": [0, 1], "durations": [100, 400], "flip": True}}})
    assert r.json()["clips"]["idle"]["durations"] == [100, 400]
    gif = Image.open(io.BytesIO(client.get(f"/api/sprites/{sid}/preview?clip=idle&scale=1").content))
    assert gif.info["duration"] == 100 and gif.convert("RGB").getpixel((15, 0))[0] > 200
    gif.seek(1)
    assert gif.info["duration"] == 400 and gif.convert("RGB").getpixel((0, 0))[2] > 200


def test_api_sheets_are_cached_for_good_and_thumb_works(client):
    j = client.post("/api/sprites", files={"file": ("a.png", png(64, 16), "image/png")}).json()
    assert "immutable" in client.get(j["sheets"][0]["url"]).headers["cache-control"]
    assert client.get(j["thumb_url"]).headers["content-type"] == "image/png"
    assert client.post("/api/sprites", files={"file": ("a.png", b"junk", "image/png")}).status_code == 400
