"""The engine plays scenes by itself, and without it the app draws them. These tests hold the
two against each other, pixel by pixel, while everything happens that can happen in a scene.
They need native/engine's replay program:

    cd native/engine && cargo build --release -p pixel-draw --example replay

PIXEL_REPLAY=/path/to/another tests another build, like the one the web app previews scenes
with: native/engine/web/replay.mjs.
"""
import io
import json
import os
import random
import subprocess
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image, ImageChops

import app.scene.plan as plan_mod
import app.scene.render as render_mod
import app.scene.runner as runner_mod
import app.sprites.model as sprite_model
import app.world.ambience as ambience_mod
from app.music.base import NowPlaying
from app.scene.model import Background, Scene, Widget
from app.scene.plan import ScenePlan
from app.scene.preview import PreviewPlanner
from app.scene.runner import SceneRunner
from app.sprites import SpriteStore
from app.world import WorldStore, create_village

ENGINE = Path(__file__).resolve().parents[2] / "native" / "engine"
PLACES = [os.environ.get("PIXEL_REPLAY"), ENGINE / "target/release/examples/replay", ENGINE / "target/debug/examples/replay"]
REPLAY = next((Path(p) for p in PLACES if p and Path(p).exists()), None)
needs_replay = pytest.mark.skipif(REPLAY is None, reason="native/engine's replay program isn't built")
SEED = 7
WORDS = "hi there you have a new message from supercalifragilisticexpialidocious ♪ ok 12:30 é\nnext line".split(" ")


