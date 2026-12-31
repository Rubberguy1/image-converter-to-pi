import gzip

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app.precompressed import Precompressed

JS = "console.log('hi');" * 50


@pytest.fixture
def client(tmp_path):
    assets = tmp_path / "dist" / "assets"
    assets.mkdir(parents=True)
    (assets / "index-Ab1.js").write_text(JS)
    (assets / "index-Ab1.js.gz").write_bytes(gzip.compress(JS.encode()))
    (assets / "font-x.woff2").write_bytes(b"wOF2")
    (tmp_path / "secret.gz").write_bytes(gzip.compress(b"secret"))
    app = FastAPI()
    app.mount("/assets", StaticFiles(directory=assets))
    app.get("/api/page")(lambda: HTMLResponse("api"))
    app.get("/{path:path}")(lambda path: HTMLResponse("<!doctype html>"))
    app.add_middleware(Precompressed, dist=tmp_path / "dist")
    return TestClient(app, base_url="http://pi")


def test_sends_the_packed_file_when_the_browser_can_read_it(client):
    r = client.get("/assets/index-Ab1.js", headers={"accept-encoding": "gzip"})
    assert r.text == JS and r.headers["content-encoding"] == "gzip"
    assert int(r.headers["content-length"]) < len(JS) / 5
    assert "javascript" in r.headers["content-type"] and "immutable" in r.headers["cache-control"]


def test_and_the_plain_one_when_it_cannot(client):
    r = client.get("/assets/index-Ab1.js", headers={"accept-encoding": "identity"})
    assert r.text == JS and "content-encoding" not in r.headers
    assert r.headers["vary"] == "Accept-Encoding" and "immutable" in r.headers["cache-control"]


def test_only_named_assets_are_kept_for_good(client):
    assert "immutable" in client.get("/assets/font-x.woff2").headers["cache-control"]
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/api/page").headers
    missing = client.get("/assets/gone.js")
    assert missing.status_code == 404 and "cache-control" not in missing.headers


@pytest.mark.parametrize("path", ["/assets/../secret", "/assets/%2e%2e/secret", "/assets/..%2fsecret", "/assets/..%2f..%2fsecret"])
def test_never_leaves_the_assets_folder(client, path):
    r = client.get("http://pi" + path, headers={"accept-encoding": "gzip"})
    assert "secret" not in r.text and "content-encoding" not in r.headers
