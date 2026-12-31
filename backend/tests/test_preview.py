"""The editor preview must not freeze the panel while it renders."""
import asyncio

from app.scene.model import Scene, Widget
from test_village import open_village, town  # noqa: F401  (town is a fixture)


def test_preview_gives_the_panel_a_turn_after_every_frame(town):
    scene, *_ = open_village(town, "20:00", weather="rain")
    r = town.runner
    expected = r.render_animation(scene)
    assert len(expected) > 10
    r.scene = Scene(widgets=[Widget(id="t", type="text", config={"text": "hi"})])
    turns = 0

    async def panel():
        nonlocal turns
        while True:
            r._composite()  # the live loop resets the timing state both share
            turns += 1
            await asyncio.sleep(0)

    async def go():
        task = asyncio.create_task(panel())
        try:
            return await r.render_animation_live(scene)
        finally:
            task.cancel()

    frames = asyncio.run(go())
    assert turns >= len(frames) - 1
    assert [f.duration_ms for f in frames] == [f.duration_ms for f in expected]


def test_still_scene_previews_as_one_frame(town):
    scene = Scene(widgets=[Widget(id="t", type="text", config={"text": "hi"})])
    assert len(town.runner.render_animation(scene)) == 1
    assert len(asyncio.run(town.runner.render_animation_live(scene))) == 1


def test_image_previews_answer_in_order(town, monkeypatch):
    """Dragging a slider asks for many previews; a slow early one must not land last."""
    import time
    from types import SimpleNamespace

    import app.api.routes as routes

    done = []

    def slow(path, opts):
        time.sleep(0.15 if path == "first" else 0)
        done.append(path)
        return [routes.Frame(routes.Image.new("RGB", (8, 8)))]

    monkeypatch.setattr(routes, "render_to_frames", slow)
    monkeypatch.setattr(routes, "_require", lambda req, media_id: SimpleNamespace(original_path=media_id))
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(scene=town.runner)))

    async def go():
        ticks = 0
        jobs = asyncio.gather(*(routes.media_preview(req, m, routes.SettingsIn()) for m in ("first", "second")))
        while not jobs.done():
            await asyncio.sleep(0.01)
            ticks += 1
        return ticks

    assert asyncio.run(go()) > 5  # the loop kept running meanwhile
    assert done == ["first", "second"]


def test_first_preview_of_a_world_waits_for_its_map(town):
    scene, *_ = open_village(town, "12:00")
    ready = town.runner.render_animation(scene)[0].image
    renderer = town.runner._world_renderer
    renderer._cache.clear()
    del renderer.ready  # the fixture's shortcut: back to rendering in the background
    first = asyncio.run(town.runner.render_animation_live(scene))[0].image
    assert first.tobytes() == ready.tobytes()
