"""Scenes on the real engine: what happens when the app, the engine or the power goes."""
import asyncio
import io
import json
import signal
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

import app.scene.model as scene_model
import app.scene.plan as plan_mod
import app.scene.runner as runner_mod
import app.sprites.model as sprite_model
from app.config import settings
from app.display import Player
from app.imaging import Frame
from app.scene.model import Scene, Widget
from app.scene.runner import SceneRunner
from app.sprites import SpriteStore
from app.world import WorldStore, create_village
from test_engine import Engine, ask, connected, on_panel, panel, picture, real, running, wait_for  # noqa: F401
from test_world_tiled import simple_zip, tile_layer, tmap

pytestmark = real


class App:
    """What the app does with scenes, from its start to its end."""

    def __init__(self, panel, sprites, worlds, **options):
        self.driver = connected(panel.driver())
        self.player = Player(self.driver)
        self.player.start()
        self.runner = SceneRunner(self.player, None, settings, sprites=sprites, worlds=worlds, **options)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever)
        self._thread.start()
        self.do(self.runner.start())

    def do(self, job):
        return asyncio.run_coroutine_threadsafe(job, self._loop).result(10)

    def world(self):
        """What the status page says about the (only) world."""
        return next(iter(self.runner.status()["worlds"].values()), None)

    def quit(self):
        self.player.shutdown()  # first, as in main.py
        self.do(self.runner.stop())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
        self._loop.close()


@pytest.fixture
def home(panel, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sprite_model, "SPRITES_DIR", tmp_path / "sprites")
    monkeypatch.setattr(sprite_model, "_INDEX_PATH", tmp_path / "sprites.json")
    monkeypatch.setattr(scene_model, "_PATH", tmp_path / "scene.json")
    monkeypatch.setattr(settings, "weather_lat", 0.0)
    monkeypatch.setattr(settings, "weather_lon", 0.0)
    sprites, worlds, apps = SpriteStore(), WorldStore(tmp_path), []

    class Home:
        @staticmethod
        def village(**cfg):
            scene = create_village(worlds, sprites, (64, 64))
            scene.widgets[0].config.update({"clock": "12:00", "weather": "clear", **cfg})
            scene.enabled = True
            scene_model.save_scene(scene)
            return scene

        @staticmethod
        def field():
            """Somewhere to walk for long, without a routine: after a fresh start, everyone
            is back at the edge."""
            cols, rows = 60, 9
            sheet, buffer = Image.new("RGB", (8, 12), "red"), io.BytesIO()
            sheet.save(buffer, "PNG")
            sprite = sprites.add(buffer.getvalue(), "someone.png", "someone")
            grass = {**tile_layer("grass", [1] * cols * rows), "width": cols, "height": rows}
            world = worlds.add(simple_zip(tmap([grass], cols=cols, rows=rows)), "field")
            people = [Widget(id="walker", type="sprite", config={
                "sprite_id": sprite.id, "world": "W", "spawn": "", "triggers": [],
                "brain": {"base": "wander", "speed": 60, "wander": {"radius": 50, "pause": [0, 0]}},
            })]
            scene = Scene(enabled=True, widgets=[
                Widget(id="W", type="world", config={"world_id": world.id, "w": 64, "h": 64, "star": "walker"}), *people])
            scene_model.save_scene(scene)
            return scene

        @staticmethod
        def open(**options):
            apps.append(App(panel, sprites, worlds, **options))
            return apps[-1]

        @staticmethod
        def close():
            apps.pop().quit()

    Home.worlds, Home.sprites = worlds, sprites
    yield Home
    while apps:
        Home.close()


def in_engine(panel):  # noqa: F811
    """The engine's own account of the scene, whether the app is there or not."""
    return ask(panel, "health")[0]["scene"]


def clips(panel):  # noqa: F811
    return {k: s["clip"] for k, s in in_engine(panel)["sprites"].items()}


def moments(panel, seconds):  # noqa: F811
    """How many different pictures there are to see in that time."""
    end, seen = time.monotonic() + seconds, set()
    while time.monotonic() < end:
        seen.add(on_panel(panel).tobytes())
    return len(seen)


def test_a_village_lives_on_when_the_app_is_gone(running, home):  # noqa: F811
    scene = home.village()
    star = scene.widgets[0].config["star"]
    app = home.open()
    wait_for(app.world)
    assert {"time": "12:00", "phase": "day", "weather": "clear"}.items() <= app.world().items()
    assert set(app.world()["npcs"]) == {w.id for w in scene.widgets[1:]}
    app.runner.say("I could go on about this for hours and hours", "talk", 3600)
    wait_for(lambda: clips(running)[star] == "talk")
    assert app.runner.status()["sprites"][star]["saying"]
    wait_for(lambda: app.player.current_frames()[0].image.tobytes() == on_panel(running).tobytes())

    home.close()
    wait_for(lambda: clips(running)[star] != "talk")  # nobody would tell them to stop
    assert moments(running, 2) > 10


