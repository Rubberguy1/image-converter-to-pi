import io
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

import app.scene.runner as runner_mod
import app.sprites.model as sprite_model
from app.scene.model import Scene, Widget
from app.scene.runner import SceneRunner
from app.sprites import SpriteStore
from app.world import WorldStore, sample_zip
from test_world_tiled import make_zip, tile_layer, tileset, tmap

RED = (220, 20, 20)
CANOPY = (10, 200, 90)


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(sprite_model, "SPRITES_DIR", tmp_path / "sprites")
    monkeypatch.setattr(sprite_model, "_INDEX_PATH", tmp_path / "sprites.json")
    monkeypatch.setattr(runner_mod, "load_scene", lambda: Scene())
    monkeypatch.setattr(runner_mod, "save_scene", lambda scene: None)
    sprites = SpriteStore()
    sheet = Image.new("RGB", (16, 8), RED)
    sheet.paste((150, 0, 0), (8, 0, 16, 8))
    sp = sprites.add(_png(sheet), "hero.png", "hero")
    sprites.update(sp.id, {"transparent": "none", "anchor": "top-left",
                           "clips": {"idle": {"frames": [0], "fps": 1, "loop": True},
                                     "walk": {"frames": [1], "fps": 1, "loop": True}}})
    worlds = WorldStore(tmp_path)
    settings = SimpleNamespace(content_size=(64, 64))
    runner = SceneRunner(Mock(), Mock(), settings, sprites=sprites, worlds=worlds)
    # Render layers synchronously so each test sees the world on its first frame
    # (the background path is covered by test_world_renders_off_loop).
    runner._world_renderer.ready = runner._world_renderer.layers
    return SimpleNamespace(runner=runner, sprites=sprites, worlds=worlds, sprite=sp)


def world_widget(world_id, wid="W", **cfg):
    return Widget(id=wid, type="world", config={"world_id": world_id, "w": 64, "h": 64, **cfg})


def npc(sprite_id, wid, world="W", **cfg):
    return Widget(id=wid, type="sprite", x=1, y=1,
                  config={"sprite_id": sprite_id, "scale": 1, "world": world, "triggers": [], **cfg})


def red_pixels(img):
    return sum(1 for p in img.convert("RGB").getdata() if p == RED or p == (150, 0, 0))


def test_render_world_smoke(env):
    w = env.worlds.add(sample_zip(), None)
    scene = Scene(widgets=[world_widget(w.id), npc(env.sprite.id, "n1", spawn="a"), npc(env.sprite.id, "n2", spawn="b")])
    img = env.runner.render(scene)
    assert img.size == (64, 64)
    assert len(set(img.getdata())) > 2
    assert red_pixels(img) > 0  # the star (n1) is on camera


def test_live_ticks_move_npcs(env):
    w = env.worlds.add(sample_zip(), None)
    scene = Scene(widgets=[world_widget(w.id), npc(env.sprite.id, "n1", spawn="a",
                                                   brain={"base": "wander", "wander": {"radius": 6, "pause": [0, 0]}})])
    env.runner.render(scene)
    st = env.runner._world_states["W"]
    places = {(st["npcs"]["n1"].x, st["npcs"]["n1"].y)}
    for _ in range(20):
        st["last"] -= 0.1  # pretend 0.1 s passed
        env.runner.render(scene)
        places.add((st["npcs"]["n1"].x, st["npcs"]["n1"].y))
    assert len(places) > 1  # it may well end where it started


def _covered_world(env, covered):
    canopy = Image.new("RGBA", (8, 8), CANOPY + (255,))
    ground = Image.new("RGBA", (8, 8), (0, 0, 80, 255))
    ts_img = Image.new("RGBA", (16, 8))
    ts_img.paste(ground, (0, 0))
    ts_img.paste(canopy, (8, 0))
    layers = [tile_layer("ground", [1] * 64)]
    if covered:
        layers.append(tile_layer("roof", [2] * 64, above=True))
    for layer in layers:
        layer["width"] = layer["height"] = 8
    m = tmap(layers, [tileset(w=16, h=8)], cols=8, rows=8)
    return env.worlds.add(make_zip({"map.tmj": m, "tiles.png": _png(ts_img)}), None)


def test_npc_hidden_under_above_layer(env):
    open_world = _covered_world(env, covered=False)
    roofed = _covered_world(env, covered=True)
    s1 = Scene(widgets=[world_widget(open_world.id), npc(env.sprite.id, "n1")])
    assert red_pixels(env.runner.render(s1)) > 0
    s2 = Scene(widgets=[world_widget(roofed.id, wid="R"), npc(env.sprite.id, "n2", world="R")])
    img = env.runner.render(s2)
    assert red_pixels(img) == 0
    assert img.getpixel((32, 32)) == CANOPY


