"""Imported worlds on disk.

Layout (mirrors SpriteStore):
    <root>/worlds.json              index: id, name, version, created_at
    <root>/worlds/<id>/world.json   the internal world (see tiled.import_tiled_zip)
    <root>/worlds/<id>/ts<N>.png    tileset images
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..config import DATA_DIR
from .tiled import import_tiled_zip

log = logging.getLogger(__name__)


@dataclass
class World:
    id: str
    name: str
    version: int
    data: dict
    dir: Path
    created_at: float = 0.0

    @property
    def w_px(self) -> int:
        return self.data["cols"] * self.data["tile_w"]

    @property
    def h_px(self) -> int:
        return self.data["rows"] * self.data["tile_h"]

    def to_json(self) -> dict:
        d = self.data
        return {
            "id": self.id, "name": self.name, "version": self.version,
            "view": d["view"], "wrap_x": d["wrap_x"], "wrap_y": d["wrap_y"],
            "w": self.w_px, "h": self.h_px, "tile_w": d["tile_w"], "tile_h": d["tile_h"],
            "spots": sorted(d["spots"]), "spawns": sorted(d["spawns"]),
            "paths": sorted(d["paths"]), "shots": sorted(d["shots"]),
            "overview_url": f"/api/worlds/{self.id}/overview?v={self.version}",
        }


class WorldStore:
    def __init__(self, root: Path = DATA_DIR) -> None:
        self._root = Path(root)
        self._dir = self._root / "worlds"
        self._index = self._root / "worlds.json"
        self._lock = threading.Lock()
        self._items: dict[str, World] = {}
        self._load()

    def _load(self) -> None:
        try:
            if not self._index.exists():
                return
            raw = json.loads(self._index.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("could not read worlds index (%s); starting empty", exc)
            return
        for e in raw.get("items", []):
            try:
                d = self._dir / e["id"]
                data = json.loads((d / "world.json").read_text(encoding="utf-8"))
                self._items[e["id"]] = World(e["id"], e["name"], int(e.get("version", 1)), data, d,
                                             float(e.get("created_at", 0)))
            except Exception as exc:
                log.warning("skipping world %s: %s", e.get("id"), exc)

    def _save_locked(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        payload = {"items": [{"id": w.id, "name": w.name, "version": w.version, "created_at": w.created_at}
                             for w in self._items.values()]}
        tmp = self._index.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self._index)

    def list(self) -> list[World]:
        with self._lock:
            return sorted(self._items.values(), key=lambda w: w.created_at, reverse=True)

    def get(self, world_id: str | None) -> World | None:
        if not world_id:
            return None
        with self._lock:
            return self._items.get(world_id)

    def tileset_path(self, world: World, file: str) -> Path:
        return world.dir / Path(file).name

    def add(self, data: bytes, name: str | None) -> World:
        world, images = import_tiled_zip(data)  # raises WorldImportError before touching disk
        wid = uuid.uuid4().hex[:12]
        d = self._dir / wid
        try:
            d.mkdir(parents=True)
            for file, raw in images.items():
                (d / file).write_bytes(raw)
            (d / "world.json").write_text(json.dumps(world), encoding="utf-8")
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        w = World(wid, (name or world["name"] or "world").strip()[:48], 1, world, d, time.time())
        with self._lock:
            self._items[wid] = w
            self._save_locked()
        return w

    def delete(self, world_id: str) -> bool:
        with self._lock:
            w = self._items.pop(world_id, None)
            if w is None:
                return False
            self._save_locked()
        shutil.rmtree(w.dir, ignore_errors=True)
        return True
