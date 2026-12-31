import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.scene.model as scene_model
import app.sprites.model as sprite_model
from app.api.routes import router
from app.scene.model import Scene, Widget, load_named, save_named
from app.scene.runner import SceneRunner
from app.sprites import SpriteStore
from app.world import WorldStore, create_village
from app.world.sim import Grid, find_path
from test_world_scene import env, npc, world_widget  # noqa: F401  (env is a fixture)
from app.world import sample_zip


@pytest.fixture
def town(tmp_path, monkeypatch):
    monkeypatch.setattr(sprite_model, "SPRITES_DIR", tmp_path / "sprites")
    monkeypatch.setattr(sprite_model, "_INDEX_PATH", tmp_path / "sprites.json")
    monkeypatch.setattr(scene_model, "_PATH", tmp_path / "scene.json")
    monkeypatch.setattr(scene_model, "_SCENES_DIR", tmp_path / "scenes")
    sprites, worlds = SpriteStore(), WorldStore(tmp_path)
    settings = SimpleNamespace(content_size=(64, 64), weather_lat=0.0, weather_lon=0.0, weather_unit="celsius")
    runner = SceneRunner(Mock(), Mock(), settings, sprites=sprites, worlds=worlds)
    runner._world_renderer.ready = runner._world_renderer.layers
    return SimpleNamespace(runner=runner, sprites=sprites, worlds=worlds, settings=settings)


def open_village(town, clock, **cfg):
    scene = create_village(town.worlds, town.sprites, (64, 64))
    scene.widgets[0].config.update({"clock": clock, "weather": "clear", **cfg})
    town.runner.scene = scene
    return scene, scene.widgets[0].id, scene.widgets[0].config["star"]


def tick(town, scene, seconds):
    for _ in range(int(seconds * 10)):
        for st in town.runner._world_states.values():
            st["last"] -= 0.1
        img = town.runner.render(scene)
    return img


def test_everyone_can_get_everywhere_they_go(town):
    scene, wid, _ = open_village(town, "12:00")
    data = town.worlds.get(scene.widgets[0].config["world_id"]).data
    grid = Grid(data)
    tiles = {n: grid.tile_at(x, y - 1) for n, (x, y) in data["spots"].items()}
    assert not [n for n, t in tiles.items() if grid.solid(*t)]
    for a in tiles.values():
        for b in tiles.values():
            assert a == b or find_path(grid, a, b)[-1] == b
    for w in scene.widgets[1:]:
        assert {s["spot"] for s in w.config["brain"]["routine"]} <= set(tiles)


def test_villagers_follow_the_clock(town):
    scene, wid, star = open_village(town, "12:00")
    tick(town, scene, 0.1)
    day = town.runner.status()["worlds"][wid]
    assert (day["time"], day["phase"]) == ("12:00", "day") and not day["npcs"][star]["inside"]
    scene.widgets[0].config["clock"] = "23:00"  # bedtime: walks home, then goes in
    tick(town, scene, 0.5)
    assert town.runner.status()["worlds"][wid]["npcs"][star]["moving"]
    tick(town, scene, 40)
    night = town.runner.status()["worlds"][wid]
    assert night["phase"] == "night" and night["npcs"][star] | {"x": 0, "y": 0} == {
        "x": 0, "y": 0, "moving": False, "inside": True, "arrived": True, "spot": "home_helper"}


def test_the_star_steps_out_to_speak_then_goes_back_in(town):
    scene, wid, star = open_village(town, "03:00")
    r = town.runner
    drawn = []
    real = r._draw_sprite
    r._draw_sprite = lambda base, w, *a, **k: (drawn.append(w.id), real(base, w, *a, **k))[1]
    tick(town, scene, 0.2)
    assert star not in drawn
    r.say("Server is down", duration=0.5)
    tick(town, scene, 0.2)
    assert star in drawn
    st = r._sprite_states[star]
    st.say_until = 0.0
    st.bubble_started -= 60  # finished talking
    tick(town, scene, 0.2)
    drawn.clear()
    tick(town, scene, 0.2)
    assert star not in drawn


def test_live_options_missing_leaves_old_scenes_as_they_were(env):  # noqa: F811
    w = env.worlds.add(sample_zip(), None)
    old = Scene(widgets=[world_widget(w.id), npc(env.sprite.id, "n1", spawn="a")])
    off = Scene(widgets=[world_widget(w.id, clock="off", weather="off", camera="star"), npc(env.sprite.id, "n1", spawn="a")])
    night = Scene(widgets=[world_widget(w.id, clock="00:30"), npc(env.sprite.id, "n1", spawn="a")])
    base = env.runner.render(old, at_ms=0).tobytes()
    assert env.runner.render(off, at_ms=0).tobytes() == base
    assert env.runner.render(night, at_ms=0).tobytes() != base


def test_tour_shows_more_than_one_place(town, monkeypatch):
    scene, wid, _ = open_village(town, "12:00", camera="tour")
    seen, clock = set(), time.monotonic()
    for i in range(12):
        monkeypatch.setattr("app.scene.runner.time.monotonic", lambda t=clock + i * 20: t)
        town.runner._world_states.clear()
        town.runner.render(scene)
        cam = town.runner._world_states[wid]["camera"]
        seen.add((round(cam.x), round(cam.y)))
    assert len(seen) >= 4


def test_a_dead_weather_server_never_blocks_the_panel(town):
    town.settings.weather_lat, town.settings.weather_lon = 41.9, -87.6
    town.runner.scene = Scene(widgets=[Widget(id="w", type="weather")])
    calls = []

    async def hang(*a, **k):
        calls.append(1)
        await asyncio.sleep(0.05)
        raise httpx.ConnectTimeout("no route")

    async def go():
        town.runner._client.get = hang
        for _ in range(5):
            t0 = time.perf_counter()
            town.runner._maybe_refresh_weather()
            assert time.perf_counter() - t0 < 0.02
            await asyncio.sleep(0.03)

    asyncio.run(go())
    assert calls == [1]  # one attempt, then it waits before trying again


def test_weather_is_only_fetched_when_something_shows_it(town):
    town.settings.weather_lat = 41.9
    town.runner.scene = Scene(widgets=[Widget(id="W", type="world", config={"weather": "rain"})])
    town.runner._maybe_refresh_weather()
    assert town.runner._weather_task is None


@pytest.fixture
def client(town):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.worlds, app.state.sprites, app.state.scene = town.worlds, town.sprites, town.runner
    return TestClient(app)


def test_village_endpoint_saves_one_scene(client, town):
    first = client.post("/api/worlds/village").json()
    assert first == {"scene": "Village", "created": True}
    assert client.post("/api/worlds/village").json() == {"scene": "Village", "created": False}
    assert len(town.worlds.list()) == 1 and len(town.sprites.list()) == 6
    scene = load_named("Village")
    assert scene.widgets[0].config["clock"] == "real" and len(scene.widgets) == 7


def test_village_never_overwrites_your_scene(client):
    save_named("Village", Scene(widgets=[Widget(id="mine", type="clock")]))
    assert client.post("/api/worlds/village").json()["scene"] == "Village 2"
    assert load_named("Village").widgets[0].id == "mine"


def test_village_is_rebuilt_if_its_map_was_deleted(client, town):
    client.post("/api/worlds/village")
    town.worlds.delete(town.worlds.list()[0].id)
    assert client.post("/api/worlds/village").json() == {"scene": "Village 2", "created": True}