def test_everyone_stays_where_they_are_when_the_app_restarts(running, home):  # noqa: F811
    home.field()
    app = home.open()
    where = lambda: in_engine(running)["worlds"]["W"]["npcs"]["walker"]  # noqa: E731
    wait_for(lambda: app.world())
    start = where()
    wait_for(lambda: abs(where()["x"] - start["x"]) > 40, 30)
    home.close()
    before, at = where(), time.monotonic()
    steps = [before]
    watching = threading.Event()

    def watch():
        while not watching.is_set():
            steps.append((in_engine(running)["worlds"].get("W") or {"npcs": {"walker": {"x": -999, "y": 0}}})["npcs"]["walker"])

    watcher = threading.Thread(target=watch)
    watcher.start()
    try:
        app = home.open()
        wait_for(lambda: app.world())
        wait_for(lambda: app.runner._last_pushed.complete)
        time.sleep(0.5)
    finally:
        watching.set()
        watcher.join()
    assert time.monotonic() - at < 20 and len(steps) > 20
    # Nobody walks further than a few pixels from one answer to the next.
    assert max(abs(a["x"] - b["x"]) + abs(a["y"] - b["y"]) for a, b in zip(steps, steps[1:])) < 20


def test_a_scene_comes_back_after_a_crash_of_the_engine(running, home):  # noqa: F811
    home.village()
    app = home.open()
    wait_for(app.world)
    crashed = running.program.process
    crashed.send_signal(signal.SIGKILL)
    crashed.wait(5)
    wait_for(lambda: running.program.process is not crashed)

    def back():
        try:
            return in_engine(running)["worlds"]
        except (OSError, TypeError):
            return False
    wait_for(back)
    assert moments(running, 1) > 5


def test_the_last_scene_is_there_before_the_app(running, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner_mod, "LAST_SCENE", running.folder / "engine-scene.bin")
    monkeypatch.setattr(runner_mod, "_LAST_SCENE_AFTER", 0.3)
    scene = home.village()
    star = scene.widgets[0].config["star"]
    scene.widgets.append(Widget(id="time", type="clock", x=2, y=2))
    scene_model.save_scene(scene)
    app = home.open()
    app.runner.say("Is anyone there?", "talk", 3600)
    wait_for(runner_mod.LAST_SCENE.exists)
    home.close()
    running.program.process.kill()  # the power goes

    def lives():
        try:
            return in_engine(running)["worlds"]
        except (OSError, TypeError):
            return False
    wait_for(lives)
    assert clips(running)[star] != "talk"
    assert moments(running, 1) > 5
    line = json.loads(runner_mod.LAST_SCENE.open("rb").readline())
    assert [layer["kind"] for layer in line["layers"]] == ["fill", "world"]  # no clock that's wrong
    assert "anyone" not in json.dumps(line)

    app = home.open()
    wait_for(app.world)
    app.runner.set_enabled(False)
    assert not runner_mod.LAST_SCENE.exists()
    wait_for(lambda: not any(on_panel(running).tobytes()))


def test_the_app_draws_what_the_engine_turns_down(running, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(plan_mod.Planner, "_clock", lambda *_: "half past never")
    home.village()
    app = home.open()
    wait_for(lambda: not app.player.plays_scenes())
    wait_for(app.world)
    wait_for(lambda: any(on_panel(running).tobytes()))
    assert in_engine(running) is None  # it only gets pictures
    assert moments(running, 2) > 5


def test_something_else_can_come_in_between(running, home):  # noqa: F811
    home.village()
    app = home.open()
    wait_for(app.world)
    assert app.player.is_active()  # so WLED lights stay on with it
    app.player.set_live(picture(9))
    wait_for(lambda: on_panel(running).tobytes() == picture(9).tobytes())
    app.player.clear_live()
    wait_for(lambda: in_engine(running))
    app.player.sleep()
    wait_for(lambda: not any(on_panel(running).tobytes()))
    app.player.wake()
    wait_for(lambda: in_engine(running) and moments(running, 0.5) > 2)
    note = Image.new("RGBA", (64, 64))
    note.paste((255, 0, 255, 255), (0, 0, 64, 8))
    app.player.set_overlay(note)
    wait_for(lambda: on_panel(running).getpixel((0, 0)) == (255, 0, 255))
    wait_for(lambda: app.player.current_frames()[0].image.getpixel((0, 0)) == (255, 0, 255))
    app.player.clear_overlay()
    wait_for(lambda: on_panel(running).getpixel((0, 0)) != (255, 0, 255))
