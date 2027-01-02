"""Previews for the editor, played by the browser with the engine's own drawing code
(frontend/src/engine). Here a scene is only described, which costs the Pi next to nothing;
drawing it took up to 60 frames for every edit. SceneRunner.render_animation still does that
for browsers that can't play previews.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import secrets
import time
from collections import OrderedDict

from .model import Scene
from .plan import Planner, ScenePlan, TooBig

# Editors that are remembered. A forgotten one is sent everything once more.
MOST_VIEWERS = 6
# More than this takes too long over the wifi.
MOST_BYTES = 16 * 1024 * 1024
# Seconds until an editor should ask again: when something in the scene shows what only we
# know, like the track that's playing, and when a character or a map could be changed.
SOON, LATER = 1.0, 20.0


class CantPreview(Exception):
    """The browser can't play this scene."""


class PreviewPlanner(Planner):
    """What a scene looks like in an editor. Nothing that goes on right now gets in, and
    nothing on the panel is touched."""

    def __init__(self, runner) -> None:
        super().__init__(runner)
        self._prefix = f"{secrets.token_hex(4)}/"  # a browser can outlive us, and must not mix up names
        self._selected: str | None = None
        self._npcs: dict = {}
        self._music = False

    def preview(self, scene: Scene, selected: str | None, music: bool = False) -> ScenePlan:
        """`music`: show the music view, whatever is playing."""
        self._selected, self._npcs, self._music = selected, self._runner._npc_links(scene), music
        try:
            plan = self.plan(scene)
        except (TooBig, ValueError) as exc:
            raise CantPreview from exc
        if sum(p.size for p in plan.parts.values()) > MOST_BYTES:
            raise CantPreview
        return plan

    def _arrange(self, scene):
        return self._runner._arrange(scene, at_ms=0, music_preview=self._music)

    def _music_view(self, music: dict) -> dict:
        return {**super()._music_view(music), "seconds": 0.0}  # there at once

    def _hears(self, mm: dict) -> tuple[None, bool]:
        """Real levels would come too seldom to look like anything. If there are some, the
        made-up ones show what they'll look like."""
        levels, made_up = self._runner._music_levels(mm)
        return None, made_up or levels is not None

    def _intent(self, widget, sp) -> dict:
        """Idle, with the sample text to see where the bubble goes. Who lives in a world
        gets on with the day, and only stops to say it while selected in the editor."""
        cfg = widget.config or {}
        clip, text, event = self._runner._sprite_intent(sp, cfg, None, 0.0, True)
        if widget.id in self._npcs:
            text, event = (text, "say") if text and widget.id == self._selected else ("", None)
        return {"clip": clip, "text": text, "event": event, "after": clip, "idle": clip}

    def _talks(self, npc, star: str | None) -> bool:
        return npc.id in (star, self._selected)

    def _presence(self, cfg: dict) -> None:
        return None  # always there to be edited


class Previews:
    def __init__(self, runner) -> None:
        self._runner = runner
        self._planners: OrderedDict[str, PreviewPlanner] = OrderedDict()

    async def describe(
        self, scene: Scene, viewer: str = "", selected: str | None = None, *, music: bool = False,
        size=None, has=(), seen: str = "", compress: bool = False,
    ) -> bytes | None:
        """A `scene` message like the engine gets, for an editor that already `has` some
        parts, with what scenePlayer.js needs besides. None if it's what the editor has
        `seen` last. Raises CantPreview."""
        await self._runner.maps_ready(scene)
        await self._runner.art_ready(scene, music)
        planner = self._planners.pop(viewer, None) or PreviewPlanner(self._runner)
        self._planners[viewer] = planner
        while len(self._planners) > MOST_VIEWERS:
            self._planners.popitem(last=False)
        plan = planner.preview(scene, selected, music)

        content = self._runner.content_size
        if size is None or tuple(size) != content:
            has = ()  # a panel of another size starts over
        new = [p for p in plan.parts.values() if p.key not in set(has)]
        name = hashlib.blake2b(repr((plan.text, sorted(plan.parts), content)).encode(), digest_size=8).hexdigest()
        if name == seen and not new:
            return None
        local = time.localtime()
        header = {
            "parts": [p.message() for p in new], "layers": plan.layers,
            "size": content, "has": list(plan.parts), "seen": name,
            "at": [w and {"id": w.id, "x": w.x, "y": w.y} for w in plan.widgets],
            "again": self._again(plan, scene), "clock": [time.time(), local.tm_gmtoff],
        }

        def message() -> bytes:
            data = b"".join([json.dumps(header, allow_nan=False).encode(), b"\n", *(p.pixels() for p in new)])
            return gzip.compress(data, 1) if compress else data

        return await asyncio.to_thread(message)

    @staticmethod
    def _again(plan: ScenePlan, scene: Scene) -> float | None:
        if any(layer.get("live") for layer in plan.layers) or (scene.music or {}).get("enabled"):
            return SOON  # with music mode on, a track can start
        return LATER if any(layer["kind"] in ("sprite", "world") for layer in plan.layers) else None
