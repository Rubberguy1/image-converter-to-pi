"""Music mode: how songs come and go. What it looks like is in test_engine_scenes.py."""
import io
from types import SimpleNamespace

import pytest
from PIL import Image

import app.scene.plan as plan_mod
import app.scene.runner as runner_mod
from app.music.base import NowPlaying
from app.scene.model import Background, Scene
from test_village import town  # noqa: F401  (a fixture)

RED, GREEN, SCENE = (200, 0, 0), (0, 200, 0), (0, 0, 80)


def song(name, colour):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(buffer, "PNG")
    return NowPlaying(True, title=name, artist="Someone"), buffer.getvalue()


@pytest.fixture
def panel(town, monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    fake = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(runner_mod, "time", fake)
    monkeypatch.setattr(plan_mod, "time", fake)
    monkeypatch.setattr(runner_mod, "current_levels", lambda: panel.heard)
    town.settings.music_spin_frames, town.settings.music_spin_seconds = 4, 2.0
    r, track = town.runner, [NowPlaying(False), None]
    r._music = SimpleNamespace(now_playing=lambda: track[0], art_bytes=lambda: track[1])
    waiting = {}
    r._submit_music_render = waiting.setdefault
    r.scene = Scene(background=Background(type="color", color="#000050"),
                    music={"enabled": True, "title": False, "waveform": "off", "transition_ms": 1000})

    def play(what=None, ready=True):
        track[:] = what or (NowPlaying(False), None)
        panel.ready = ready

    def after(seconds):
        """The colour that's on the panel then."""
        clock.now += seconds
        r._update_signals()
        r.render(r.scene)
        if panel.ready:
            r._music_cache.update({key: make() for key, make in waiting.items()})
            waiting.clear()
        return r.render(r.scene).convert("RGB").getpixel((32, 32))

    panel = SimpleNamespace(play=play, after=after, runner=r, ready=True, heard=None)
    assert after(0) == SCENE
    return panel


def test_a_song_fades_in_and_out(panel):
    panel.play(song("a", RED))
    first = panel.after(0.5)  # nothing moved for a while: that's no reason to jump
    assert first[0] < 10
    reds = [panel.after(0.1)[0] for _ in range(11)]
    assert reds == sorted(reds) and reds[-1] == 200 and max(b - a for a, b in zip(reds, reds[1:])) <= 21

    panel.play()
    fading = [panel.after(0.1) for _ in range(12)]
    assert fading[0][0] > 190 and fading[-1] == SCENE
    assert all(green == 0 for _, green, _ in fading)  # it's this song to the end
    assert panel.runner.status()["music_blend"] == 0


def test_the_last_song_stays_until_the_next_one_is_ready(panel):
    panel.play(song("a", RED))
    for _ in range(12):
        panel.after(0.1)
    panel.play(song("b", GREEN), ready=False)
    assert [panel.after(0.1) for _ in range(10)] == [RED] * 10
    panel.ready = True
    assert panel.after(0.1) == GREEN

    panel.play((NowPlaying(True, title="c", artist="Nobody"), None))  # has no art
    assert panel.after(0.1) == GREEN
    panel.after(5)
    assert [panel.after(0.3) for _ in range(5)][-1] == SCENE


def test_switching_it_off_is_at_once_and_on_again_fades(panel):
    panel.play(song("a", RED))
    for _ in range(12):
        panel.after(0.1)
    panel.runner.scene.music["enabled"] = False
    assert panel.after(0.1) == SCENE
    panel.runner.scene.music["enabled"] = True
    assert 0 < panel.after(0.1)[0] < 10


def test_another_style_keeps_the_art_until_it_is_ready(panel):
    panel.play(song("a", RED))
    for _ in range(12):
        panel.after(0.1)
    panel.ready = False
    panel.runner.scene.music["style"] = "disc"
    assert panel.after(0.1) == RED
    panel.ready = True
    assert panel.after(0.1) == (0, 0, 0)  # the hole in the middle


def test_art_for_another_panel_is_not_used(panel, town):  # noqa: F811
    panel.play(song("a", RED))
    for _ in range(12):
        panel.after(0.1)
    panel.ready, town.settings.content_size = False, (128, 64)
    assert panel.runner._music_blend == 1
    panel.after(0.1)  # drawn without the art it doesn't have yet
    panel.ready = True
    panel.after(0.1)
    assert panel.after(0.1) == RED and panel.runner.render(panel.runner.scene).size == (128, 64)


def test_what_the_engine_is_told(panel):
    """Once it's up, the engine needs nothing more. What's heard doesn't wait, though."""
    r, music = panel.runner, panel.runner.scene.music
    r._player.plays_scenes.return_value = True
    panel.play(song("a", RED))
    panel.after(0.1)

    def told():
        panel.after(0.1)
        plan = r._plan()
        r._last_pushed = plan
        return plan, plan.layers[-1]

    plan, layer = told()
    assert layer["kind"] == "music" and layer["up"] and layer["picture"] in plan.parts
    assert all(told()[0] == plan for _ in range(20))
    assert "music" not in [layer["kind"] for layer in plan.at_rest().layers]
    assert r._tick_interval() == pytest.approx(0.1)

    music.update(waveform="auto", fps=20)
    assert told()[1]["made_up"] and r._tick_interval() == pytest.approx(0.1)
    panel.heard = [0.5] * 16
    assert told()[1]["levels"] == panel.heard and r._tick_interval() == pytest.approx(0.05)

    panel.play()
    gone = [told()[1] for _ in range(12)]
    assert not gone[0]["up"] and gone[0]["picture"] == layer["picture"] and gone[-1]["kind"] != "music"


def test_settings_that_make_no_sense_leave_the_scene(panel):
    panel.runner.scene.music["dim"] = "very"
    panel.play(song("a", RED))
    assert [panel.after(0.1) for _ in range(12)][-1] == SCENE
    panel.runner._player.plays_scenes.return_value = True
    assert [layer["kind"] for layer in panel.runner._plan().layers] == ["fill"]