class Replay:
    """The engine's drawing code, at a time of our choosing."""

    def __init__(self, size):
        self.size, self._has = size, set()
        self._run = subprocess.Popen([REPLAY], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._say({"size": size})

    def _say(self, message, data=b""):
        line = message if isinstance(message, bytes) else json.dumps(message).encode() + b"\n"
        self._run.stdin.write(line + data)
        self._run.stdin.flush()

    def show(self, plan: ScenePlan) -> None:
        for layer in plan.layers:
            if layer["kind"] == "world":
                layer["seed"] = SEED
        plan = ScenePlan(plan.layers, plan.parts)
        line, new = plan.message(self._has)
        self._has = set(plan.parts)
        data = b"".join(part.pixels() for part in new)
        self._say(b'{"bytes": %d, "update": %s}\n' % (len(data), line.strip()), data)

    def draw(self, now, local):
        self._say({"now": now, "local": {
            "hour": local.tm_hour, "minute": local.tm_min, "second": local.tm_sec,
            "day_of_year": local.tm_yday, "utc_offset": local.tm_gmtoff,
        }})
        w, h = self.size
        pixels = self._run.stdout.read(w * h * 3)
        assert len(pixels) == w * h * 3, "the replay program ended"
        return Image.frombytes("RGB", self.size, pixels), json.loads(self._run.stdout.readline())

    def close(self):
        self._run.stdin.close()
        self._run.wait(5)
        self._run.stdout.close()


class Clock:
    """Stands in for the time module."""

    def __init__(self):
        self.now, self.epoch = 5000.0, 1_790_000_000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now

    def localtime(self, *_):
        return time.localtime(self.epoch)

    def advance(self, seconds):
        # In steps that are exact in seconds and in nanoseconds: both have to agree on
        # which side of a deadline it is.
        seconds = round(seconds * 512) / 512
        self.now += seconds
        self.epoch += seconds


class Music:
    def __init__(self):
        self.track = self.heard = None
        art = Image.linear_gradient("L").resize((40, 40))
        buffer = io.BytesIO()
        Image.merge("RGB", (art, ImageChops.invert(art), art.rotate(90))).save(buffer, "PNG")
        self._art = buffer.getvalue()

    def now_playing(self):
        return self.track or NowPlaying(False)

    def art_bytes(self):
        return self._art if self.track else None


class Worlds:
    """Made-up maps."""

    def __init__(self):
        self.made = {}

    def get(self, world_id):
        return self.made.get(world_id)


class Stage:
    """A scene with everything around it, drawn by both."""

    def __init__(self, tmp_path, monkeypatch, size=(64, 64)):
        monkeypatch.setattr(sprite_model, "SPRITES_DIR", tmp_path / "sprites")
        monkeypatch.setattr(sprite_model, "_INDEX_PATH", tmp_path / "sprites.json")
        monkeypatch.setattr(runner_mod, "load_scene", lambda: Scene())
        monkeypatch.setattr(runner_mod, "save_scene", lambda scene: None)
        self.clock = Clock()
        for module in (runner_mod, plan_mod, ambience_mod):
            monkeypatch.setattr(module, "time", self.clock)
        # Both leave out a widget that fails, so that would go unnoticed.
        for module in (runner_mod, plan_mod):
            monkeypatch.setattr(module.log, "debug", self.noticed)
        monkeypatch.setattr(render_mod, "datetime", SimpleNamespace(now=lambda: datetime.fromtimestamp(self.clock.epoch)))
        # Villagers wander at random: the same way for both.
        monkeypatch.setattr(runner_mod, "random", SimpleNamespace(Random=lambda *seed: random.Random(*(seed or (SEED,)))))
        self.sprites, self.worlds, self.layers = SpriteStore(), Worlds(), {}
        self.settings = SimpleNamespace(content_size=size, weather_lat=52.4, weather_lon=4.9, weather_unit="celsius",
                                        music_spin_frames=12, music_spin_seconds=3.0)
        self.music, self.notifications = Music(), Mock(current=Mock(return_value=None))
        monkeypatch.setattr(runner_mod, "current_levels", lambda: self.music.heard)
        self.runner = SceneRunner(Mock(), Mock(), self.settings, music=self.music, sprites=self.sprites, worlds=self.worlds)
        self.runner.attach_notifications(self.notifications)
        self.runner._world_renderer.ready = lambda world: self.layers[world.id]
        self.runner._submit_music_render = lambda key, fn: self.runner._music_cache.setdefault(key, fn())
        self.runner._blend_at = self.clock.now
        self.replay = Replay(size)
        self.scene = Scene()

    @staticmethod
    def noticed(message, *args, exc_info=False):
        if exc_info:
            raise

    def add_village(self, tmp_path):
        store = WorldStore(tmp_path)
        scene = create_village(store, self.sprites, self.settings.content_size)
        world = store.get(scene.widgets[0].config["world_id"])
        self.worlds.made[world.id] = world
        from app.world.render import _render
        self.layers[world.id] = _render(world, store)
        return scene

    def both(self):
        """(drawn by the app, drawn by the engine, what the engine says about it)"""
        self.runner.scene = self.scene
        self.runner._update_signals()
        self.runner._planner.plan(self.scene)  # album art is there from the second time on
        self.replay.show(self.runner._planner.plan(self.scene))
        theirs, answer = self.replay.draw(self.clock.now, self.clock.localtime())
        return self.runner.render(self.scene).convert("RGB"), theirs, answer

    def check(self, context=""):
        ours, theirs, answer = self.both()
        box = ImageChops.difference(ours, theirs).getbbox()
        if box:
            folder = os.environ.get("KEEP_DIFFERENCES")
            if folder:
                pair = Image.new("RGB", (ours.width * 2 + 4, ours.height), (255, 0, 255))
                pair.paste(ours, (0, 0))
                pair.paste(theirs, (ours.width + 4, 0))
                pair.resize((pair.width * 6, pair.height * 6), Image.NEAREST).save(Path(folder) / f"{context}.png")
            raise AssertionError(f"{context}: different in {box}, {answer.get('scene')}")
        return ours, answer


@pytest.fixture
def stage(tmp_path, monkeypatch):
    made = []

    def make(size=(64, 64)):
        made.append(Stage(tmp_path, monkeypatch, size))
        return made[-1]

    yield make
    for one in made:
        one.replay.close()
        one.runner._music_executor.shutdown()


def noise(rng, size, levels=(0, 60, 130, 200, 255), clear=0.3):
    """A picture of random pixels, some see-through."""
    out = Image.new("RGBA", size)
    out.putdata([
        tuple(rng.choice(levels) for _ in range(3)) + ((rng.choice((0, 0, 0, 90, 200)) if rng.random() < clear else 255),)
        for _ in range(size[0] * size[1])
    ])
    return out


def random_sprite(rng, stage):
    sheet, buffer = noise(rng, (48, 32)), io.BytesIO()
    sheet.save(buffer, "PNG")
    sprite = stage.sprites.add(buffer.getvalue(), "someone.png", "someone")
    regions = [{"id": "r1", "x": 0, "y": 0, "w": rng.choice((6, 8, 11)), "h": rng.choice((8, 12)), "cols": 3, "rows": 2}]
    if rng.random() < 0.5:
        regions.append({"id": "r2", "x": 30, "y": 3, "w": rng.choice((5, 14)), "h": rng.choice((7, 16)), "cols": 1, "rows": 1})
    names = ["idle", "talk", "dance", "wave", "walk", "walk_side", "walk_up", "walk_down", "sit"]
    clips = {}
    for name in rng.sample(names, rng.randint(0, len(names))):
        n = rng.randint(1, 5)
        clips[name] = {
            "frames": [rng.randint(0, 6) for _ in range(n)], "fps": rng.choice((0.5, 3, 7.5, 24)), "loop": rng.random() < 0.7,
            "flip": rng.random() < 0.2, "durations": [rng.choice((0, 50, 130, 700)) for _ in range(n)] if rng.random() < 0.4 else [],
        }
    return stage.sprites.update(sprite.id, {
        "transparent": "none", "regions": regions, "clips": clips, "anchor": rng.choice(sprite_model.ANCHORS),
    })


def random_bubble(rng):
    bubble = {
        "side": rng.choice(("auto", "auto", "left", "right", "above", "below", "custom")), "style": rng.choice(("light", "dark")),
        "radius": rng.choice((0, 1, 2, 3, 4)), "tail": rng.choice(("auto", "auto", "left", "right", "top", "bottom", "none")),
        "tail_at": rng.choice((None, None, 0, 0.3, 1)), "cps": rng.choice((5, 18, 60)), "hold": rng.choice((0, 0.5, 1.5)),
        "scale": rng.choice((1, 1, 1, 2)), "enabled": rng.random() < 0.9,
    }
    if bubble["side"] == "custom":
        bubble["box"] = {"dx": rng.randint(-40, 20), "dy": rng.randint(-40, 20), "w": rng.randint(20, 64), "h": rng.randint(8, 40)}
    return bubble


def random_triggers(rng):
    clips = ("", "talk", "dance", "wave", "sit")
    out = [{"id": str(i), "event": event, "clip": rng.choice(clips)}
           for i, event in enumerate(("say", "notification", "track", "music")) if rng.random() < 0.8]
    if rng.random() < 0.5:
        out.append({"id": "v", "event": "value", "clip": "wave", "params": {"name": "doors", "op": ">", "value": 1}})
    return out


def random_sprite_config(rng, stage):
    return {
        "sprite_id": random_sprite(rng, stage).id if rng.random() < 0.95 else "gone", "scale": rng.choice((1, 1, 2, 3)),
        "flip": rng.random() < 0.3, "bubble": random_bubble(rng), "triggers": random_triggers(rng),
        "idle_clip": rng.choice(("", "idle", "sit")),
        "presence": {
            "mode": rng.choice(("always", "on_events")), "idle_seconds": rng.choice((0, 1, 3)),
            "direction": rng.choice(("left", "right", "up", "down")), "exit_clip": rng.choice(("", "walk")),
            "enter_clip": rng.choice(("", "dance")), "exit_seconds": rng.choice((0.2, 1)), "enter_seconds": rng.choice((0.3, 1)),
            "wake_on": rng.sample(("say", "notification", "track", "music", "value"), 3),
            "music": rng.choice(("hide", "events", "always")),
        },
    }


def random_world(rng, stage):
    side = rng.random() < 0.35
    tile, cols, rows = rng.choice((8, 16)), rng.randint(4, 14), rng.randint(4, 14)
    w, h = cols * tile, rows * tile
    solid = [1 if rng.random() < 0.25 else 0 for _ in range(cols * rows)]
    if side:
        for c in range(cols):
            solid[(rows - 1) * cols + c] = 1 if rng.random() < 0.95 else 0
    solid[rng.randrange(len(solid))] = 0
    point = lambda: [float(rng.randint(0, w - 1)), float(rng.randint(1, h))]  # noqa: E731
    lights = []
    for _ in range(rng.randint(0, 6)):
        window = rng.random() < 0.5
        lights.append({
            "x": rng.randint(0, w) + rng.choice((0, 0.5)), "y": float(rng.randint(0, h)),
            "w": rng.choice((0.5, 3, 5.5)) if window else 0, "h": rng.choice((2, 4)) if window else 0,
            "radius": rng.choice((2.0, 9.5, 22.0, 60.0)), "color": rng.choice(("#FFC878", "#80FF20", "#FFFFFF")),
            "hours": rng.choice(("", "", "17:00-23:00", "22:30-6:15", "nonsense")),
        })
    data = {
        "view": "side" if side else "topdown", "wrap_x": rng.random() < 0.4, "wrap_y": rng.random() < 0.3,
        "cols": cols, "rows": rows, "tile_w": tile, "tile_h": tile, "solid": solid, "lights": lights, "paths": {},
        "spots": {name: point() for name in ("bar", "home", "a shop")}, "spawns": {name: point() for name in ("a", "b")},
        "shots": {name: point() for name in rng.sample(("north", "south", "Centre"), rng.randint(0, 3))},
    }
    world = SimpleNamespace(id=f"w{len(stage.worlds.made)}", version=1, data=data)
    stage.worlds.made[world.id] = world
    stage.layers[world.id] = (noise(rng, (w, h), clear=0.1), noise(rng, (w, h), clear=1))
    return world


def random_brain(rng):
    return {
        "base": rng.choice(("wander", "wander", "stand")), "speed": rng.choice((8, 16, 40)),
        "wander": {"radius": rng.randint(0, 6), "pause": rng.choice(([0, 0.2], [0.5, 2]))},
        "routine": [
            {"at": f"{rng.randint(0, 23):02d}:{rng.choice((0, 30)):02d}", "spot": rng.choice(("bar", "home", "a shop", "gone")),
             "do": rng.choice(("wander", "stand", "inside")), "clip": rng.choice(("", "sit"))}
            for _ in range(rng.choice((0, 0, 3, 8)))
        ],
    }


def random_world_widgets(rng, stage, n):
    world, (cw, ch) = random_world(rng, stage), stage.settings.content_size
    widget = Widget(id=f"W{n}", type="world", x=rng.choice((0, 0, 5)), y=rng.choice((0, 0, -3)), config={
        "world_id": world.id, "w": rng.choice((cw, 40)), "h": rng.choice((ch, 50)),
        "clock": rng.choice(("off", "real", "fast", "fast", "21:40", "03:00", "12:00", "06:20", "huh")), "day_minutes": 0.5,
        "weather": rng.choice(("off", "real", *ambience_mod.WEATHERS)), "camera": rng.choice(("star", "star", "tour")),
        "smoothing": rng.choice((0.15, 0.05, 1)),
    })
    people = [
        Widget(id=f"P{n}.{i}", type="sprite", hidden=rng.random() < 0.1, config={
            **random_sprite_config(rng, stage), "world": widget.id, "spawn": rng.choice(("a", "b", "bar", "gone")),
            "brain": random_brain(rng) if rng.random() < 0.9 else None, "scale": 1,
        })
        for i in range(rng.randint(0, 5))
    ]
    if people and rng.random() < 0.6:
        widget.config["star"] = rng.choice(people).id
    return [widget, *people]


def random_scene(rng, stage):
    (cw, ch), widgets = stage.settings.content_size, []
    library = {"still": [(noise(rng, (20, 30), clear=0), 0)],
               "moving": [(noise(rng, (30, 20), clear=0), d) for d in (40, 0, 120)]}
    stage.runner._source_frames = lambda media_id, _: tuple(map(list, zip(*library[media_id]))) if media_id in library else None
    for n in range(rng.randint(1, 6)):
        kind = rng.choice(("clock", "text", "weather", "value", "image", "music", "nowplaying", "sprite", "sprite", "world"))
        if kind == "world":
            widgets += random_world_widgets(rng, stage, n)
            continue
        config = {
            "sprite": lambda: random_sprite_config(rng, stage),
            "image": lambda: {"media_id": rng.choice(("still", "moving", "gone")), "w": 24, "h": 18, "fit": rng.choice(("cover", "contain", "center"))},
            "music": lambda: {"w": 22, "h": 20, "disc": rng.random() < 0.5},
            "text": lambda: {"text": " ".join(rng.choices(WORDS, k=4)), "w": 50, "h": 30},
            "value": lambda: {"name": "doors", "label": "D:"},
        }.get(kind, dict)()
        widgets.append(Widget(id=f"S{n}", type=kind, x=rng.randint(-8, cw - 8), y=rng.randint(-8, ch - 8), hidden=rng.random() < 0.05,
                              color=rng.choice(("#FFB62E", "#80C0FF")), size=rng.choice((7, 8, 16)),
                              align=rng.choice(("left", "center", "right")), config=config))
    background = rng.choice((Background(), Background("color", "#203040"), Background("media", media_id="still"),
                             Background("media", media_id="moving", fit="contain")))
    return Scene(widgets=widgets, background=background, music=random_music(rng, rng.random() < 0.4))


def random_music(rng, enabled=True):
    return {
        "enabled": enabled, "style": rng.choice(("cover", "disc", "visualizer")), "waveform": rng.choice(("off", "auto", "auto", "live")),
        "transition_ms": rng.choice((400, 400, 50, 1500)), "title": rng.random() < 0.7, "dim": rng.choice((0, 0, 0.3, 0.8)),
        "wave_color": rng.choice(("#FFFFFF", "#20C0FF")), "wave_height": rng.choice((0.35, 0.05, 0.9)),
    }


def random_track(rng):
    title = " ".join(rng.choices(WORDS, k=rng.choice((1, 1, 2, 6))))
    return NowPlaying(True, title=rng.choice((title, title, "")), artist=rng.choice(("Someone", "", "Someone with a long name")), album=rng.choice(("", "Album")))


def random_levels(rng):
    return rng.choice((None, [rng.random() for _ in range(rng.choice((1, 3, 16, 16, 16, 24, 64)))], [rng.choice((0.0, 1.0))] * 16))


def something_happens(rng, stage):
    what, runner = rng.randrange(6), stage.runner
    if what == 0:
        target = rng.choice([None, None, *(w.id for w in stage.scene.widgets if w.type == "sprite")])
        runner.say(" ".join(rng.choices(WORDS, k=rng.randint(1, 9))), rng.choice(("", "wave")), rng.choice((0.5, 2)), target)
    elif what == 1:
        note = SimpleNamespace(title=rng.choice(("", "Mail")), message=" ".join(rng.choices(WORDS, k=3)), source="test")
        stage.notifications.current.return_value = rng.choice((None, note))
    elif what == 2:
        stage.music.track, stage.music.heard = rng.choice((None, random_track(rng), random_track(rng))), random_levels(rng)
    elif what == 3:
        runner.push_value("doors", rng.choice((0, 2)))
    elif what == 4:
        runner._weather = {"temp": 11.6, "unit": "C", "code": rng.choice((0, 3, 45, 61, 75, 95))}
    else:
        stage.clock.epoch += rng.choice((600, 3600, 5 * 3600))  # so routines move on


@needs_replay
@pytest.mark.parametrize("seed", range(int(os.environ.get("SCENE_SEEDS", 40))))
def test_looks_the_same_whatever_happens(stage, seed):
    seed += int(os.environ.get("SCENE_FIRST", 0))
    rng = random.Random(seed)
    it = stage(rng.choice(((64, 64), (64, 64), (128, 64))))
    it.scene = random_scene(rng, it)
    for tick in range(150):
        if rng.random() < 0.08:
            something_happens(rng, it)
        it.check(f"seed{seed}-tick{tick}")
        it.clock.advance(rng.choice((0.016, 0.033, 0.033, 0.05, 0.12, 0.4)))


@needs_replay
@pytest.mark.parametrize("seed", range(int(os.environ.get("SCENE_SEEDS", 40))))
def test_it_never_sleeps_through_a_change(stage, seed):
    """After each picture the engine says how long it stays the same. In the meantime it
    mustn't have changed, or the panel would be late."""
    rng = random.Random(500 + seed + int(os.environ.get("SCENE_FIRST", 0)))
    it = stage()
    it.scene = random_scene(rng, it)
    for widget in it.scene.widgets:
        if widget.type == "world" and widget.config["clock"] in ("real", "fast"):
            widget.config["clock"] = "18:30"  # daylight may come in small steps
        if widget.type == "world" and widget.config["weather"] in ("real", "snow"):
            widget.config["weather"] = "rain"  # snow falls slowly enough for 30 a second
    for tick in range(150):
        if rng.random() < 0.08:
            something_happens(rng, it)
        before, after, answer = it.both()
        wait = answer["next"]
        for part in (0.3, 0.6, 0.95) if wait is None or wait > 0.017 else ():
            now = it.clock.now + (1.0 if wait is None else wait) * part
            between, _ = it.replay.draw(now, it.clock.localtime())
            assert between.tobytes() == after.tobytes(), f"seed{seed}-tick{tick}: {part} of {wait} s, {answer.get('scene')}"
        it.clock.advance(1.0 if wait is None else wait)


@needs_replay
@pytest.mark.parametrize("seed", range(int(os.environ.get("SCENE_SEEDS", 40)) // 2))
def test_music_mode_looks_the_same(stage, seed):
    """More of it than the made-up scenes above have: tracks come and go, and somebody hears
    them some of the time."""
    rng = random.Random(9000 + seed + int(os.environ.get("SCENE_FIRST", 0)))
    it = stage(rng.choice(((64, 64), (64, 32), (128, 64), (192, 128), (32, 16))))
    it.scene = random_scene(rng, it)
    it.scene.music = random_music(rng)
    for tick in range(150):
        if rng.random() < 0.04:
            it.music.track = rng.choice((None, random_track(rng), random_track(rng)))
        if rng.random() < (0.3 if it.music.heard else 0.05):
            it.music.heard = random_levels(rng)
        if rng.random() < 0.02:
            it.scene.music = random_music(rng, rng.random() < 0.9)
        it.check(f"music{seed}-tick{tick}")
        it.clock.advance(rng.choice((0.016, 0.016, 0.033, 0.05, 0.12)))


@needs_replay
def test_a_scene_behind_the_music_goes_on(stage, tmp_path):
    """It's not drawn for every picture of the music view, in both the same way."""
    it = stage()
    it.scene = it.add_village(tmp_path)
    it.scene.music = {"enabled": True, "style": "cover", "waveform": "off", "title": False, "transition_ms": 200}
    before, _ = it.check("before")
    it.music.track = NowPlaying(True, title="A song")
    for tick in range(20):
        it.check(f"in{tick}")
        it.clock.advance(0.05)
    still, answer = it.check("covered")
    assert 0.05 < answer["next"] <= 0.25  # though the cover itself stays as it is
    for tick in range(400):
        assert it.check(f"covered{tick}")[0].tobytes() == still.tobytes()
        it.clock.advance(0.05)
    it.music.track = None
    for tick in range(20):
        it.check(f"out{tick}")
        it.clock.advance(0.05)
    assert it.check("after")[0].tobytes() != before.tobytes()


@needs_replay
def test_the_village_looks_the_same_all_day(stage, tmp_path):
    it = stage()
    it.scene = it.add_village(tmp_path)
    it.scene.widgets[0].config.update(clock="fast", day_minutes=0.5, weather="clear")
    pictures = set()
    for tick in range(600):
        if tick % 100 == 50:
            it.scene.widgets[0].config["weather"] = ("rain", "snow", "storm", "fog", "cloudy", "clear")[tick // 100]
            it.runner.say("Good to see you! How are you today?")
        picture, _ = it.check(f"village{tick}")
        pictures.add(picture.tobytes())
        it.clock.advance(0.05)
    assert len(pictures) > 300  # and it's alive


@needs_replay
def test_previews_show_what_will_be_on_the_panel(stage, tmp_path):
    """The same pictures come out of a preview's plan as the app draws for the editor."""
    it = stage()
    village = it.add_village(tmp_path)
    someone = next(w for w in village.widgets if w.type == "sprite")
    config = {k: v for k, v in someone.config.items() if k != "world"}
    it.scene = Scene(background=Background(type="color", color="#203040"), widgets=[
        Widget(id="t", type="text", x=3, y=2, color="#FFCC00", config={"text": "Hello", "w": 50, "h": 12}),
        Widget(id="s", type="sprite", x=20, y=40, config={**config, "presence": {"mode": "on_events", "idle_seconds": 0.1}}),
    ])
    planner = PreviewPlanner(it.runner)
    it.replay.show(planner.preview(it.scene, None))
    it.replay.draw(it.clock.now, it.clock.localtime())
    it.clock.advance(5)  # the bubble has been typed, and nobody left
    browser, _ = it.replay.draw(it.clock.now, it.clock.localtime())
    frames = it.runner.render_animation(it.scene)
    assert browser.tobytes() in [f.image.convert("RGB").tobytes() for f in frames]


@needs_replay
@pytest.mark.parametrize("style", ["cover", "disc", "visualizer"])
@pytest.mark.parametrize("track", [None, NowPlaying(True, title="A song with a long name", artist="Someone")])
def test_the_music_view_looks_the_same_in_previews(stage, style, track):
    it = stage()
    it.music.track = track
    it.scene = Scene(widgets=[Widget(id="t", type="text", config={"text": "Hello"})], music={"enabled": False, "style": style})
    planner = PreviewPlanner(it.runner)
    planner.preview(it.scene, None, music=True)
    it.replay.show(planner.preview(it.scene, None, music=True))
    for ms in (0, 40, 700, 2500):  # there from the start, without fading in
        browser, _ = it.replay.draw(ms / 1000, it.clock.localtime())
        ours = it.runner.render(it.scene, at_ms=ms, music_preview=True).convert("RGB")
        assert browser.tobytes() == ours.tobytes(), ms