def test_missing_world_is_skipped(env):
    gone = Scene(widgets=[world_widget("nope"), npc(env.sprite.id, "n1")])
    assert red_pixels(env.runner.render(gone)) == 0  # world gone → its NPCs aren't drawn
    orphan = Scene(widgets=[npc(env.sprite.id, "n1", world="no-such-widget")])
    img = env.runner.render(orphan)
    assert img.getpixel((1, 1)) == RED  # drawn as a normal sprite at its x/y


def test_hidden_world_hides_npcs(env):
    w = env.worlds.add(sample_zip(), None)
    ww = world_widget(w.id)
    ww.hidden = True
    scene = Scene(widgets=[ww, npc(env.sprite.id, "n1", spawn="a")])
    assert red_pixels(env.runner.render(scene)) == 0


def test_say_targets_star_only(env):
    w = env.worlds.add(sample_zip(), None)
    env.runner.scene = Scene(widgets=[world_widget(w.id, star="n2"), npc(env.sprite.id, "n1"), npc(env.sprite.id, "n2")])
    assert env.runner.say("hi") == 1
    states = env.runner._sprite_states
    assert states["n2"].say_until > 0 and ("n1" not in states or states["n1"].say_until == 0)
    assert env.runner.say("yo", widget_id="n1") == 1
    assert states["n1"].say_until > 0 and states["n1"].say_widget is True


def test_music_mode_hides_npcs(env):
    w = env.worlds.add(sample_zip(), None)
    env.runner.scene = Scene(widgets=[world_widget(w.id), npc(env.sprite.id, "n1")], music={"enabled": True})
    notes = Mock()
    env.runner.attach_notifications(notes)
    env.runner._music_blend = 0.0
    env.runner._update_signals()
    notes.set_banner_suppressed.assert_called_with(True)  # the star presents notifications
    env.runner._music_blend = 1.0
    env.runner._update_signals()
    notes.set_banner_suppressed.assert_called_with(False)  # music view up: banner shows


def test_only_star_presents(env):
    w = env.worlds.add(sample_zip(), None)
    star_off = npc(env.sprite.id, "n1", bubble={"notifications": False})
    other = npc(env.sprite.id, "n2")
    env.runner.scene = Scene(widgets=[world_widget(w.id, star="n1"), star_off, other])
    notes = Mock()
    env.runner.attach_notifications(notes)
    env.runner._update_signals()
    notes.set_banner_suppressed.assert_called_with(False)  # non-star NPCs never present


def test_plain_sprite_unchanged(env):
    w = Widget(id="p", type="sprite", x=5, y=7, config={"sprite_id": env.sprite.id, "scale": 1, "triggers": []})
    base = Image.new("RGB", (64, 64))
    assert env.runner._draw_sprite(base, w) is None
    assert base.getpixel((5, 7)) == RED


def test_world_widget_survives_reload():
    data = Scene(widgets=[world_widget("abc", star="n1")]).to_json()
    again = Scene.from_json(data)
    assert again.widgets[0].type == "world" and again.widgets[0].config["star"] == "n1"


def test_targeted_say_expires_for_non_star(env):
    w = env.worlds.add(sample_zip(), None)
    env.runner.scene = Scene(widgets=[world_widget(w.id, star="n2"), npc(env.sprite.id, "n1"), npc(env.sprite.id, "n2")])
    env.runner.say("yo", widget_id="n1", duration=1)
    st = env.runner._sprite_states["n1"]
    assert env.runner._npc_talks("n1", "n2", st.say_until - 0.5) is True
    assert env.runner._npc_talks("n1", "n2", st.say_until + 0.5) is False  # say over: back to silent
    assert env.runner._npc_talks("n2", "n2", st.say_until + 0.5) is True


def test_missing_world_star_does_not_present(env):
    env.runner.scene = Scene(widgets=[world_widget("deleted-world"), npc(env.sprite.id, "n1")])
    notes = Mock()
    env.runner.attach_notifications(notes)
    env.runner._update_signals()
    notes.set_banner_suppressed.assert_called_with(False)  # nobody can see the star: keep the banner
    assert env.runner.say("hi") == 0


def test_world_renders_off_loop(env):
    w = env.worlds.add(sample_zip(), None)
    fresh = SceneRunner(Mock(), Mock(), SimpleNamespace(content_size=(64, 64)), sprites=env.sprites, worlds=env.worlds)
    scene = Scene(widgets=[world_widget(w.id), npc(env.sprite.id, "n1", spawn="a")])
    assert red_pixels(fresh.render(scene)) == 0  # layers not ready yet: nothing drawn, nothing blocked
    fresh._world_renderer.wait()
    assert red_pixels(fresh.render(scene)) > 0
