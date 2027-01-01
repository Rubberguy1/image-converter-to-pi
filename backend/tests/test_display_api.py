"""Clear, sleep and wake, with the real player and scene loop on a pretend panel."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from starlette.routing import Match

import app.scene.runner as runner_mod
from app.api.routes import router
from app.display.player import Player
from app.imaging import Frame
from app.scene.model import Background, Scene, Widget
from app.scene.runner import SceneRunner


@pytest.fixture
def pi(monkeypatch):
    monkeypatch.setattr(runner_mod, "load_scene", lambda: Scene(background=Background("color", "#FF0000")))
    monkeypatch.setattr(runner_mod, "save_scene", lambda scene: None)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    player = app.state.player = Player(Mock())
    scene = app.state.scene = SceneRunner(player, Mock(), SimpleNamespace(content_size=(4, 4)))
    return SimpleNamespace(post=TestClient(app).post, player=player, scene=scene)


def showing(pi):
    return pi.player.now_showing().source


def run_scene(pi, *steps, gap=0.02):
    """Runs the scene loop, and each step a moment after the one before."""

    async def go():
        task = asyncio.create_task(pi.scene._loop())
        for step in steps:
            await asyncio.sleep(gap)
            step()
        await asyncio.sleep(gap)
        task.cancel()

    asyncio.run(go())


def test_clear_blanks_the_panel_and_turns_the_scene_off(pi):
    pi.player.play([Frame(Image.new("RGB", (4, 4)))], "cat.png")
    pi.scene.set_enabled(True)
    run_scene(pi)
    assert showing(pi) == "scene"

    assert pi.post("/api/display/stop").status_code == 200
    run_scene(pi)
    assert (showing(pi), pi.scene.scene.enabled) == ("idle", False)
    assert not pi.player.is_active()


def test_clear_doesnt_flash_up_an_older_picture(pi, monkeypatch):
    pi.player.play([Frame(Image.new("RGB", (4, 4)))], "cat.png")
    pi.scene.set_enabled(True)
    run_scene(pi)
    after, clear_scene = [], pi.player.clear_scene
    monkeypatch.setattr(pi.player, "clear_scene", lambda: (clear_scene(), after.append(showing(pi))))
    pi.post("/api/display/stop")
    assert after == ["idle"]


def test_clear_without_a_scene_or_anything_else(pi):
    assert pi.post("/api/display/stop").json() == {"ok": True}
    assert showing(pi) == "idle"


def test_sleep_and_wake_bring_back_what_was_showing(pi):
    pi.scene.set_enabled(True)
    run_scene(pi)
    assert pi.post("/api/display/sleep").json() == {"ok": True, "asleep": True}
    assert showing(pi) == "off"
    run_scene(pi)  # the scene going on doesn't wake the panel
    assert (showing(pi), pi.scene.scene.enabled) == ("off", True)
    assert pi.post("/api/display/wake").json() == {"ok": True, "asleep": False}
    assert showing(pi) == "scene"


def test_clear_while_the_weather_is_being_fetched(pi, monkeypatch):
    fetches = []

    async def slow_fetch(lat, lon):
        fetches.append("started")
        await asyncio.sleep(0.03)
        fetches.append("done")

    monkeypatch.setattr(pi.scene, "_fetch_weather", slow_fetch)
    pi.scene._settings.weather_lat = pi.scene._settings.weather_lon = 1.0
    pi.scene.scene.widgets.append(Widget(id="w", type="weather"))
    pi.scene.set_enabled(True)
    run_scene(pi, lambda: (pi.scene.set_enabled(False), fetches.append("off")), lambda: None)
    assert fetches == ["started", "off", "done"]
    assert showing(pi) == "idle"


def test_off_and_on_again_shows_an_unchanged_scene(pi):
    pi.scene.set_enabled(True)
    run_scene(pi)
    pi.scene.set_enabled(False)
    pi.scene.set_enabled(True)
    run_scene(pi)
    assert showing(pi) == "scene"


def test_no_route_hides_another():
    """A fixed path declared after a pattern that fits it is never reached."""
    for route in router.routes:
        if "{" in route.path or not getattr(route, "methods", None):
            continue
        for method in route.methods:
            scope = {"type": "http", "path": route.path, "method": method, "root_path": ""}
            first = next(r for r in router.routes if r.matches(scope)[0] is Match.FULL)
            assert first is route, f"{method} {route.path} goes to {first.path}"
