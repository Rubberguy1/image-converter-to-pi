"""Describes a scene to the engine (native/engine), which then plays it by itself.

The app decides what happens: which animation a character plays, what it says, what the
clock reads. Everything that happens many times a second (walking, typing, daylight, rain,
playing animations) is the engine's job, so it stays smooth while the app is busy and goes
on while it restarts. The editor's previews are played the same way, in the browser
(preview.py). SceneRunner.render draws scenes without the engine;
tests/test_engine_scenes.py keeps the two looking the same.

A plan is a list of layers from back to front, and the parts they use: pictures,
characters, maps and fonts. Parts are big but rarely change. Each has a key that names its
exact content, so the engine only has to be sent the ones it doesn't have.
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image

from ..imaging import RenderOptions
from ..sprites import TRIGGER_EVENTS
from ..sprites.model import Clip
from ..sprites.render import MAX_SCALE
from ..world import ambience as amb_mod
from ..world.routine import parse_hm, parse_routine
from ..world.sim import brain_settings
from .model import Scene
from .pixelfont import EmbeddedFont, get_font
from .render import draw_widget, hex_rgb, widget_font, widget_text

log = logging.getLogger(__name__)

# More than this is composited here instead, and sent one picture at a time.
MOST_BYTES = 48 * 1024 * 1024
_ASCII = "".join(map(chr, range(32, 127)))
_SIDES = ("left", "right", "above", "below")
_EDGES = ("auto", "left", "right", "top", "bottom")


@dataclass(frozen=True)
class Part:
    key: str
    header: dict
    size: int                       # bytes that go with it
    pixels: Callable[[], bytes]     # only called when it's sent

    def message(self) -> dict:
        return {"key": self.key, **self.header}


class ScenePlan:
    """What the player shows when the engine plays the scene, in place of frames."""

    def __init__(self, layers: list[dict], parts: dict[str, Part], widgets: list | None = None) -> None:
        self.layers, self.parts = layers, parts
        self.widgets = widgets or [None] * len(layers)  # which widget each layer shows, if any
        # NaN and infinity aren't JSON; the engine would refuse them.
        self.text = json.dumps(layers, allow_nan=False)

    def __len__(self) -> int:
        return 1

    def __eq__(self, other) -> bool:
        # Layers name their parts, and a name stands for the exact content. A map can be
        # named before it's there (see Planner._map).
        return isinstance(other, ScenePlan) and self.text == other.text and self.parts.keys() == other.parts.keys()

    __hash__ = None

    def message(self, has=frozenset()) -> tuple[bytes, list[Part]]:
        """The start of a `scene` message and the parts it has to be followed by, for an
        engine that already `has` some."""
        new = [p for p in self.parts.values() if p.key not in has]
        parts = json.dumps([p.message() for p in new], allow_nan=False)
        size = sum(p.size for p in new)
        return f'{{"type": "scene", "bytes": {size}, "parts": {parts}, "layers": {self.text}}}\n'.encode(), new

    @property
    def complete(self) -> bool:
        return all(layer["map"] in self.parts for layer in self.layers if layer["kind"] == "world")

    def at_rest(self) -> "ScenePlan":
        """The scene as it is without the app: nobody says anything, and what the app has
        to keep up to date, like the time, isn't there."""
        layers = [self._at_rest(layer) for layer in self.layers if not layer.get("live")]
        text = json.dumps(layers)
        return ScenePlan(layers, {k: p for k, p in self.parts.items() if json.dumps(k) in text})

    def _at_rest(self, layer: dict) -> dict:
        if layer["kind"] == "sprite":
            idle = layer["intent"]["idle"]
            return {**layer, "intent": {"clip": idle, "after": idle, "idle": idle}}
        if layer["kind"] == "world":
            return {**layer, "people": [{**self._at_rest(p), "talks": p["id"] == layer["star"]} for p in layer["people"]]}
        return layer


class TooBig(Exception):
    pass


