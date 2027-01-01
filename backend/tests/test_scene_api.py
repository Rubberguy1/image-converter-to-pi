"""Saving the scene from several devices: nobody's work is overwritten unseen."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.scene.model as model
from app.api.routes import router
from app.scene.runner import SceneRunner


def scene(*texts, **more):
    return {"widgets": [{"id": t, "type": "text", "config": {"text": t}} for t in texts], **more}


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Starts the backend on the same data folder, as often as needed."""
    monkeypatch.setattr(model, "_PATH", tmp_path / "scene.json")
    monkeypatch.setattr(model, "_SCENES_DIR", tmp_path / "scenes")

    def run():
        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.state.scene = SceneRunner(Mock(), Mock(), SimpleNamespace(content_size=(64, 64)))
        return TestClient(app)

    return run


@pytest.fixture
def pi(start):
    return start()


def revision(pi):
    return pi.get("/api/scene").json()["status"]["revision"]


def texts(pi):
    return [w["id"] for w in pi.get("/api/scene").json()["scene"]["widgets"]]


def test_a_save_based_on_an_old_scene_is_refused(pi):
    seen = revision(pi)
    r = pi.put("/api/scene", json={**scene("phone"), "revision": seen})
    assert r.status_code == 200 and r.json()["status"]["revision"] == revision(pi) != seen

    r = pi.put("/api/scene", json={**scene("desktop"), "revision": seen})
    assert r.status_code == 409 and "changed" in r.json()["detail"]
    assert texts(pi) == ["phone"]

    # Having seen the phone's version, the desktop may replace it.
    assert pi.put("/api/scene", json={**scene("desktop"), "revision": revision(pi)}).status_code == 200
    assert texts(pi) == ["desktop"]


def test_the_switches_are_not_part_of_an_edit(pi):
    pi.put("/api/scene", json=scene("a"))
    seen = revision(pi)
    pi.post("/api/scene/enable", json={"enabled": True})
    pi.post("/api/music-mode", json={"enabled": True})
    assert revision(pi) == seen

    # A device that missed both clicks saves an edit: they stay as they are.
    body = {**scene("a", "b", enabled=False, music={"enabled": False, "style": "disc"}), "revision": seen}
    r = pi.put("/api/scene", json=body).json()
    assert (r["scene"]["enabled"], r["scene"]["music"]["enabled"], r["scene"]["music"]["style"]) == (True, True, "disc")


def test_every_kind_of_edit_changes_the_revision(pi):
    seen = {revision(pi)}
    for body in (scene("a"), scene("a", "b"), scene("b", "a"), scene("a", background={"type": "color"}),
                 scene("a", music={"style": "disc"})):
        pi.put("/api/scene", json=body)
        seen.add(revision(pi))
    assert len(seen) == 6


def test_the_revision_survives_a_restart(start):
    pi = start()
    pi.put("/api/scene", json=scene("a", music={"transition_ms": 800, "dim": 0.25}))
    assert revision(start()) == revision(pi)


def test_without_a_revision_everything_is_replaced(pi):
    """What scripts and older web apps send."""
    pi.put("/api/scene", json=scene("a"))
    r = pi.put("/api/scene", json=scene("b", enabled=True)).json()
    assert r["scene"]["enabled"] is True and texts(pi) == ["b"]


def test_loading_a_saved_scene_reports_its_revision(pi):
    pi.put("/api/scene", json=scene("a"))
    a = revision(pi)
    pi.post("/api/scenes/save", json={"name": "A"})
    pi.put("/api/scene", json=scene("b"))
    assert pi.post("/api/scenes/load", json={"name": "A"}).json()["status"]["revision"] == a == revision(pi)
