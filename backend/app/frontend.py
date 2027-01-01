"""Serves the built React app (frontend/dist) from the backend."""
from __future__ import annotations

from pathlib import Path, PurePath

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse


def file_in(folder: Path, name: str) -> Path | None:
    """The file `name` inside `folder`, or None. `name` comes from a request: only
    a plain relative path is looked up at all, never one with a root, a drive or
    a step upwards."""
    rel = PurePath(name)
    if rel.anchor or ".." in rel.parts:
        return None
    try:
        path = folder / rel
        return path if path.is_file() else None
    except (OSError, ValueError):  # a name no file can have
        return None


def mount_frontend(app: FastAPI, dist: Path) -> None:
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def spa(full_path: str):
        # Real files as they are; anything else is a page of the app itself.
        return FileResponse(file_in(dist, full_path) or dist / "index.html")