class Planner:
    def __init__(self, runner) -> None:
        self._runner = runner
        # What the last plan used, so that an unchanged text or picture keeps its key.
        self._parts: dict[tuple, Part] = {}
        self._now: dict[tuple, Part] = {}   # ...and this one so far
        self._count = 0
        self._prefix = ""                   # of the names we make up
        # Characters that were needed from a font besides ASCII, for as long as we run:
        # a bubble can stay up longer than we know of.
        self._letters: dict[str, set[str]] = {}

    def plan(self, scene) -> ScenePlan:
        """Raises TooBig or ValueError when the engine can't play this."""
        r = self._runner
        self._now = {}
        cw, ch = r.content_size
        layers, shows = [self._background(scene.background, cw, ch)], [None]
        widgets, on_top, npcs, music = self._arrange(scene)
        for widgets, music_up in ((widgets, False), (on_top, True)):
            if music_up and music:
                try:
                    layers.append(self._music_view(music))
                    shows.append(None)
                except Exception:
                    log.debug("music mode: can't describe it", exc_info=True)
            for widget in widgets:
                try:
                    layer = self._widget(widget, npcs.get(widget.id, []), music_up, cw, ch)
                except Exception:
                    log.debug("widget %s: can't describe it", widget.id, exc_info=True)
                    continue
                if layer:
                    layers.append(layer)
                    shows.append(widget)
        self._parts = self._now
        parts = {p.key: p for p in self._parts.values()}
        if sum(p.size for p in parts.values()) > MOST_BYTES:
            raise TooBig
        return ScenePlan(layers, parts, shows)

    # --- what's going on right now (previews have their own idea of that) ---
    def _arrange(self, scene):
        return self._runner._arrange(scene)

    def _intent(self, widget, sp) -> dict:
        """What a character does, and what it says."""
        r, cfg = self._runner, widget.config or {}
        clip, text, event = r._sprite_intent(sp, cfg, r._sprite_state(widget.id), time.monotonic(), False)
        return {"clip": clip, "text": text, "event": event,
                "after": r._clip_after_talking(sp, cfg), "idle": r._widget_idle(sp, cfg)}

    def _talks(self, npc, star: str | None) -> bool:
        return self._runner._npc_talks(npc.id, star, time.monotonic())

    def _hears(self, mm: dict) -> tuple[list | None, bool]:
        """The audio levels, and whether to make some up if there are none."""
        levels, made_up = self._runner._music_levels(mm)
        if levels is not None:
            self._runner._note_anim(1000.0 / self._runner._music_fps(mm), 0)  # they don't wait
        return levels, made_up

    # --- parts ---
    def _part(self, what: tuple, make: Callable[[], tuple[dict, int, Callable[[], bytes]]], name: str = "") -> Part:
        """The part that `what` names. `make` is only called for a new one."""
        part = self._now.get(what) or self._parts.get(what)
        if part is None:
            self._count += 1
            part = Part(name or f"{self._prefix}{what[0]}{self._count}", *make())
        self._now[what] = part
        return part

    # --- pictures ---
    def _pictures(self, what: tuple, images: list[Image.Image], durations=(0,), mask: Image.Image | None = None) -> str:
        """A picture or an animation; with a `mask`, only what that lets through."""
        def pixels():
            out = []
            for im in images:
                im = im.convert("RGB").convert("RGBA")  # pasted whole, so no alpha of its own
                if mask:
                    im.putalpha(mask)
                out.append(im.tobytes())
            return b"".join(out)

        def make():
            w, h = images[0].size
            header = {"kind": "picture", "width": w, "height": h, "ms": [max(0, d) for d in durations]}
            return header, w * h * 4 * len(images), pixels

        return self._part(("picture", *what), make).key

    def _drawn(self, what: tuple, cw: int, ch: int, draw: Callable[[Image.Image], None]) -> dict:
        """A layer with something only the app can draw, cut to size."""
        def make():
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            draw(canvas)
            box = canvas.getbbox() or (0, 0, 1, 1)
            image = canvas.crop(box)
            w, h = image.size
            header = {"kind": "picture", "width": w, "height": h, "ms": [0], "at": box[:2]}  # `at` is for below
            return header, w * h * 4, image.tobytes

        part = self._part(("picture", *what), make)
        x, y = part.header["at"]
        return {"kind": "picture", "picture": part.key, "x": x, "y": y}

    def _background(self, bg, cw: int, ch: int) -> dict:
        if bg.type == "color":
            return {"kind": "fill", "color": hex_rgb(bg.color)}
        if bg.type == "media" and bg.media_id:
            key = (bg.media_id, cw, ch, bg.fit, "bg")
            clip = self._runner._media_clip(bg.media_id, RenderOptions(cw, ch, fit=bg.fit), key)
            if clip:
                return {"kind": "picture", "picture": self._pictures(key, *clip[:2])}
        return {"kind": "fill", "color": [0, 0, 0]}

    def _music_view(self, music: dict) -> dict:
        """Music mode. The engine fades it in and out by itself, and moves all that moves."""
        r, mm, cw, ch, track = self._runner, *(music[k] for k in ("mm", "cw", "ch", "track"))
        levels, made_up = self._hears(mm)
        wave, title = r._music_layout(mm, cw, ch, track)
        layer = {
            "kind": "music", "live": True, "up": music["up"], "seconds": music["seconds"],
            "light": 1.0 - r._music_dim(mm), "levels": levels, "made_up": made_up,
            "wave": wave and dict(zip(("bottom", "tall", "color"), wave)), "title": None,
        }
        if title:
            font, scale, top, lines = title
            text = "".join(line[0] for line in lines)
            layer["title"] = {"font": self._font(font, text), "scale": scale, "top": top, "lines": lines}
        if mm.get("style") == "visualizer":
            return {**layer, "colors": r._art_palette(track)}
        art = r._music_art(mm, cw, ch, track) if track else None
        if art:
            name, images, durations, _ = art
            return {**layer, "picture": self._pictures(("art", *name), images, durations)}
        return {**layer, "picture": self._pictures(("no track", cw, ch), [r._no_track(cw, ch)])}

    def _widget(self, widget, npcs: list, music_up: bool, cw: int, ch: int) -> dict | None:
        r, kind = self._runner, widget.type
        looks = (kind, widget.x, widget.y, widget.color, widget.size, widget.align, repr(widget.config))
        if kind == "sprite":
            return self._sprite(widget, music_up)
        if kind == "world":
            return self._world(widget, npcs, cw, ch)
        if kind == "image":
            clip = r._image_clip(widget)
            if not clip:
                return None
            key = self._pictures(looks, *clip[:2])
            return {"kind": "picture", "picture": key, "x": int(widget.x), "y": int(widget.y)}
        if kind == "music":
            clip = r._music_clip(widget)
            if clip:
                key = self._pictures((r._music.now_playing().track_key, *looks), *clip)
                return {"kind": "picture", "picture": key, "x": int(widget.x), "y": int(widget.y), "live": True}
            shows = None
            def draw(base): r._draw_music(base, widget)
        elif kind == "nowplaying":
            shows = r._nowplaying_text(widget)
            def draw(base): r._draw_nowplaying(base, widget, cw, ch)
        else:
            shows = widget_text(widget, r._context())
            def draw(base): draw_widget(base, widget, r._context(), cw, ch)
        layer = self._drawn((shows, *looks), cw, ch, draw)
        if kind == "text":
            return layer
        return {**layer, "live": True}

    # --- characters ---
    def _sprite(self, widget, music_up: bool = False) -> dict | None:
        """A character, or None if its pictures can't be read."""
        r, cfg = self._runner, widget.config or {}
        sp = r._sprites.get(cfg.get("sprite_id")) if r._sprites else None
        if sp is None:
            return self._missing_sprite(widget)
        frames = r._sprite_renderer.frames(sp, 1, False)
        if not frames:
            return None
        intent, presence = self._intent(widget, sp), self._presence(cfg)
        return {
            "kind": "sprite", "id": widget.id, "sprite": self._character(sp, frames),
            "x": int(widget.x), "y": int(widget.y),
            "scale": max(1, min(MAX_SCALE, int(cfg.get("scale", 1) or 1))),
            "flip": bool(cfg.get("flip")),
            "bubble": self._bubble(widget, intent["text"]), "presence": presence,
            "over_music": music_up and bool(presence) and presence["music"] == "events",
            "intent": intent,
        }

    def _presence(self, cfg: dict) -> dict | None:
        """How it leaves and comes back, if it does."""
        pres = self._runner._presence_cfg(cfg)
        way = str(pres.get("direction", "left"))
        return {
            "leaves": str(pres.get("mode")) == "on_events", "music": str(pres["music"]),
            "idle_seconds": max(0.0, float(pres.get("idle_seconds", 10) or 0)),
            "direction": way if way in ("left", "right", "up", "down") else "left",
            "exit_clip": str(pres.get("exit_clip") or ""), "enter_clip": str(pres.get("enter_clip") or ""),
            "exit_seconds": max(0.05, float(pres.get("exit_seconds", 1.0) or 0.05)),
            "enter_seconds": max(0.05, float(pres.get("enter_seconds", 1.0) or 0.05)),
            "wake_on": [e for e in pres.get("wake_on") or [] if e in TRIGGER_EVENTS],
        }

    def _character(self, sp, frames) -> str:
        def make():
            used = {0: 0}  # the sprite's own frame number → where it is in what we send
            clips = {}
            for name, clip in sp.clips.items():
                numbers = [max(0, min(len(frames) - 1, i)) for i in clip.frames]
                for i in numbers:
                    used.setdefault(i, len(used))
                clips[name] = self._clip(clip, [used[i] for i in numbers])
            sizes = []
            for i in used:
                _, (left, top, right, bottom) = sp.frame_at(i)
                sizes.append((right - left, bottom - top))
            w, h = sp.box
            a = sp.anchor or "bottom-center"
            header = {
                "kind": "sprite", "width": w, "height": h, "sizes": sizes, "clips": clips,
                "fallback": sp.clip_or_fallback(None)[0],
                "anchor": [-1 if a.endswith("left") else 1 if a.endswith("right") else 0,
                           -1 if a.startswith("top") else 1 if a.startswith("bottom") else 0],
            }
            return header, sum(w * h * 4 for w, h in sizes), lambda: b"".join(frames[i].tobytes() for i in used)

        # The store changes a sprite in place, so this name includes what's in it.
        return self._part(("sprite", sp.id, sp.version), make, f"sprite/{sp.id}/{sp.version}").key

    @staticmethod
    def _clip(clip: Clip, frames: list[int]) -> dict:
        timed = any(d > 0 for d in clip.durations[: len(frames)])
        return {
            "frames": frames, "ms": [clip.frame_ms(i) for i in range(len(frames))] if timed else [],
            "fps": max(0.5, clip.fps), "loop": clip.loop, "flip": clip.flip,
        }

    def _missing_sprite(self, widget) -> dict:
        """The tile that shows where a character without pictures is."""
        cfg = widget.config or {}
        scale = max(1, min(MAX_SCALE, int(cfg.get("scale", 1) or 1)))
        w, h = max(1, int(cfg.get("w") or 16)), max(1, int(cfg.get("h") or 16))

        def make():
            header = {"kind": "sprite", "width": 16 * scale, "height": 16 * scale, "anchor": [-1, -1],
                      "sizes": [(w, h)], "clips": {}, "fallback": "", "fixed": True}
            tile = Image.new("RGBA", (w, h))
            self._runner._draw_missing_sprite(tile, widget, 0, 0)
            return header, w * h * 4, tile.tobytes

        part = self._part(("nobody", w, h, scale, repr(cfg.get("font"))), make)
        return {
            "kind": "sprite", "id": widget.id, "sprite": part.key,
            "x": int(widget.x), "y": int(widget.y), "scale": 1, "bubble": self._bubble(widget, ""),
            "intent": {"clip": "", "after": "", "idle": ""},
        }

    def _bubble(self, widget, text: str) -> dict:
        bub = self._runner._bubble_cfg(widget.config or {})
        side, b = str(bub.get("side", "auto")), bub.get("box")
        by_hand = side == "custom" and isinstance(b, dict)
        tail, tail_at = str(bub.get("tail", "auto") or "auto").lower(), bub.get("tail_at")
        return {
            "font": self._font(get_font(bub.get("font")) if bub.get("font") else widget_font(widget), text),
            "scale": max(1, int(bub.get("scale", 1) or 1)),
            "side": side if side in _SIDES else "auto",
            "dark": str(bub.get("style", "light")) == "dark",
            "box": [int(b.get("dx", 0)), int(b.get("dy", 0)), max(4, int(b.get("w", 24))), max(4, int(b.get("h", 12)))]
            if by_hand else None,
            "radius": int(bub.get("radius", 2) or 0),
            "tail": tail if tail in _EDGES else "none",
            "tail_at": None if tail_at is None else max(0.0, min(1.0, float(tail_at))),
            "cps": max(2.0, float(bub.get("cps", 18) or 18)),
            "hold": max(0.0, float(bub.get("hold", 1.5) or 0)),
        }

    def _font(self, font, text: str) -> str:
        if isinstance(font, EmbeddedFont):
            letters = "".join(font.glyphs)
        else:
            more = self._letters.setdefault(font.name, set())
            more.update(set(text) - set(_ASCII) - {"\n"})
            letters = _ASCII + "".join(sorted(more))

        def make():
            glyphs, pixels = [], []
            gap = 1 if isinstance(font, EmbeddedFont) else 0
            for c in letters:
                w = max(1, font.text_width(c, 1) + 1 - gap)
                canvas = Image.new("L", (w, font.height + 2), 0)
                font.draw(canvas, 0, 0, c, 255, 1)
                glyphs.append((c, font.advance_of(c) - gap, *canvas.size))
                pixels.append(canvas.tobytes())
            data = b"".join(pixels)
            return {"kind": "font", "height": font.height, "gap": gap, "glyphs": glyphs}, len(data), lambda: data

        return self._part(("font", font.name, letters), make).key

    # --- worlds ---
    def _world(self, widget, npcs: list, cw: int, ch: int) -> dict | None:
        r, cfg = self._runner, widget.config or {}
        world = r._worlds.get(cfg.get("world_id")) if r._worlds else None
        if world is None:
            return None
        npcs = [n for n in npcs if not n.hidden]
        star = r._world_star(Scene(widgets=npcs), widget)
        people = []
        for n in npcs:
            # Someone whose pictures can't be read still lives there, unseen.
            person = self._sprite(n) or {**self._missing_sprite(n), "sprite": "", "scale": 1}
            brain = (n.config or {}).get("brain")
            base, radius, speed, lo, hi = brain_settings(brain)
            people.append({
                **person, "presence": None, "over_music": False,
                "spawn": str((n.config or {}).get("spawn") or ""), "talks": self._talks(n, star),
                "brain": {
                    "wanders": base == "wander", "radius": radius, "speed": speed, "pause": [lo, hi],
                    "routine": [{"at": s.at, "spot": s.spot, "do": s.do, "clip": s.clip} for s in parse_routine(brain)],
                },
            })
        return {
            "kind": "world", "id": widget.id, "map": self._map(world),
            "x": int(widget.x), "y": int(widget.y),
            "w": max(1, int(cfg.get("w") or cw)), "h": max(1, int(cfg.get("h") or ch)),
            "clock": self._clock(cfg), "weather": self._weather(cfg),
            "place": [getattr(r._settings, k, 0.0) or 0.0 for k in ("weather_lat", "weather_lon")],
            "tours": str(cfg.get("camera") or "star") == "tour",
            "smoothing": float(cfg.get("smoothing", 0.15) or 0.15),
            "star": star, "people": people,
        }

    @staticmethod
    def _clock(cfg: dict):
        clock = str(cfg.get("clock") or "off")
        fixed = parse_hm(clock)
        if fixed is not None:
            return {"fixed": fixed}
        if clock == "fast":
            return {"fast": max(0.5, float(cfg.get("day_minutes") or 4))}
        return "off" if clock == "off" else "real"

    def _weather(self, cfg: dict) -> str | None:
        kind = str(cfg.get("weather") or "off")
        if kind == "real":
            return amb_mod.weather_kind((self._runner._weather or {}).get("code"))
        return None if kind == "off" else kind if kind in amb_mod.WEATHERS else "clear"

    def _map(self, world) -> str:
        # Named the same after a restart, so that everyone stays where they are.
        name = f"map/{world.id}/{world.version}"
        layers = self._runner._world_renderer.ready(world)  # big maps render on a worker
        if layers is None:
            # Meanwhile the one from before an edit will do. After a start there is none,
            # but then the engine often still has this very map.
            before = next((what for what in self._parts if what[:2] == ("map", world.id)), None)
            return self._part(before, None).key if before else name

        def make():
            d = world.data
            places = {kind: [(name, float(p[0]), float(p[1])) for name, p in (d.get(kind) or {}).items()]
                      for kind in ("spots", "spawns", "shots")}
            header = {
                "kind": "map", "side": d.get("view", "topdown") == "side",
                "wrap_x": bool(d.get("wrap_x")), "wrap_y": bool(d.get("wrap_y")),
                "columns": d["cols"], "rows": d["rows"], "tile_width": d["tile_w"], "tile_height": d["tile_h"],
                "lights": [
                    {"x": li["x"], "y": li["y"], "w": li["w"], "h": li["h"], "radius": li["radius"],
                     "color": hex_rgb(li["color"]), "hours": amb_mod.light_hours(li["hours"])}
                    for li in d.get("lights") or []
                ],
                **places,
            }
            solid = bytes(1 if s else 0 for s in d["solid"])
            size = len(solid) + sum(im.width * im.height * 4 for im in layers)
            return header, size, lambda: solid + b"".join(im.tobytes() for im in layers)

        return self._part(("map", world.id, world.version), make, name).key
