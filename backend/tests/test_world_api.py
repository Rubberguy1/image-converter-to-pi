from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.world import WorldStore, sample_zip
from app.world.render import WorldRenderer


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    store = WorldStore(tmp_path)
    app.state.worlds = store
    app.state.scene = SimpleNamespace(_world_renderer=WorldRenderer(store))
    return TestClient(app)


def test_sample_and_list(client):
    r = client.post("/api/worlds/sample", data={"view": "side"})
    assert r.status_code == 200 and r.json()["view"] == "side"
    worlds = client.get("/api/worlds").json()["worlds"]
    assert [w["id"] for w in worlds] == [r.json()["id"]]


def test_upload_and_detail(client):
    r = client.post("/api/worlds", files={"file": ("town.zip", sample_zip(), "application/zip")}, data={"name": "Town"})
    assert r.status_code == 200 and r.json()["name"] == "Town"
    d = client.get(f"/api/worlds/{r.json()['id']}").json()
    assert "town_square" in d["spot_points"] and set(d["spawn_points"]) == {"a", "b"}


def test_overview_png(client):
    wid = client.post("/api/worlds/sample", data={}).json()["id"]
    r = client.get(f"/api/worlds/{wid}/overview?v=1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "max-age" in r.headers["cache-control"]


def test_bad_zip_400(client):
    r = client.post("/api/worlds", files={"file": ("x.zip", b"nope", "application/zip")})
    assert r.status_code == 400 and "zip" in r.json()["detail"]


def test_too_large_413(client):
    r = client.post("/api/worlds", files={"file": ("x.zip", b"0" * (10 * 1024 * 1024 + 1), "application/zip")})
    assert r.status_code == 413


def test_unknown_404(client):
    assert client.get("/api/worlds/nope").status_code == 404
    assert client.get("/api/worlds/nope/overview").status_code == 404
    assert client.delete("/api/worlds/nope").status_code == 404


def test_delete(client):
    wid = client.post("/api/worlds/sample", data={}).json()["id"]
    assert client.delete(f"/api/worlds/{wid}").status_code == 200
    assert client.get("/api/worlds").json()["worlds"] == []
