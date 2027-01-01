"""The backend serves the built web app, and nothing outside its folder."""
from pathlib import PureWindowsPath

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.frontend import file_in, mount_frontend

PAGE, PRIVATE = "<!doctype html>the app", "private"


@pytest.fixture
def site(tmp_path):
    dist = tmp_path / "frontend" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(PAGE)
    (dist / "icon.svg").write_text("<svg/>")
    (dist / "assets" / "app.js").write_text("run()")
    (tmp_path / "private.txt").write_text(PRIVATE)
    # A folder whose name starts like dist's must not count as inside it.
    (tmp_path / "frontend" / "dist-old").mkdir()
    (tmp_path / "frontend" / "dist-old" / "private.txt").write_text(PRIVATE)
    app = FastAPI()
    mount_frontend(app, dist)
    # Full URLs below: a leading "//" would otherwise be read as a host name.
    return TestClient(app, base_url="http://pi"), tmp_path


@pytest.mark.parametrize("path, body", [
    ("/", PAGE),
    ("/icon.svg", "<svg/>"),
    ("/assets/app.js", "run()"),
    ("/some/page", PAGE),       # the app's own routes
    ("/assets", PAGE),          # a folder, not a file
])
def test_serves_the_app(site, path, body):
    r = site[0].get("http://pi" + path)
    assert (r.status_code, r.text) == (200, body)


@pytest.mark.parametrize("path", [
    "/{root}/private.txt",
    "/%2F{root}/private.txt",
    "/%2e%2e/%2e%2e/private.txt",
    "/..%2f..%2fprivate.txt",
    "/x/%2e%2e/%2e%2e/%2e%2e/private.txt",
    "/%2e%2e/dist-old/private.txt",
    "/assets/%2e%2e/%2e%2e/%2e%2e/private.txt",
    "/assets/{root}/private.txt",
])
def test_files_elsewhere_stay_private(site, path):
    client, root = site
    r = client.get("http://pi" + path.format(root=root.as_posix()))
    assert PRIVATE not in r.text


@pytest.mark.parametrize("path", ["/%00", "/icon.svg%00", "/" + "a" * 5000])
def test_impossible_names_get_the_app(site, path):
    r = site[0].get("http://pi" + path)
    assert (r.status_code, r.text) == (200, PAGE)


class Untouched:
    """A folder that fails the test when a file in it is looked up."""

    def __truediv__(self, name):
        pytest.fail(f"looked up {name}")


@pytest.mark.parametrize("name", [
    "C:/private.txt", "C:private.txt", r"\\host\share\x", "//host/share/x", r"..\..\private.txt", r"\private.txt",
])
def test_windows_paths_are_never_looked_up(monkeypatch, name):
    monkeypatch.setattr("app.frontend.PurePath", PureWindowsPath)
    assert file_in(Untouched(), name) is None
