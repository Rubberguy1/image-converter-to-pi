"""Previews that the browser plays: what it's sent, and that the panel doesn't notice."""
import asyncio
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import app.scene.runner as runner_mod
from app.api.routes import router
from app.music.base import NowPlaying
from app.scene.model import Background, Scene, Widget
from app.scene.preview import LATER, MOST_VIEWERS, SOON, CantPreview, Previews
from test_village import open_village, town  # noqa: F401  (town is a fixture)


class Editor:
    """Asks like frontend/src/engine/preview.js does."""

    def __init__(self, runner, viewer="me"):
        self.runner, self.viewer = runner, viewer
        self.has, self.size, self.seen = [], None, ""

    def ask(self, scene, selected=None, music=False):
        answer = asyncio.run(self.runner.previews.describe(
            scene, self.viewer, selected, music=music, size=self.size, has=self.has, seen=self.seen))
        if answer is None:
            return None
        line, _, pixels = answer.partition(b"\n")
        plan = json.loads(line)
        needs = {k for layer in plan["layers"] for k in (layer.get("picture"), layer.get("sprite"), layer.get("map")) if k}
        new = [p["key"] for p in plan["parts"]]
        assert needs <= set(plan["has"]) <= set(new) | set(self.has)
        assert len(plan["at"]) == len(plan["layers"])
        self.has, self.size, self.seen = plan["has"], plan["size"], plan["seen"]
        return SimpleNamespace(**plan, new=new, bytes=len(pixels))


def text(x=0, words="hi"):
    return Widget(id="t", type="text", x=x, y=3, config={"text": words, "w": 30, "h": 10})


def test_only_what_is_new_is_sent(town):
    scene, *_ = open_village(town, "20:00", weather="rain")
    me = Editor(town.runner)
    first = me.ask(scene)
    assert first.bytes > 100_000 and any(k.startswith("map/") for k in first.new)
    assert me.ask(scene) is None

    scene.widgets.append(text())
    added = me.ask(scene)
    assert len(added.new) == 1 and added.bytes < 5000
    assert added.at[-1] == {"id": "t", "x": 0, "y": 3}
    assert added.layers[-1]["y"] >= 3

    town.settings.content_size = (128, 64)  # another panel: the browser starts over
    assert set(me.ask(scene).new) == set(me.has)


def test_two_editors_do_not_disturb_each_other(town):
    one, two = Editor(town.runner, "one"), Editor(town.runner, "two")
    for editor, words in ((one, "first"), (two, "second")):
        editor.ask(Scene(widgets=[text(words=words)]))
    assert not set(one.has) & set(two.has)
    assert one.ask(Scene(widgets=[text(words="first")])) is None
    assert two.ask(Scene(widgets=[text(words="second")])) is None
    for i in range(MOST_VIEWERS + 3):
        Editor(town.runner, f"more {i}").ask(Scene())
    assert len(town.runner.previews._planners) == MOST_VIEWERS
    assert one.ask(Scene(widgets=[text(words="first")])).new  # forgotten: once more, then


def test_names_from_before_a_restart_are_not_mixed_up(town):
    me = Editor(town.runner)
    me.ask(Scene(widgets=[text(words="before")]))
    town.runner.previews = Previews(town.runner)
    assert me.ask(Scene(widgets=[text(words="after")])).new


def test_the_panel_does_not_notice(town):
    scene, wid, star = open_village(town, "12:00")
    r = town.runner
    r.render(scene)
    r.say("hello", widget_id=star)
    body = r._world_states[wid]["npcs"][star]
    before = (r._sprite_state(star).__dict__.copy(), body.x, body.y, r._planner._count, r._music_blend)
    plan = Editor(r).ask(Scene.from_json({**scene.to_json(), "music": {"enabled": True}}), selected=star)
    assert (r._sprite_state(star).__dict__, body.x, body.y, r._planner._count, r._music_blend) == before
    people = next(layer for layer in plan.layers if layer["kind"] == "world")["people"]
    assert "hello" not in json.dumps(people)


def test_villagers_show_their_bubble_while_selected(town):
    scene, _, star = open_village(town, "12:00")
    other = next(w.id for w in scene.widgets if w.type == "sprite" and w.id != star)

    def says(selected):
        plan = Editor(town.runner).ask(scene, selected)
        people = next(layer for layer in plan.layers if layer["kind"] == "world")["people"]
        return {p["id"]: p["intent"]["text"] for p in people if p["intent"]["text"] and p["talks"]}

    assert says(None) == {}
    assert says(star) == {star: "Hi!"}
    assert says(other) == {other: "Hi!"}


def test_a_character_on_its_own_stays_and_shows_its_bubble(town):
    _, _, star = open_village(town, "12:00")
    sprite = next(w for w in town.runner.scene.widgets if w.id == star)
    config = {**sprite.config, "presence": {"mode": "on_events", "idle_seconds": 1}}
    config.pop("world")
    plan = Editor(town.runner).ask(Scene(widgets=[Widget(id="s", type="sprite", config=config)]))
    layer = plan.layers[-1]
    assert layer["presence"] is None and layer["intent"]["text"] == "Hi!"


def test_says_when_to_ask_again(town):
    me = Editor(town.runner)
    assert me.ask(Scene(widgets=[text()])).again is None
    assert me.ask(Scene(widgets=[Widget(id="c", type="clock")])).again == SOON
    assert me.ask(open_village(town, "12:00")[0]).again == LATER


def test_the_music_view(town, monkeypatch):
    art = Image.new("RGB", (8, 8), (200, 10, 10))
    buffer = io.BytesIO()
    art.save(buffer, "PNG")
    r, track = town.runner, NowPlaying(False)
    r._music = Mock(now_playing=lambda: track, art_bytes=buffer.getvalue)
    scene, me = Scene(widgets=[text()], music={"enabled": True, "waveform": "live"}), Editor(r)

    def view(**more):
        plan = me.ask(scene, **more)
        return next((layer for layer in plan.layers if layer["kind"] == "music"), None), plan

    layer, plan = view()
    assert layer is None and plan.again == SOON  # a track can start
    layer, _ = view(music=True)
    assert layer["title"]["lines"][0][0] == "No track" and not layer["made_up"]

    track = NowPlaying(True, title="a", album="b")
    layer, plan = view()  # waits for the art, without being asked twice
    assert layer["title"]["lines"][0][0] == "a" and layer["up"] and layer["seconds"] == 0
    assert layer["picture"] in plan.new
    monkeypatch.setattr(runner_mod, "current_levels", lambda: [0.1] * 16)
    layer, plan = view()
    assert layer["levels"] is None and layer["made_up"] and not plan.new

    scene.music["enabled"] = False
    layer, plan = view()
    assert layer is None and plan.again is None
    assert r._music_blend == 0 and r._music_last_art is None  # the panel has nothing to do with it

    scene.music.update(enabled=True, transition_ms="soon")
    assert me.ask(scene) is None  # makes no sense, so it's still the scene from before


def test_first_plan_of_a_world_waits_for_its_map(town):
    scene, *_ = open_village(town, "12:00")
    renderer = town.runner._world_renderer
    renderer._cache.clear()
    del renderer.ready  # the fixture's shortcut: back to rendering in the background
    assert any(k.startswith("map/") for k in Editor(town.runner).ask(scene).new)


def test_over_http(town):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.scene = town.runner
    pi = TestClient(app)
    scene = Scene(widgets=[text()], background=Background(type="color", color="#102030")).to_json()

    plain = pi.post("/api/scene/plan", json={"scene": scene}, headers={"accept-encoding": "identity"})
    assert plain.status_code == 200 and "content-encoding" not in plain.headers
    packed = pi.post("/api/scene/plan", json={"scene": scene, "viewer": "me"}, headers={"accept-encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip" and packed.headers["cache-control"] == "no-store"
    plan = json.loads(packed.content.partition(b"\n")[0])
    assert plan["layers"][0] == {"kind": "fill", "color": [16, 32, 48]}

    known = {"scene": scene, "viewer": "me", "has": plan["has"], "size": plan["size"], "seen": plan["seen"]}
    assert pi.post("/api/scene/plan", json=known).status_code == 204
    assert pi.post("/api/scene/plan", json={"scene": {"widgets": 3}}).status_code == 400
    town.runner.previews.describe = Mock(side_effect=CantPreview)
    assert pi.post("/api/scene/plan", json=known).status_code == 422
