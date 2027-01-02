"""Scene compositor: runs on the Pi, composites background + widgets each tick,
and pushes the result to the panel. Persistent — the clock ticks and weather
refreshes with no browser open."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import math
import random

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageEnhance

from .. import perf, storage
from ..config import DATA_DIR, Settings
from ..display import Player
from ..sprites import TRIGGER_EVENTS, SpriteRenderer, Trigger, anchor_offset, clean_clip_name, draw_bubble, visible_chars
from ..imaging import (
    Frame,
    RenderOptions,
    SpinOptions,
    decode_source,
    process_frame,
    render_disc_frames,
    render_to_frames,
)
from ..library import LibraryStore
from ..library.store import RenderSettings
from ..music import current_levels, synth_levels
from ..world import ambience as amb_mod
from ..world.render import WorldRenderer, crop_view
from ..world.routine import place_npc, step_life
from ..world.sim import Camera, Grid, step_camera
from .model import Background, Scene, Widget, default_music, load_scene, save_scene
from .pixelfont import get_font
from .plan import Planner, ScenePlan, TooBig
from .preview import Previews
from .render import (
    box_for,
    draw_boxed_text,
    draw_pixel_text,
    draw_widget,
    hex_rgb,
    scale_for,
    widget_font,
)

log = logging.getLogger(__name__)

_WEATHER_TTL = 600.0  # seconds between weather refreshes
_WEATHER_RETRY = 60.0  # ...and after a failed one
_PLAN_INTERVAL = 0.1   # how soon the engine hears that something happened
# The scene that the engine starts with after a power cut, before the app is up. Written
# once a scene has stayed the same for a while: not for every step of an edit.
LAST_SCENE = DATA_DIR / "engine-scene.bin"
_LAST_SCENE_AFTER = 30.0
_LAST_SCENE_BYTES = 16 * 1024 * 1024
_ART_PATIENCE = 5.0    # seconds the last song stays up while the next one's art isn't ready
_TITLE_COLORS = ((255, 255, 255), (200, 204, 214))  # title, artist
# The engine has the same two (native/engine/draw/src/scene/music.rs):
_UNSEEN_EVERY = 0.25   # seconds between steps of a scene that's entirely behind the music view
_EASE = 12.0           # how fast the bars follow what's heard: all the way in 1/12 s
_TOUR_SECONDS = 20.0  # how long the camera rests on each shot when touring
_OPEN_METEO = "https://api.open-meteo.com/v1/forecast"

# Speech-bubble defaults (per widget, in config.bubble). Which clip plays for
# which event lives on the sprite itself (its trigger list, set in the studio).
_DEFAULT_BUBBLE = {
    "enabled": True,
    "notifications": True,   # present notifications as a speech bubble
    "track": True,           # announce a new track ("♪ title / artist")
    "track_seconds": 6.0,
    "side": "auto",          # auto | left | right | above | below | custom (uses `box`)
    "box": None,             # custom placement: {dx, dy, w, h} relative to the sprite's top-left
    "style": "light",        # light (white bubble) | dark (black, white border)
    "font": None,            # None = widget font
    "cps": 18,               # typewriter speed, characters per second
    "hold": 1.5,             # seconds the bubble lingers after the last character
    "radius": 2,             # corner rounding in px (0 = square)
    "tail": "auto",          # auto (faces the sprite) | left | right | top | bottom | none
    "tail_at": None,         # 0..1 along that edge; None = aim at the sprite
    "sample": "Hi!",         # shown in the editor preview so you can place it
}

# Presence: whether the sprite stays on the panel, or leaves when nothing is
# happening and comes back for events (per widget, in config.presence).
_DEFAULT_PRESENCE = {
    "mode": "always",        # always | on_events
    "idle_seconds": 10,      # how long after the last event before it leaves
    "direction": "left",     # left | right | up | down — where it exits (and returns from)
    "exit_clip": "",         # animation while leaving ("" = keep current)
    "enter_clip": "",        # animation while returning ("" = keep current)
    "exit_seconds": 1.0,
    "enter_seconds": 1.0,
    "wake_on": ["say", "notification", "track"],  # events that bring it back / keep it
    # While the music view is up: "hide" = fade out with the scene (old
    # behaviour); "events" = hidden behind it but pops over for events, using
    # the exit/enter animation above; "always" = stays on top of the music view.
    "music": "events",
}


@dataclass
class _SpriteState:
    """Per-widget runtime state (never persisted): which clip is playing and
    since when, plus any explicit 'say' the API asked for."""
    clip: str | None = None
    clip_started: float = 0.0
    say_text: str = ""
    say_clip: str = ""
    say_until: float = 0.0
    # Speech bubble typewriter: the text being shown and when it started.
    bubble_text: str = ""
    bubble_started: float = 0.0
    pending_text: str = ""      # text that arrived while the sprite was off-screen
    # Presence (off-screen when idle): in | leaving | out | entering
    phase: str = "in"
    phase_started: float = 0.0
    last_event_at: float = 0.0
    music_forced: bool = False  # currently on the music layer in "events" mode
    say_widget: bool = False    # the active say targeted this widget by id (NPCs: lets a non-star talk)


def _opts_key(cfg: dict) -> tuple:
    """Hashable cache key for an image widget's render settings."""
    crop = cfg.get("crop")
    window = cfg.get("window")
    return (
        cfg.get("fit", "cover"),
        round(float(cfg.get("brightness", 1.0)), 3),
        round(float(cfg.get("contrast", 1.0)), 3),
        round(float(cfg.get("saturation", 1.0)), 3),
        bool(cfg.get("nearest", False)),
        tuple(sorted(crop.items())) if isinstance(crop, dict) else None,
        tuple(window) if isinstance(window, (list, tuple)) else None,
        int(cfg.get("off_x", 0)),
        int(cfg.get("off_y", 0)),
        int(cfg.get("zoom", 1)),
    )


class SceneRunner:
    def __init__(
        self,
        player: Player,
        library: LibraryStore,
        settings: Settings,
        music=None,
        sprites=None,
        worlds=None,
    ) -> None:
        self._player = player
        self._library = library
        self._settings = settings
        self._music = music  # MusicPoller — source for the "music" album-art widget
        # Sprite sheets (the assistant's body) + a frame cache. The notification
        # manager is attached after construction (it's built later in main.py).
        self._sprites = sprites
        self._sprite_renderer = SpriteRenderer(sprites) if sprites else None
        self._sprite_states: dict[str, _SpriteState] = {}
        # Worlds (tilemaps NPC sprites live on): pre-rendered layers + per world
        # widget runtime state (NPC positions, camera). Never persisted.
        self._worlds = worlds
        self._world_renderer = WorldRenderer(worlds) if worlds else None
        self._world_states: dict[str, dict] = {}
        self._notifications = None
        self._last_track_key: str | None = None
        self._track_changed_at = 0.0
        self.scene: Scene = load_scene()
        self._client = httpx.AsyncClient(timeout=8.0)

        self._weather: dict | None = None
        self._weather_next = 0.0  # monotonic time the next fetch is due
        self._weather_task: asyncio.Task | None = None
        self._values: dict[str, object] = {}
        # Rendered media frames keyed by (media_id, w, h, fit) — shared by the
        # background and image widgets.
        self._media_cache: dict[tuple, tuple] = {}
        # Decoded (downscaled) source frames keyed by (media_id, max_side) so
        # editing never re-decodes the original file — decode once, re-render cheap.
        self._source_cache: dict[tuple, tuple] = {}
        self._anim_total = 0  # longest animation loop (ms) seen in the last render
        # Rendered album-art tiles keyed by (track_key, w, h, fit). Shared with a
        # background worker (see _submit_music_render), so guard it with a lock.
        self._music_cache: dict[tuple, Image.Image] = {}
        self._music_lock = threading.Lock()
        self._music_pending: set = set()
        # Album art is rasterised OFF the event loop — 36 supersampled disc
        # frames take a couple of seconds on a Pi, and doing that inline froze
        # the whole compositor on every track change. One worker: serialise the
        # heavy renders rather than thrash the CPU.
        self._music_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="music-art"
        )
        # Circular paste masks — cheap, main-thread only, kept out of the shared
        # cache so they never contend with the worker.
        self._mask_cache: dict[tuple, Image.Image] = {}
        # Album-art palettes for the visualizer, keyed by track.
        self._palette_cache: dict[str, tuple] = {}
        self._viz_ramps: dict[tuple, Image.Image] = {}  # by size
        # Music view: the art that was there last (see _music_art), the audio levels as
        # they're shown, and since when; pre-rendered marquee text masks.
        self._music_last_art: tuple | None = None
        self._heard: tuple[list[float], float] = ([], 0.0)
        self._marquee_cache: dict[tuple, Image.Image] = {}
        # The last frame (or plan, see below) given to the player — identical ones
        # are skipped.
        self._last_pushed: bytes | ScenePlan | None = None
        # With the engine, scenes are described to it instead of drawn here.
        self._planner = Planner(self)
        self._plan_problem: str | None = None
        self._at_rest: ScenePlan | None = None  # for LAST_SCENE, and when to write it
        self._keep_at: float | None = None
        # The compositor ticks as fast as the fastest on-screen animation needs
        # (so GIFs play at native speed), capped only to bound runaway frame
        # rates. 60 covers every real-world GIF; 64x64 compositing is trivially
        # cheap even on a Pi 3. Static scenes fall back to a slow idle tick that
        # still keeps the clock/weather fresh.
        self._max_fps = 60
        self._idle_interval = 0.5
        self._min_frame_ms: float | None = None
        self._task: asyncio.Task | None = None
        self.preview_lock = asyncio.Lock()
        self.previews = Previews(self)
        # Music mode is a per-scene setting (scene.music). While a track plays
        # the composite crossfades into the fullscreen music view; this is the
        # current blend (0 = scene, 1 = music view), when it was last stepped, whether it
        # has arrived, and the track that's shown (np, art, key).
        self._music_blend = 0.0
        self._blend_at = time.monotonic()
        self._blend_rests = True
        self._music_shown: tuple | None = None
        self._beneath: tuple[float, Image.Image | None] = (0.0, None)  # the scene, and when it was drawn

    # --- lifecycle ---
    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="scene")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._weather_task:
            self._weather_task.cancel()
        await self._client.aclose()
        self._music_executor.shutdown(wait=False)
        self._player.clear_scene()

    def attach_notifications(self, manager) -> None:
        self._notifications = manager

    # --- API-facing ---
    @property
    def content_size(self) -> tuple[int, int]:
        return self._settings.content_size

    def set_scene(self, scene: Scene) -> None:
        self.scene = scene
        save_scene(scene)
        # Drop runtime state for sprites that are no longer in the scene.
        keep = {w.id for w in scene.widgets}
        self._sprite_states = {k: v for k, v in self._sprite_states.items() if k in keep}
        self._world_states = {k: v for k, v in self._world_states.items() if k in keep}
        self._last_pushed = None
        if not scene.enabled:
            self._player.clear_scene()
            self._forget_last_scene()

    def say(self, text: str, clip: str = "", duration: float = 5.0, widget_id: str | None = None) -> int:
        """Make the scene's sprite(s) say `text` (speech bubble) while playing
        `clip` (default: the widget's notify reaction) for `duration` seconds.
        Targets one widget by id, or every sprite widget — except NPCs on a
        world, where only the world's star speaks unless targeted by id.
        Returns the count."""
        now = time.monotonic()
        n = 0
        links = self._npc_links(self.scene)
        for w in self.scene.widgets:
            if w.type != "sprite" or (widget_id and w.id != widget_id):
                continue
            if w.id in links and (not self._world_live(links[w.id])
                                  or (not widget_id and self._world_star(self.scene, links[w.id]) != w.id)):
                continue
            st = self._sprite_state(w.id)
            st.say_widget = bool(widget_id)
            st.say_text = (text or "").strip()
            st.say_clip = clip or ""
            st.say_until = now + max(0.5, float(duration))
            n += 1
        return n

    def set_enabled(self, enabled: bool) -> None:
        self.scene.enabled = enabled
        save_scene(self.scene)
        self._last_pushed = None  # switched on again, even the same frame is new
        if not enabled:
            self._player.clear_scene()
            self._forget_last_scene()

    def push_value(self, name: str, value) -> None:
        self._values[name] = value

    def set_music_mode(self, on: bool) -> None:
        """Turn the active scene's music mode on/off and persist it."""
        music = {**default_music(), **(self.scene.music or {})}
        music["enabled"] = bool(on)
        self.scene.music = music
        save_scene(self.scene)
        log.info("music mode %s", "ON" if on else "OFF")

    def music_mode(self) -> bool:
        return bool((self.scene.music or {}).get("enabled"))

    def summary(self) -> dict:
        """The switches, and which scene this is (see Scene.revision)."""
        return {"enabled": self.scene.enabled, "music_mode": self.music_mode(), "revision": self.scene.revision()}

    def status(self) -> dict:
        planned = isinstance(self._last_pushed, ScenePlan)  # then the engine knows how it's going
        playing = (self._player.scene_status() if planned else None) or {"sprites": {}, "worlds": {}}
        return {
            **self.summary(),
            "music_blend": round(self._music_blend, 2),
            "widgets": len(self.scene.widgets),
            "weather": self._weather,
            "values": self._values,
            "sprites": {
                wid: {"clip": st.clip, "saying": st.say_until > time.monotonic(), "phase": st.phase, **playing["sprites"].get(wid, {})}
                for wid, st in self._sprite_states.items()
            },
            "worlds": playing["worlds"] if planned else
            {wid: self._world_status(st) for wid, st in self._world_states.items()},
        }

    @staticmethod
    def _world_status(st: dict) -> dict:
        """What's going on in a world right now (for the UI, bots and tests)."""
        minutes, amb = int(st.get("hour", 0.0) * 60 + 1e-6), st.get("amb")
        return {
            "time": f"{minutes // 60 % 24:02d}:{minutes % 60:02d}",
            "phase": amb.phase if amb else None,
            "weather": amb.weather if amb else None,
            "npcs": {
                nid: {"x": round(b.x), "y": round(b.y), "moving": b.moving, "inside": b.inside,
                      "arrived": b.arrived, "spot": b.stop.split("/", 1)[1].rsplit("/", 1)[0] if b.stop else None}
                for nid, b in st["npcs"].items()
            },
        }

    # --- loop ---
    async def _loop(self) -> None:
        log_at = 0.0
        next_at = 0.0  # deadline of the next tick (fixed-rate pacing)
        while True:
            try:
                if self.scene.enabled:
                    self._maybe_refresh_weather()
                    self._update_signals()
                    t0 = time.perf_counter()
                    plan = self._plan()
                    frame = plan or self._composite()
                    perf.composite.add((time.perf_counter() - t0) * 1000.0)
                    # Only push what actually changed: a static view costs the
                    # matrix nothing, and the player keeps the last one.
                    data = plan or frame.tobytes()
                    if data != self._last_pushed:
                        self._last_pushed = data
                        self._player.set_scene(frame)
                        if plan and plan.complete:
                            self._keep_for_next_start(plan)
                    now = time.monotonic()
                    if self._keep_at and now >= self._keep_at:
                        self._keep_at = None
                        await asyncio.to_thread(self._write_last_scene, self._at_rest)
                    if now - log_at >= 30.0:  # periodic load line in the terminal
                        log_at = now
                        c = perf.composite.stats()
                        log.info(
                            "perf: composite avg %.1fms max %.1fms (~%s fps) · cpu %s%% · load %s",
                            c["avg_ms"], c["max_ms"], c["fps"],
                            perf._proc_cpu_pct(), perf.snapshot().get("load_avg"),
                        )
                    # Fixed-rate pacing: sleep until the next deadline rather than
                    # a full interval after rendering, so render time and event-
                    # loop hiccups don't stretch (then compress) the frame period.
                    interval = self._tick_interval()
                    if next_at <= 0.0 or now - next_at > interval:
                        next_at = now + interval  # (re)start the cadence
                    else:
                        next_at += interval
                    await asyncio.sleep(max(0.0, next_at - time.monotonic()))
                else:
                    self._set_banner_suppressed(False)
                    self._last_pushed = None
                    next_at = 0.0
                    await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scene tick failed")
                await asyncio.sleep(1.0)

    def _maybe_refresh_weather(self) -> None:
        """Start a weather fetch when one is due. It runs beside the render loop,
        never inside it: a slow or dead connection must not stall the panel."""
        if not any(
            w.type == "weather" or (w.type == "world" and (w.config or {}).get("weather") == "real")
            for w in self.scene.widgets
        ):
            return
        now = time.monotonic()
        if now < self._weather_next or (self._weather_task and not self._weather_task.done()):
            return
        lat, lon = self._settings.weather_lat, self._settings.weather_lon
        if not lat and not lon:
            return
        self._weather_next = now + _WEATHER_RETRY  # until it succeeds
        self._weather_task = asyncio.create_task(self._fetch_weather(lat, lon), name="weather")

    async def _fetch_weather(self, lat: float, lon: float) -> None:
        try:
            resp = await self._client.get(
                _OPEN_METEO,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,weather_code",
                    "temperature_unit": self._settings.weather_unit,
                },
            )
            resp.raise_for_status()
            cur = resp.json().get("current", {})
            self._weather = {
                "temp": cur.get("temperature_2m", 0),
                "unit": "F" if self._settings.weather_unit == "fahrenheit" else "C",
                "code": cur.get("weather_code"),
            }
            self._weather_next = time.monotonic() + _WEATHER_TTL
        except (httpx.HTTPError, ValueError) as exc:
            log.debug("weather fetch failed: %s", exc)

    # --- compositing ---
    def _tick_interval(self) -> float:
        """Seconds until the next tick: the fastest active animation frame,
        clamped to the fps cap; the idle interval when nothing is animating."""
        idle = _PLAN_INTERVAL if isinstance(self._last_pushed, ScenePlan) else self._idle_interval
        if self._min_frame_ms:
            return min(idle, max(1.0 / self._max_fps, self._min_frame_ms / 1000.0))
        return idle

    def _plan(self) -> ScenePlan | None:
        """What the engine has to know to play the scene by itself. None if it has to be
        drawn here: without the engine, or when there's something it can't do."""
        if not self._player.plays_scenes():
            return None
        self._min_frame_ms = None
        problem = plan = None
        try:
            plan = self._planner.plan(self.scene)
        except TooBig:
            problem = "the scene is too big"
        except Exception as exc:
            log.debug("can't describe the scene", exc_info=True)
            problem = f"{type(exc).__name__}: {exc}"
        if problem != self._plan_problem:
            self._plan_problem = problem
            if problem:
                log.warning("the engine can't play this scene, so it's drawn here: %s", problem)
        return plan

    def _keep_for_next_start(self, plan: ScenePlan) -> None:
        rest = plan.at_rest()
        if rest != self._at_rest:
            self._at_rest, self._keep_at = rest, time.monotonic() + _LAST_SCENE_AFTER

    def _write_last_scene(self, plan: ScenePlan) -> None:
        line, parts = plan.message()
        if sum(p.size for p in parts) > _LAST_SCENE_BYTES:
            LAST_SCENE.unlink(missing_ok=True)
            return
        data = line + b"".join(p.pixels() for p in parts)
        if not LAST_SCENE.exists() or LAST_SCENE.read_bytes() != data:
            storage.save(LAST_SCENE, data)
        if not self.scene.enabled:  # switched off meanwhile
            LAST_SCENE.unlink(missing_ok=True)

    def _forget_last_scene(self) -> None:
        self._at_rest = self._keep_at = None
        LAST_SCENE.unlink(missing_ok=True)

    def _composite(self) -> Image.Image:
        self._min_frame_ms = None
        return self.render(self.scene)

    # --- signals the sprites react to ---
    def _update_signals(self) -> None:
        """Once per live tick: detect track changes and decide whether a sprite
        is presenting notifications (which hides the banner)."""
        now = time.monotonic()
        np = self._music.now_playing() if self._music else None
        key = np.track_key if (np and np.playing) else None
        if key != self._last_track_key:
            self._last_track_key = key
            if key:
                self._track_changed_at = now
                log.info("track change detected: %s", key.replace("\u241f", " / "))
        music_up = bool((self.scene.music or {}).get("enabled")) and self._music_blend > 0.5
        links = self._npc_links(self.scene)
        presenting = any(
            w.type == "sprite" and not getattr(w, "hidden", False)
            and (w.config or {}).get("sprite_id")
            and self._bubble_cfg(w.config).get("enabled", True)
            and self._bubble_cfg(w.config).get("notifications", True)
            and (
                # NPCs: only the world's star talks, and music mode always hides the world.
                (not music_up and self._world_live(links[w.id]) and self._world_star(self.scene, links[w.id]) == w.id)
                if w.id in links else
                not (music_up and str(self._presence_cfg(w.config or {})["music"]) == "hide")
            )
            for w in self.scene.widgets
        )
        self._set_banner_suppressed(presenting)

    def _set_banner_suppressed(self, on: bool) -> None:
        if self._notifications is not None:
            self._notifications.set_banner_suppressed(on)

    def _sprite_state(self, widget_id: str) -> _SpriteState:
        return self._sprite_states.setdefault(widget_id, _SpriteState())

    @staticmethod
    def _bubble_cfg(cfg: dict) -> dict:
        return {**_DEFAULT_BUBBLE, **(cfg.get("bubble") or {})}

    @staticmethod
    def _presence_cfg(cfg: dict) -> dict:
        return {**_DEFAULT_PRESENCE, **(cfg.get("presence") or {})}

    @staticmethod
    def _widget_triggers(sp, cfg: dict) -> list:
        """Which animation plays for which event is decided per placed sprite
        (config.triggers, edited in the scene editor). Older scenes without it
        fall back to the sprite's own trigger list."""
        raw = cfg.get("triggers")
        if not isinstance(raw, list):
            return list(sp.triggers)
        out = []
        for t in raw:
            if not isinstance(t, dict) or str(t.get("event") or "") not in TRIGGER_EVENTS:
                continue
            params = t.get("params") if isinstance(t.get("params"), dict) else {}
            out.append(Trigger(id=str(t.get("id") or ""), event=str(t["event"]),
                               clip=clean_clip_name(str(t.get("clip") or "")), params=dict(params)))
        return out

    @staticmethod
    def _widget_idle(sp, cfg: dict) -> str:
        return clean_clip_name(str(cfg.get("idle_clip") or "")) or sp.idle_clip or "idle"

    def render(self, scene: Scene, at_ms: float | None = None, music_preview: bool = False) -> Image.Image:
        """Composite any scene at the panel content size (used live + for preview).
        `at_ms` overrides the animation clock so a whole loop can be rendered.
        `music_preview` forces the music-mode view (editor design aid)."""
        cw, ch = self._settings.content_size
        widgets, on_top, npcs, info = self._arrange(scene, at_ms, music_preview)
        live, now = at_ms is None, time.monotonic()
        if live and info and info["blend"] >= 1 and self._beneath[1] and now - self._beneath[0] < _UNSEEN_EVERY:
            base = self._beneath[1]  # nobody sees it, so it only has to keep going
        else:
            base = self._draw_widgets(scene, widgets, npcs, cw, ch, at_ms)
            if live:
                self._beneath = (now, base)
        if info:
            try:
                base = self._music_compose(base, info)
            except Exception:
                log.debug("music mode render failed", exc_info=True)
            for widget in on_top:
                try:
                    self._draw_sprite(base, widget, at_ms, music_up=True)
                except Exception:
                    log.debug("widget %s draw failed", widget.id, exc_info=True)
        return base

    def _draw_widgets(self, scene: Scene, widgets: list, npcs: dict, cw: int, ch: int, at_ms) -> Image.Image:
        """The scene itself, without the music view and what's on top of that."""
        base = self._background(scene.background, cw, ch, at_ms)
        ctx = self._context()
        for widget in widgets:
            try:
                if widget.type == "image":
                    self._draw_image(base, widget, at_ms)
                elif widget.type == "music":
                    self._draw_music(base, widget, at_ms)
                elif widget.type == "nowplaying":
                    self._draw_nowplaying(base, widget, cw, ch)
                elif widget.type == "sprite":
                    self._draw_sprite(base, widget, at_ms)
                elif widget.type == "world":
                    self._draw_world(base, widget, npcs[widget.id], at_ms)
                else:
                    draw_widget(base, widget, ctx, cw, ch)
            except Exception:
                log.debug("widget %s draw failed", widget.id, exc_info=True)
        return base

    def _context(self) -> dict:
        """What the text widgets can show."""
        return {"weather": self._weather, "values": self._values}

    def _arrange(self, scene: Scene, at_ms=None, music_preview: bool = False):
        """What there is to draw: (widgets, sprites on top of the music view, the NPCs
        of each world by its widget id, the music view or None while it's not up)."""
        # Music mode: step the crossfade first so we know whether the music view
        # is up; sprites set to ride on top of it are drawn after it instead of
        # fading out with the scene.
        info = None
        try:
            info = self._music_blend_step(scene, at_ms, music_preview)
        except Exception:
            log.debug("music mode step failed", exc_info=True)
        if info and info["blend"] <= 0:
            info = None
        links = self._npc_links(scene)
        npcs: dict[str, list] = {w.id: [] for w in scene.widgets if w.type == "world"}
        widgets, on_top = [], []
        for widget in scene.widgets:
            if widget.id in links:
                npcs[links[widget.id].id].append(widget)  # drawn by their world; never ride over music mode
            elif getattr(widget, "hidden", False):
                continue
            elif widget.type == "sprite" and info and str(self._presence_cfg(widget.config or {})["music"]) != "hide":
                on_top.append(widget)
            else:
                widgets.append(widget)
        return widgets, on_top, npcs, info

    # --- music mode: crossfade the scene into fullscreen now-playing art ---
    def _music_blend_step(self, scene: Scene, at_ms, music_preview: bool) -> dict | None:
        """Advance the crossfade for this render and return what's needed to show the
        music view (blend, track, art), or None when music mode is off."""
        mm = {**default_music(), **(scene.music or {})}
        preview = at_ms is not None
        if not mm.get("enabled") and not music_preview:
            if not preview:
                self._music_blend, self._blend_rests, self._music_shown = 0.0, True, None
            return None
        cw, ch = self._settings.content_size
        np = self._music.now_playing() if self._music else None
        playing = bool(np and np.playing)
        art = self._music.art_bytes() if playing else None
        track = (np, art, np.track_key) if art else None
        # Is the fullscreen art ready? (rendered off-loop; kicks off the render)
        ready = bool(track) and (mm.get("style") == "visualizer"
                                 or self._music_art(mm, cw, ch, track, remember=not preview) is not None)
        fade = mm.get("transition_ms")
        seconds = max(0.05, float(800 if fade is None else fade) / 1000.0)

        if preview:
            up, blend = True, 1.0 if (music_preview or ready) else 0.0
        else:
            now = time.monotonic()
            if ready:
                self._music_shown = track
            elif playing and self._music_blend > 0 and now - self._track_changed_at < _ART_PATIENCE:
                ready = True  # the next song: this one stays until its art is there
            track = self._music_shown  # also while it fades out
            up, target = ready, 1.0 if ready else 0.0
            # It may be a while since the last frame if nothing moved: start with a step,
            # not with a jump.
            dt = 1 / 60 if self._blend_rests else min(0.5, max(0.0, now - self._blend_at))
            self._blend_at = now
            step = dt / seconds
            delta = max(-step, min(step, target - self._music_blend))
            self._music_blend = blend = max(0.0, min(1.0, self._music_blend + delta))
            self._blend_rests = blend == target
            if blend <= 0:
                self._music_shown = None
        return {"blend": blend, "up": up, "seconds": seconds, "mm": mm, "track": track, "cw": cw, "ch": ch, "at_ms": at_ms}

    def _music_art(self, mm: dict, cw: int, ch: int, track: tuple, remember: bool = False) -> tuple | None:
        """The fullscreen art of a track (np, art, key) as (name, images, durations, total
        ms), or None until it's ready. When it drops out of the cache, or another style is
        picked, what was there before stays meanwhile: that must not fade the view out."""
        _, art, key = track
        if mm.get("style") == "disc":
            clip = self._music_disc(art, cw, ch, key)
        else:
            tile = self._music_tile(art, cw, ch, "cover", key)
            clip = ([tile], [0], 0) if tile is not None else None
        if clip is None:
            last = self._music_last_art
            return last if last and last[0][0] == key and last[0][2:] == (cw, ch) else None
        named = ((key, str(mm.get("style")), cw, ch), *clip)
        if remember:
            self._music_last_art = named
        return named

    def _music_compose(self, base: Image.Image, info: dict) -> Image.Image:
        """Blend the music view over the composited scene by `info['blend']`."""
        blend = info["blend"]
        if info["at_ms"] is None:
            # How often the waveform, the marquee and the visualizer move on. The
            # crossfade has to be smooth whatever that is.
            fps = self._music_fps(info["mm"])
            self._note_anim(1000.0 / (fps if blend >= 1 else max(fps, 20.0)), 0)
        view = self._music_view(info["mm"], info["cw"], info["ch"], info["track"], info["at_ms"])
        if blend >= 1:
            return view
        return Image.blend(base.convert("RGB"), view.convert("RGB"), blend)

    def _music_view(self, mm: dict, cw: int, ch: int, track: tuple | None, at_ms) -> Image.Image:
        """The fullscreen music layer: album art cropped to the panel (or the
        spinning disc), an optional dim, an optional waveform, and the title. The engine
        draws the same in native/engine/draw/src/scene/music.rs."""
        t = (at_ms / 1000.0) if at_ms is not None else time.monotonic()
        levels, made_up = self._music_levels(mm)
        if levels is None:
            levels = synth_levels(24, t) if made_up else None
        elif at_ms is None:
            levels = self._ease_levels(levels, t)
        if mm.get("style") == "visualizer":
            img = self._visualizer(mm, cw, ch, t, levels, track)
        else:
            clip = self._music_art(mm, cw, ch, track) if track else None
            img = self._clip_frame(clip[1:], at_ms).convert("RGB") if clip else self._no_track(cw, ch)
        dim = self._music_dim(mm)
        # Either way a copy: the art itself stays as it is.
        img = ImageEnhance.Brightness(img).enhance(1.0 - dim) if dim > 0 else img.copy()

        wave, title = self._music_layout(mm, cw, ch, track)
        if wave and levels:
            self._draw_waveform(img, levels, cw, *wave)
        if title:
            font, scale, top, lines = title
            band = Image.new("RGBA", (cw, ch - top), (0, 0, 0, 150))
            img.paste(band, (0, top), band)
            for text, y, color in lines:
                self._draw_marquee(img, text, 2, y, cw - 4, font, scale, color, t)
        return img

    @staticmethod
    def _music_layout(mm: dict, cw: int, ch: int, track: tuple | None) -> tuple:
        """Where things go in the music view. The waveform: (its bottom, how tall it can
        get, colour); and below it the title: (font, scale, top, [(text, y, colour)]).
        Either is None if it isn't there."""
        font, scale, lines = get_font("5x7"), max(1, round(min(cw, ch) / 64)), []
        if mm.get("title", True):
            np = track and track[0]
            lines = [np.title or np.album or "Now playing", np.artist] if np else ["No track", "music mode preview"]
            lines = [line for line in lines if line]
        row = (font.height + 1) * scale
        bottom = ch - (len(lines) * row + 2 * scale + 1 if lines else 0)
        title = (font, scale, bottom, [
            (text, bottom + scale + 1 + i * row, color) for i, (text, color) in enumerate(zip(lines, _TITLE_COLORS))
        ]) if lines else None
        if str(mm.get("waveform", "auto") or "off") == "off" or bottom <= 0:
            return None, title
        height = max(0.05, min(0.9, float(mm.get("wave_height", 0.35) or 0.35)))
        return (bottom, max(2, int(bottom * height)), hex_rgb(str(mm.get("wave_color") or "#FFFFFF"))), title

    @staticmethod
    def _music_levels(mm: dict) -> tuple[list | None, bool]:
        """What can be heard right now, if anybody tells us, and whether to make something
        up otherwise. Both for the waveform and the visualizer."""
        wf = str(mm.get("waveform", "auto") or "off")
        if wf == "off" and mm.get("style") != "visualizer":
            return None, False
        return current_levels(), wf != "live"

    def _ease_levels(self, levels: list[float], now: float) -> list[float]:
        """The levels come in a few times a second; this moves what's shown towards them."""
        shown, at = self._heard
        if len(shown) != len(levels):
            shown = levels
        k = min(1.0, (now - at) * _EASE)
        shown = [a + (b - a) * k for a, b in zip(shown, levels)]
        shown = [b if abs(b - a) < 0.004 else a for a, b in zip(shown, levels)]
        self._heard = (shown, now)
        return shown

    @staticmethod
    def _music_dim(mm: dict) -> float:
        return max(0.0, min(0.8, float(mm.get("dim", 0.0) or 0.0)))

    @staticmethod
    def _music_fps(mm: dict) -> float:
        return max(1.0, float(mm.get("fps", 12) or 12))

    @staticmethod
    def _no_track(cw: int, ch: int) -> Image.Image:
        """Nothing playing (editor preview): a quiet gradient + a note."""
        img = Image.new("RGB", (cw, ch), (0, 0, 0))
        d = ImageDraw.Draw(img)
        for yy in range(ch):
            k = yy / max(1, ch - 1)
            d.line([(0, yy), (cw, yy)], fill=(int(20 + 30 * k), int(18 + 20 * k), int(40 + 50 * k)))
        font = get_font("5x7")
        ns = max(1, min(cw, ch) // 16)
        draw_pixel_text(img, (cw - 5 * ns) // 2, (ch - font.height * ns) // 2 - ns * 3, "♪", (220, 220, 240), ns, font)
        return img

    # --- visualizer (music-mode art style) ---
    def _art_palette(self, track: tuple | None) -> tuple[tuple, tuple]:
        """Two colours drawn from the album art (its average and its most
        saturated pixel), cached per track. Falls back to the board palette."""
        if not track:
            return ((255, 182, 46), (51, 214, 166))
        _, art, key = track
        got = self._palette_cache.get(key)
        if got is not None:
            return got
        try:
            im = Image.open(__import__("io").BytesIO(art)).convert("RGB").resize((12, 12), Image.BILINEAR)
            px = list(im.getdata())
            avg = tuple(sum(c[i] for c in px) // len(px) for i in range(3))
            def sat(c):
                mx, mn = max(c), min(c)
                return (mx - mn) / mx if mx else 0
            vivid = max(px, key=lambda c: sat(c) * (0.3 + 0.7 * max(c) / 255))
            # Keep both bright enough to read on LEDs.
            def lift(c, floor=70):
                mx = max(c)
                return c if mx >= floor else tuple(min(255, int(v * floor / max(1, mx))) for v in c)
            pal = (lift(vivid), lift(avg))
        except Exception:
            pal = ((255, 182, 46), (51, 214, 166))
        if len(self._palette_cache) > 16:
            self._palette_cache.pop(next(iter(self._palette_cache)))
        self._palette_cache[key] = pal
        return pal

    def _visualizer(self, mm, cw, ch, t, levels, track) -> Image.Image:
        """"gradient": a slow diagonal two-colour gradient in the album art's
        colours, breathing with the overall level and rippling per band.
        Rendered at low resolution and upscaled bilinearly (smooth + cheap on
        a Pi). `viz` selects the flavour; only "gradient" exists so far."""
        c1, c2 = self._art_palette(track)
        lv = levels or []
        energy = (math.fsum(lv) / len(lv)) if lv else 0.4
        rw, rh = max(2, min(32, cw)), max(2, min(32, ch))
        # Every pixel is colour(diagonal) x level(column) x wobble(row), so work out
        # those few values here and let Pillow multiply them out over the picture.
        # `ramp` holds each pixel's place on the diagonal; only its palette moves.
        ramp = self._viz_ramps.get((rw, rh))
        if ramp is None:
            ramp = self._viz_ramps[(rw, rh)] = Image.frombytes(
                "P", (rw, rh),
                bytes(int(((x / rw) * 0.7 + (y / rh) * 0.5) * 256) % 256 for y in range(rh) for x in range(rw)),
            )
        palette = []
        for i in range(256):
            # Drifts with time; a triangle wave so the blend loops smoothly
            # c1 -> c2 -> c1.
            m = 1.0 - abs(2.0 * ((i / 256 + t * 0.12) % 1.0) - 1.0)
            palette += [round(a + (b - a) * m) for a, b in zip(c1, c2)]
        ramp.putpalette(palette)
        # The column's level lifts brightness a little.
        n, base = len(lv), 0.45 + 0.4 * energy
        columns = [base + (0.25 * lv[int(x / rw * n)] if n else 0.0) for x in range(rw)]
        rows = [0.85 + 0.15 * math.sin(t * 2.0 + y * 0.3) for y in range(rh)]
        peak = max(1.0, max(columns))  # a loud moment goes past full brightness
        light = ImageChops.multiply(
            Image.frombytes("L", (rw, 1), bytes(round(255 * c / peak) for c in columns)).resize((rw, rh), Image.NEAREST),
            Image.frombytes("L", (1, rh), bytes(round(255 * r) for r in rows)).resize((rw, rh), Image.NEAREST),
        )
        small = ImageChops.multiply(ramp.convert("RGB"), Image.merge("RGB", (light,) * 3))
        if peak > 1.0:
            small = small.point([min(255, round(v * peak)) for v in range(256)] * 3)
        return small.resize((cw, ch), Image.BILINEAR)

    def _marquee_mask(self, text, font, scale) -> Image.Image:
        """The text rendered once as an L mask (cached) — the pixel font draws
        glyph by glyph, which is far too slow to repeat every frame."""
        key = (text, id(font), scale)
        m = self._marquee_cache.get(key)
        if m is None:
            tw = max(1, font.text_width(text, scale))
            m = Image.new("L", (tw, (font.height + 1) * scale), 0)
            font.draw(m, 0, 0, text, 255, scale)
            if len(self._marquee_cache) > 16:
                self._marquee_cache.pop(next(iter(self._marquee_cache)))
            self._marquee_cache[key] = m
        return m

    def _draw_marquee(self, img, text, x, y, w, font, scale, color, t) -> None:
        """Text at (x, y) within width w; scrolls left when it doesn't fit."""
        m = self._marquee_mask(text, font, scale)
        tw = m.width
        mask = Image.new("L", (max(1, w), m.height), 0)
        if tw <= w:
            mask.paste(m, (0, 0))
        else:
            gap = w // 2
            off = int((t * 20 * scale) % (tw + gap))
            mask.paste(m, (-off, 0))
            mask.paste(m, (-off + tw + gap, 0))
        colour = Image.new("RGB", mask.size, color)
        img.paste(colour, (x, y), mask)

    def _draw_waveform(self, img, levels, cw: int, bottom: int, tall: int, color) -> None:
        n = max(4, min(len(levels), cw // 2))
        # Resample the bands to n bars.
        bars = []
        for i in range(n):
            a = i * len(levels) / n
            b = (i + 1) * len(levels) / n
            lo, hi = int(a), max(int(a) + 1, int(b))
            seg = levels[lo:hi] or [0.0]
            bars.append(math.fsum(seg) / len(seg))
        layer = Image.new("RGBA", (cw, bottom), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        bw = cw / n
        for i, v in enumerate(bars):
            h = max(1, int(round(v * tall)))
            x0 = int(round(i * bw))
            x1 = max(x0, int(round((i + 1) * bw)) - 2)
            d.rectangle([x0, bottom - h, x1, bottom - 1], fill=(*color, 215))
        img.paste(layer, (0, 0), layer)

    def render_animation(self, scene: Scene, max_frames: int = 60, max_ms: int = 6000, music_preview: bool = False):
        """Render one full animation loop of the scene as a list of Frames (for a
        natively-playing animated-GIF preview). Returns a single frame if nothing
        in the scene animates."""
        return list(self._animation(scene, max_frames, max_ms, music_preview))

    async def render_animation_live(self, scene: Scene, music_preview: bool = False):
        """The same, for use while the panel is running: a preview is up to 60
        frames, so give the display loop a turn after each one. Rendering them
        in one go froze the panel for as long as the preview took. Waits for the
        map first: the editor asks once, so a preview without it would stay."""
        await self.maps_ready(scene)
        frames = []
        for frame in self._animation(scene, music_preview=music_preview):
            frames.append(frame)
            await asyncio.sleep(0)
        return frames

    async def maps_ready(self, scene: Scene) -> None:
        """Waits until the maps in the scene are rendered."""
        for w in scene.widgets:
            world = self._worlds.get((w.config or {}).get("world_id")) if self._worlds and w.type == "world" else None
            if world and not self._world_renderer.ready(world):
                await asyncio.to_thread(self._world_renderer.wait)

    async def art_ready(self, scene: Scene, music_preview: bool = False) -> None:
        """Waits for the album art, if the music view would be up with it. Not forever: on a
        Pi the spinning disc can take a while."""
        try:
            info = self._music_blend_step(scene, 0, music_preview)
        except Exception:
            return  # settings that make no sense: there won't be a music view
        if info and info["track"] and info["mm"].get("style") != "visualizer":
            if not self._music_art(info["mm"], info["cw"], info["ch"], info["track"]):
                queue = self._music_executor.submit(lambda: None)
                await asyncio.wait([asyncio.wrap_future(queue)], timeout=2.0)

    def _animation(self, scene: Scene, max_frames: int = 60, max_ms: int = 6000, music_preview: bool = False):
        self._anim_total = 0
        self._min_frame_ms = None
        first = self.render(scene, at_ms=0, music_preview=music_preview)  # probe: fills caches + animation stats
        if music_preview and (scene.music or {}).get("waveform", "auto") != "off":
            self._note_anim(100.0, 2000)  # animate the synthesized waveform in the preview
        # Read the animation stats before the first yield: the live loop shares them.
        if not self._anim_total or not self._min_frame_ms:
            yield Frame(first)
            return
        period = min(self._anim_total, max_ms)
        # honor native frame duration, but cap the frame count for a light preview
        step = max(self._min_frame_ms, 30.0, period / max_frames)
        n = max(1, min(max_frames, round(period / step)))
        step = period / n
        yield Frame(first, round(step))
        for i in range(1, n):
            yield Frame(self.render(scene, at_ms=round(i * step), music_preview=music_preview), round(step))

    def _background(self, bg, cw: int, ch: int, at_ms=None) -> Image.Image:
        if bg.type == "color":
            return Image.new("RGB", (cw, ch), hex_rgb(bg.color))
        if bg.type == "media" and bg.media_id:
            opts = RenderOptions(cw, ch, fit=bg.fit)
            clip = self._media_clip(bg.media_id, opts, (bg.media_id, cw, ch, bg.fit, "bg"))
            if clip:
                return self._clip_frame(clip, at_ms).copy()
        return Image.new("RGB", (cw, ch), (0, 0, 0))

    def _draw_image(self, base: Image.Image, widget, at_ms=None) -> None:
        clip = self._image_clip(widget)
        if clip:
            base.paste(self._clip_frame(clip, at_ms), (int(widget.x), int(widget.y)))

    def _image_clip(self, widget) -> tuple | None:
        """An image widget's picture or animation, ready to paste (see _media_clip)."""
        cfg = widget.config
        mid = cfg.get("media_id")
        w = int(cfg.get("w") or 0)
        h = int(cfg.get("h") or 0)
        if not mid or w <= 0 or h <= 0:
            return None
        fit = cfg.get("fit", "cover")
        if fit in ("center", "integer"):
            # Viewport mode: the box is a fixed window into the image at a locked
            # pixel scale. off_x/off_y pan the image inside the box (a window into
            # the zoom-scaled source); resizing the box just crops the view.
            zoom = 1 if fit == "center" else max(1, int(cfg.get("zoom", 1)))
            off_x, off_y = int(cfg.get("off_x", 0)), int(cfg.get("off_y", 0))
            opts = RenderOptions(
                target_width=w,
                target_height=h,
                window=(-off_x, -off_y, w, h),
                zoom=zoom,
                nearest=True,
                brightness=float(cfg.get("brightness", 1.0)),
                contrast=float(cfg.get("contrast", 1.0)),
                saturation=float(cfg.get("saturation", 1.0)),
            )
        else:
            opts = RenderSettings(
                fit=fit,
                crop=cfg.get("crop"),
                brightness=float(cfg.get("brightness", 1.0)),
                contrast=float(cfg.get("contrast", 1.0)),
                saturation=float(cfg.get("saturation", 1.0)),
                nearest=bool(cfg.get("nearest", False)),
                window=cfg.get("window"),
            ).to_options(w, h)
        return self._media_clip(mid, opts, (mid, w, h, _opts_key(cfg)))

    def _draw_music(self, base: Image.Image, widget, at_ms=None) -> None:
        """Current track's album art as a placeable, resizable tile — either a
        static square or a spinning disc. Text lives in its own widget."""
        cfg = widget.config
        w = int(cfg.get("w") or 0)
        h = int(cfg.get("h") or 0)
        if w <= 0 or h <= 0:
            return
        x, y = int(widget.x), int(widget.y)
        clip = self._music_clip(widget)
        if clip:
            images, durations, mask = clip
            base.paste(self._clip_frame((images, durations, sum(durations) or 100), at_ms), (x, y), mask)
            return

        # Player preview: a note on a dark tile (or dark disc) when idle, so the
        # widget stays visible and its layout is previewable.
        tile = Image.new("RGB", (w, h), (24, 24, 30))
        base.paste(tile, (x, y), self._disc_paste_mask(w, h) if cfg.get("disc") else None)
        font = widget_font(widget)
        nscale = max(1, min(w, h) // 12)
        nw, nh = 5 * nscale, font.height * nscale
        draw_pixel_text(base, x + (w - nw) // 2, y + (h - nh) // 2, "♪", (96, 96, 120), nscale, font)

    def _music_clip(self, widget) -> tuple | None:
        """The current track's art for a music widget: (images, durations, mask or None).
        None while nothing plays or it isn't ready."""
        cfg = widget.config
        w, h = int(cfg.get("w") or 0), int(cfg.get("h") or 0)
        np = self._music.now_playing() if self._music else None
        art = self._music.art_bytes() if self._music else None
        if w <= 0 or h <= 0 or not art or not (np and np.playing):
            return None
        if cfg.get("disc"):
            disc = self._music_disc(art, w, h, np.track_key)
            return (*disc[:2], self._disc_paste_mask(w, h)) if disc else None
        tile = self._music_tile(art, w, h, cfg.get("fit", "cover"), np.track_key)
        return ([tile], [0], None) if tile is not None else None

    def _draw_nowplaying(self, base: Image.Image, widget, cw=None, ch=None) -> None:
        """Current track as boxed text — title first, artist below (each wraps)."""
        font = widget_font(widget)
        scale = scale_for(widget.size, font)
        text = self._nowplaying_text(widget)
        w, h = box_for(widget, cw, ch)
        draw_boxed_text(base, int(widget.x), int(widget.y), w, h, text,
                        hex_rgb(widget.color), font, scale, widget.align)

    def _nowplaying_text(self, widget) -> str:
        np = self._music.now_playing() if self._music else None
        if not (np and np.playing):
            return "No track"
        artist = np.artist if widget.config.get("show_artist", True) else None
        return "\n".join([np.title or np.album or "—", *([artist] if artist else [])])

    # --- sprites (the assistant) ---
    def _note_anim(self, frame_ms: float, total_ms: float) -> None:
        """Register an animation so the tick rate + preview loop cover it."""
        self._min_frame_ms = frame_ms if self._min_frame_ms is None else min(self._min_frame_ms, frame_ms)
        self._anim_total = max(self._anim_total, int(total_ms))

    @staticmethod
    def _value_matches(params: dict, values: dict) -> bool:
        name = str(params.get("name") or "")
        if not name or name not in values:
            return False
        v = values.get(name)
        target = params.get("value")
        op = str(params.get("op") or "==")
        try:
            a, b = float(v), float(target)
        except (TypeError, ValueError):
            a, b = str(v), str(target)
            if op not in ("==", "!="):
                return False
        return {
            "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b,
            "==": a == b, "!=": a != b,
        }.get(op, False)

    @staticmethod
    def _time_matches(params: dict) -> bool:
        def hm(s, default):
            try:
                h, m = str(s or default).split(":")
                return int(h) * 60 + int(m)
            except (ValueError, AttributeError):
                return None
        start, end = hm(params.get("from"), "22:00"), hm(params.get("to"), "07:00")
        if start is None or end is None:
            return False
        t = time.localtime()
        cur = t.tm_hour * 60 + t.tm_min
        if start <= end:
            return start <= cur < end
        return cur >= start or cur < end  # window wraps past midnight

    def _sprite_intent(self, sp, cfg: dict, state: _SpriteState, now: float, preview: bool):
        """Decide what the sprite should be doing this tick: (clip name, bubble
        text, event). Walks the sprite's trigger list in priority order; the
        first event that is happening wins. An explicit `say` is always honoured
        even if the sprite has no say trigger (the API asked for it). Bubble
        options only decide whether TEXT is shown — never whether the event's
        animation fires."""
        bub = self._bubble_cfg(cfg)
        idle = self._widget_idle(sp, cfg)
        bubbles = bool(bub.get("enabled", True))

        if preview:
            # The editor: idle clip + the sample bubble so it can be positioned.
            return idle, (str(bub.get("sample") or "") if bubbles else ""), None

        # Priority is by event kind (say > notification > track > music > value
        # > time); among triggers of the same kind, the sprite's list order wins.
        rank = {"say": 0, "notification": 1, "track": 2, "music": 3, "value": 4, "time": 5}
        triggers = sorted(self._widget_triggers(sp, cfg), key=lambda t: rank.get(t.event, 9))
        by_event = {}
        for t in triggers:
            by_event.setdefault(t.event, t)

        say_clip = ""
        if state.say_until > now:
            say_t = by_event.get("say")
            say_clip = state.say_clip or (say_t.clip if say_t else "") or (by_event.get("notification").clip if by_event.get("notification") else "") or idle

        np = self._music.now_playing() if self._music else None
        playing = bool(np and np.playing)
        cur = self._notifications.current() if self._notifications else None
        music_clip = next((t.clip for t in triggers if t.event == "music" and t.clip), "")

        for t in triggers:
            ev = t.event
            if ev == "say":
                if say_clip:
                    return say_clip, (state.say_text if bubbles else ""), "say"
            elif ev == "notification":
                if cur is not None:
                    parts = [p for p in (cur.title, cur.message) if p]
                    text = "\n".join(parts) if parts else cur.source
                    show = bubbles and bub.get("notifications", True)
                    return (t.clip or idle), (text if show else ""), "notification"
            elif ev == "track":
                secs = float((t.params or {}).get("seconds", bub.get("track_seconds", 6.0)) or 6.0)
                if playing and now - self._track_changed_at < secs:
                    text = f"♪ {np.title or np.album or 'Now playing'}"
                    if np.artist:
                        text += f"\n{np.artist}"
                    show = bubbles and bub.get("track", True)
                    return (t.clip or music_clip or idle), (text if show else ""), "track"
            elif ev == "music":
                if playing and t.clip:
                    return t.clip, "", "music"
            elif ev == "value":
                if t.clip and self._value_matches(t.params or {}, self._values):
                    return t.clip, "", "value"
            elif ev == "time":
                if t.clip and self._time_matches(t.params or {}):
                    return t.clip, "", "time"
        if say_clip:  # no say trigger listed, but the API asked — still speak
            return say_clip, (state.say_text if bubbles else ""), "say"
        return idle, "", None

    def _clip_after_talking(self, sp, cfg: dict) -> str:
        """What a sprite does once it has said everything and the bubble is still up."""
        np = self._music.now_playing() if self._music else None
        music_clip = next((t.clip for t in self._widget_triggers(sp, cfg) if t.event == "music" and t.clip), "")
        return music_clip if (np and np.playing and music_clip) else self._widget_idle(sp, cfg)

    # --- worlds: a tilemap that sprite widgets live on as NPCs ---
    @staticmethod
    def _npc_links(scene: Scene) -> dict:
        """Sprite widget id → the world widget it lives on. A sprite whose
        `config.world` names no world widget in this scene is a normal sprite."""
        worlds = {w.id: w for w in scene.widgets if w.type == "world"}
        return {
            w.id: worlds[(w.config or {}).get("world")]
            for w in scene.widgets
            if w.type == "sprite" and (w.config or {}).get("world") in worlds
        }

    @staticmethod
    def _world_star(scene: Scene, world_widget) -> str | None:
        """The NPC the camera follows and who talks: config.star, else the first NPC."""
        npcs = [w.id for w in scene.widgets
                if w.type == "sprite" and not w.hidden and (w.config or {}).get("world") == world_widget.id]
        star = (world_widget.config or {}).get("star")
        return star if star in npcs else (npcs[0] if npcs else None)

    def _world_live(self, world_widget) -> bool:
        """The world widget is shown and its world still exists (else its NPCs are invisible)."""
        return bool(not world_widget.hidden and self._worlds
                    and self._worlds.get((world_widget.config or {}).get("world_id")))

    def _npc_talks(self, npc_id: str, star: str | None, now: float) -> bool:
        """The star talks; another NPC only while a say aimed at it by id is active."""
        st = self._sprite_states.get(npc_id)
        return npc_id == star or bool(st and st.say_widget and st.say_until > now)

    def _walk_clip(self, sp, npc, grid: Grid) -> str | None:
        if not npc.moving:
            return None
        names = [] if grid.view == "side" else [{"left": "walk_side", "right": "walk_side"}.get(npc.facing, f"walk_{npc.facing}")]
        return next((n for n in names + ["walk"] if n in sp.clips), None)

    def _draw_world(self, base: Image.Image, widget, npcs: list, at_ms=None) -> None:
        """Map layers below → NPCs (top-down: sorted by foot y) → layers above →
        weather and light → speech bubbles, through a camera that follows the star."""
        cfg = widget.config or {}
        world = self._worlds.get(cfg.get("world_id")) if self._worlds else None
        if world is None or self._world_renderer is None:
            return
        layers = self._world_renderer.ready(world)  # big maps render on a worker, never on the loop
        if layers is None:
            self._note_anim(100.0, 0)  # check back soon
            return
        cw, ch = base.size
        vw, vh = max(1, int(cfg.get("w") or cw)), max(1, int(cfg.get("h") or ch))
        npcs = [n for n in npcs if not n.hidden]
        preview = at_ms is not None
        now = time.monotonic()
        key = (world.id, world.version, tuple((n.id, str((n.config or {}).get("spawn") or "")) for n in npcs))
        hour = amb_mod.world_hour(cfg, now)
        amb = amb_mod.ambience(cfg, hour, getattr(self._settings, "weather_lat", 0.0) or 0.0,
                               getattr(self._settings, "weather_lon", 0.0) or 0.0, (self._weather or {}).get("code"))
        st = None if preview else self._world_states.get(widget.id)
        if st is None or st["key"] != key:
            grid = Grid(world.data)
            st = {"key": key, "grid": grid, "camera": Camera(), "last": now, "rng": random.Random(), "npcs": {}}
            for n in npcs:
                ncfg = n.config or {}
                st["npcs"][n.id] = place_npc(grid, world.data, str(ncfg.get("spawn") or ""), ncfg.get("brain"),
                                             hour, list(st["npcs"].values()))
            if not preview:
                self._world_states[widget.id] = st
        grid = st["grid"]
        dt = 0.0 if preview else now - st["last"]
        if st.get("still"):
            # Nothing moved, so the last frame may be a while ago. Whoever starts to move
            # now does so with a step, not with a jump.
            dt = min(dt, 1 / 60)
        st["last"], st["hour"], st["amb"] = now, hour, amb

        sprites = {n.id: self._sprites.get((n.config or {}).get("sprite_id")) if self._sprites else None for n in npcs}
        star = self._world_star(Scene(widgets=npcs), widget)  # npcs are this world's visible NPCs
        moving = False
        speaking, at_stop = set(), {}
        if not preview:
            bodies = list(st["npcs"].values())
            for n in npcs:
                ncfg, sp, body = n.config or {}, sprites[n.id], st["npcs"][n.id]
                event = None
                if sp is not None:
                    state = self._sprite_state(n.id)
                    event = self._sprite_intent(sp, ncfg, state, now, False)[2]
                    if self._npc_talks(n.id, star, now) and (event in ("say", "notification", "track") or state.bubble_text):
                        speaking.add(n.id)
                at_stop[n.id] = step_life(body, grid, world.data, ncfg.get("brain"), hour, dt, now, st["rng"],
                                          event in ("say", "notification", "track", "music"), bodies)
                moving = moving or body.moving or body.vy != 0
        # Indoors = not drawn, unless it has something to say: then it steps out to say it.
        npcs = [n for n in npcs if n.id in speaking or not st["npcs"][n.id].inside]

        def box_of(n):
            sp = sprites[n.id]
            scale = max(1, min(16, int((n.config or {}).get("scale", 1) or 1)))
            bw, bh = sp.box if sp else (16, 16)
            return bw * scale, bh * scale

        shots = [world.data["shots"][k] for k in sorted(world.data.get("shots") or {})]
        smoothing = float(cfg.get("smoothing", 0.15) or 0.15)
        out_and_about = any(n.id == star for n in npcs)
        touring = shots and star not in speaking and (str(cfg.get("camera") or "star") == "tour" or (star and not out_and_about))
        if touring:  # nobody to follow (or asked to): drift around the map's camera shots
            # ...and to whoever is up and about, so a night watch gets seen.
            stops = shots + [(b.x, b.y - 6) for b in st["npcs"].values() if not b.inside]
            focus = tuple(random.Random(int(now / _TOUR_SECONDS)).choice(stops))
            smoothing = min(smoothing, 0.05)
        elif star in st["npcs"]:
            body = st["npcs"][star]
            focus = (body.x, body.y - (box_of(next(n for n in npcs if n.id == star))[1] / 2 if out_and_about else 0))
        elif shots:
            focus = tuple(next(iter(world.data["shots"].values())))
        else:
            focus = (vw / 2, vh / 2)
        cx, cy = step_camera(st["camera"], focus, vw, vh, grid, dt, smoothing)
        st["still"] = not moving and st["camera"].rests and dt > 0  # the first frame can't tell
        if not preview and not st["still"]:
            self._note_anim(33.0, 0)  # smooth motion while anything (or the camera) moves
        if amb:
            falling = amb_mod.weather_frame_ms(amb)
            if falling or cfg.get("clock") == "fast":
                self._note_anim(falling or 100.0, 0)

        below, above = layers
        view = crop_view(below, cx, cy, vw, vh, grid.wrap_x, grid.wrap_y)
        lights = amb_mod.visible_lights(world.data, amb, cx, cy, vw, vh, grid) if amb else []
        if lights:
            amb_mod.draw_panes(view, lights, amb)
        order = sorted(npcs, key=lambda n: st["npcs"][n.id].y) if grid.view != "side" else npcs
        bubbles = []
        for n in order:
            body = st["npcs"][n.id]
            bw, bh = box_of(n)
            # Screen position of the box top-left; on looping axes pick the copy nearest the view.
            rx, ry = body.x - cx, body.y - cy
            if grid.wrap_x:
                rx = (rx + bw) % grid.w_px - bw
            if grid.wrap_y:
                ry = (ry + bh) % grid.h_px - bh
            sp = sprites[n.id]
            talks = self._npc_talks(n.id, star, now)
            later = self._draw_sprite(view, n, at_ms, npc={
                "pos": (round(rx - bw / 2), round(ry - bh)),
                "flip": body.facing == "left",
                "walk_clip": self._walk_clip(sp, body, grid) if sp else None,
                "talks": talks,
                "stop_clip": at_stop[n.id].clip if at_stop.get(n.id) else "",
            })
            if later:
                bubbles.append(later)
            if n.id == star and amb and amb.dark > 0:  # the star carries a lantern, so you can always find it
                lights.append({"x": rx, "y": ry - bh / 2, "w": 0, "h": 0, "radius": 20, "rgb": (255, 214, 150)})
        view.alpha_composite(crop_view(above, cx, cy, vw, vh, grid.wrap_x, grid.wrap_y))
        if amb:
            t = at_ms / 1000.0 if preview else now
            amb_mod.draw_weather(view, amb, t, cx, cy)
            view = amb_mod.shade(view, lights, amb, t)
        vx, vy = int(widget.x), int(widget.y)
        base.paste(view, (vx, vy), view)
        for draw in bubbles:
            draw(base, vx, vy)

    def _draw_sprite(self, base: Image.Image, widget, at_ms=None, music_up: bool = False, npc: dict | None = None):
        """A sprite-sheet character: plays the clip its situation calls for,
        integer-scaled and alpha-pasted, with an optional speech bubble — and,
        optionally, leaves the panel when idle and returns for events.
        `music_up`: drawing on top of the music view (presence.music != "hide").
        `npc`: drawn by a world — {"pos": (x, y) box top-left on `base`, "flip",
        "walk_clip", "stop_clip", "talks"}. Presence is skipped, and instead of drawing the
        bubble this returns `draw(dst, ox, oy)` so the world can put it above
        its foreground layer, on the panel. Otherwise returns None."""
        cfg = widget.config or {}
        sp = self._sprites.get(cfg.get("sprite_id")) if self._sprites else None
        x, y = (int(npc["pos"][0]), int(npc["pos"][1])) if npc else (int(widget.x), int(widget.y))
        scale = max(1, min(16, int(cfg.get("scale", 1) or 1)))
        if sp is None:
            self._draw_missing_sprite(base, widget, x, y)
            return
        flip = bool(cfg.get("flip")) ^ bool(npc and npc.get("flip"))
        frames = self._sprite_renderer.frames(sp, scale, flip)
        if not frames:
            return

        preview = at_ms is not None
        now = time.monotonic()
        # Previews (editor / thumbnails) must not disturb the live clip timing.
        state = _SpriteState() if preview else self._sprite_state(widget.id)
        clip_name, bubble_text, event = self._sprite_intent(sp, cfg, state, now, preview)
        if npc and not npc.get("talks"):
            bubble_text = ""  # only the world's star (or a say aimed at this NPC) talks
        bub = self._bubble_cfg(cfg)
        cw, ch = base.size
        bw, bh = sp.box
        bw, bh = bw * scale, bh * scale

        # --- presence: leave when idle, come back for events ---
        pres = self._presence_cfg(cfg)
        wake = set(pres.get("wake_on") or [])
        active = bool(bubble_text) or bool(state.pending_text) or (event is not None and event in wake)
        # On the music layer in "events" mode the sprite behaves as
        # leave-when-idle / return-for-events regardless of its normal setting:
        # a permanently-on-screen sprite hides behind the music view and pops
        # over it for a notification, then goes away again.
        forced = bool(music_up and str(pres.get("music", "events")) == "events")
        eff_mode = "on_events" if forced else str(pres.get("mode"))
        if npc:
            forced = False  # NPCs never ride over the music view; the camera decides visibility
        if not preview and not npc and forced != state.music_forced:
            state.music_forced = forced
            if forced:
                if state.phase_started == 0.0:
                    state.phase, state.phase_started = "in", now
                state.last_event_at = 0.0  # nothing pending → leave right away (animated)
            elif str(pres.get("mode")) != "on_events" and state.phase in ("out", "leaving"):
                state.phase, state.phase_started = "entering", now  # music over: come back to the scene
        if npc:
            state.phase = "in"
        elif not preview and eff_mode == "on_events":
            idle_s = max(0.0, float(pres.get("idle_seconds", 10) or 0))
            exit_s = max(0.05, float(pres.get("exit_seconds", 1.0) or 0.05))
            enter_s = max(0.05, float(pres.get("enter_seconds", 1.0) or 0.05))
            if state.phase_started == 0.0:
                state.phase, state.phase_started, state.last_event_at = "in", now, now
            if active:
                state.last_event_at = now
            ph = state.phase
            if ph == "in" and not active and now - state.last_event_at >= idle_s:
                ph, state.phase_started = "leaving", now
                log.info("sprite %s leaving (%s)", widget.id[:8], pres.get("direction"))
            if ph == "leaving":
                p = min(1.0, (now - state.phase_started) / exit_s)
                if active:  # called back mid-exit: turn around from where it is
                    ph, state.phase_started = "entering", now - (1.0 - p) * enter_s
                elif p >= 1.0:
                    ph, state.phase_started = "out", now
            if ph == "out" and active:
                ph, state.phase_started = "entering", now
                log.info("sprite %s returning for %s", widget.id[:8], event or "bubble")
            if ph == "entering" and (now - state.phase_started) / enter_s >= 1.0:
                ph, state.phase_started = "in", now
            state.phase = ph
        else:
            # Normal always-on-screen sprite: visible — but let a return
            # animation (coming back after the music view) finish first.
            enter_s = max(0.05, float(pres.get("enter_seconds", 1.0) or 0.05))
            if not (state.phase == "entering" and (now - state.phase_started) / enter_s < 1.0):
                state.phase = "in"

        ph = state.phase
        off = 0
        if ph == "out":
            return  # fully off the panel: nothing to draw (bubble included)
        if ph in ("leaving", "entering"):
            direction = str(pres.get("direction", "left"))
            dist = {"left": x + bw, "right": cw - x, "up": y + bh, "down": ch - y}.get(direction, x + bw)
            secs = max(0.05, float(pres.get("exit_seconds" if ph == "leaving" else "enter_seconds", 1.0) or 0.05))
            p = min(1.0, (now - state.phase_started) / secs)
            off = round(dist * (p if ph == "leaving" else 1.0 - p))
            self._note_anim(33.0, 0)  # smooth motion
            travel_clip = pres.get("exit_clip" if ph == "leaving" else "enter_clip") or ""
            if travel_clip:
                clip_name = travel_clip
        ddx, ddy = {"left": (-off, 0), "right": (off, 0), "up": (0, -off), "down": (0, off)}.get(
            str(pres.get("direction", "left")), (-off, 0)
        )
        settled = ph == "in"

        # --- typewriter: text reveals at `cps`; for dialogue (say/notification)
        # the talking animation plays only while characters are arriving, then
        # the sprite returns to music/idle while the bubble lingers `hold` s.
        # Event emotes (a new track etc.) keep their animation for their window.
        cps = max(2.0, float(bub.get("cps", 18) or 18))
        hold = max(0.0, float(bub.get("hold", 1.5) or 0))
        reveal = None
        if not preview:
            if not settled:
                if bubble_text:
                    state.pending_text = bubble_text  # start typing once it's in
                bubble_text = ""
            else:
                if not bubble_text and state.pending_text:
                    bubble_text = state.pending_text
                state.pending_text = ""
                if bubble_text:
                    if bubble_text != state.bubble_text:
                        state.bubble_text = bubble_text
                        state.bubble_started = now
                elif state.bubble_text:
                    done_at = state.bubble_started + visible_chars(state.bubble_text) / cps + hold
                    if now < done_at:
                        bubble_text = state.bubble_text  # source gone; let it finish + linger
                    else:
                        state.bubble_text = ""
                if bubble_text:
                    reveal = int((now - state.bubble_started) * cps)
                    if reveal < visible_chars(bubble_text):
                        self._note_anim(1000.0 / cps, 0)  # tick per character
                    elif event in (None, "say", "notification"):
                        clip_name = self._clip_after_talking(sp, cfg)

        if npc and npc.get("walk_clip") and event in (None, "value", "time"):
            clip_name = npc["walk_clip"]
        elif npc and npc.get("stop_clip") and event is None:
            clip_name = npc["stop_clip"]
        clip_name, clip = sp.clip_or_fallback(clip_name)
        if clip_name != state.clip:
            if not preview:
                # NPCs change clip every few seconds, day and night: keep that out of the journal.
                log.log(logging.DEBUG if npc else logging.INFO,
                        "sprite %s: %s -> %s (%s)", widget.id[:8], state.clip or "-", clip_name, event or "idle")
            state.clip = clip_name
            state.clip_started = now  # a new clip starts from its first frame

        if clip.flip:
            frames = self._sprite_renderer.frames(sp, scale, not flip) or frames
        n = len(clip.frames)
        i = clip.index_at(at_ms if preview else (now - state.clip_started) * 1000.0)
        if n > 1:
            self._note_anim(clip.min_frame_ms, clip.period_ms)
        idx = clip.frames[i] if n else 0
        im = frames[max(0, min(len(frames) - 1, idx))]
        # Frames can differ in size (several regions); place this one inside the
        # widget box (largest frame × scale) by the sprite's anchor.
        ox, oy = anchor_offset(sp.anchor, bw, bh, im.width, im.height)
        px, py = x + ddx, y + ddy
        base.paste(im, (px + ox, py + oy), im)

        if bubble_text and settled:
            font = get_font(bub.get("font")) if bub.get("font") else widget_font(widget)
            bscale = max(1, int(bub.get("scale", 1) or 1))
            side = str(bub.get("side", "auto"))
            box = None
            b = bub.get("box")
            if side == "custom" and isinstance(b, dict):
                box = (px + int(b.get("dx", 0)), py + int(b.get("dy", 0)),
                       max(4, int(b.get("w", 24))), max(4, int(b.get("h", 12))))

            def draw(dst, ox: int = 0, oy: int = 0) -> None:
                draw_bubble(
                    dst, bubble_text, (px + ox, py + oy, bw, bh),
                    font=font, scale=bscale, side=side,
                    style=str(bub.get("style", "light")),
                    box=(box[0] + ox, box[1] + oy, box[2], box[3]) if box else None, reveal=reveal,
                    radius=int(bub.get("radius", 2) or 0),
                    tail=str(bub.get("tail", "auto") or "auto"),
                    tail_at=(None if bub.get("tail_at") is None else max(0.0, min(1.0, float(bub["tail_at"])))),
                )

            if not preview:
                self._note_anim(250.0, 0)  # keep ticking so expiry stays responsive
            if npc:
                return draw
            draw(base)
        return None

    @staticmethod
    def _draw_missing_sprite(base: Image.Image, widget, x: int, y: int) -> None:
        """Placeholder tile so an unassigned sprite widget is still visible."""
        cfg = widget.config or {}
        w, h = int(cfg.get("w") or 16), int(cfg.get("h") or 16)
        base.paste(Image.new("RGB", (w, h), (24, 24, 30)), (x, y))
        font = widget_font(widget)
        draw_pixel_text(base, x + max(0, (w - 5) // 2), y + max(0, (h - font.height) // 2), "?", (96, 96, 120), 1, font)

    def _submit_music_render(self, key, fn) -> None:
        """Rasterise album art in the background so the composite loop never
        blocks on it. `fn()` returns the cached value; stored under `key` when
        done. No-op if this key is already being rendered."""
        with self._music_lock:
            if key in self._music_pending or key in self._music_cache:
                return
            self._music_pending.add(key)

        def job():
            try:
                value = fn()
            except Exception:
                log.debug("album-art render failed", exc_info=True)
                value = None
            with self._music_lock:
                self._music_pending.discard(key)
                if value is not None:
                    self._bound_music_cache()
                    self._music_cache[key] = value

        self._music_executor.submit(job)

    def _music_tile(self, art: bytes, w: int, h: int, fit: str, track_key):
        """Album-art as a static w×h tile. Rendered off-loop; returns None (draw
        the placeholder) until it's ready."""
        key = (track_key, w, h, fit)
        with self._music_lock:
            tile = self._music_cache.get(key)
            if tile is not None:
                self._music_cache[key] = self._music_cache.pop(key)  # LRU touch
        if tile is None:
            self._submit_music_render(
                key, lambda: self._render_tile(art, w, h, fit)
            )
            return None
        return tile

    def _render_tile(self, art: bytes, w: int, h: int, fit: str):
        frames = render_to_frames(art, RenderOptions(w, h, fit=fit))
        return frames[0].image if frames else None

    def _render_disc(self, art: bytes, w: int, h: int):
        spin = SpinOptions(
            frames=self._settings.music_spin_frames,
            revolution_seconds=self._settings.music_spin_seconds,
        )
        frames = render_disc_frames(art, RenderOptions(w, h, fit="cover"), spin)
        if not frames:
            return None
        images = [f.image for f in frames]
        durations = [f.duration_ms for f in frames]
        return (images, durations, sum(durations) or 100)

    def _music_disc(self, art: bytes, w: int, h: int, track_key) -> tuple | None:
        """The album art as a spinning disc (see _media_clip). Rendered off-loop;
        returns None (draw the placeholder) until it's ready."""
        key = (track_key, w, h, "disc")
        with self._music_lock:
            cached = self._music_cache.get(key)
            if cached is not None:
                self._music_cache[key] = self._music_cache.pop(key)  # LRU touch
        if cached is None:
            self._submit_music_render(key, lambda: self._render_disc(art, w, h))
        return cached

    def _disc_paste_mask(self, w: int, h: int) -> Image.Image:
        """Circular alpha mask (with a centre spindle hole) so a disc widget
        shows only its circle over the scene, not the black surround."""
        key = (w, h)
        mask = self._mask_cache.get(key)
        if mask is None:
            mask = Image.new("L", (w, h), 0)
            d = ImageDraw.Draw(mask)
            diameter = min(w, h)
            ox, oy = (w - diameter) // 2, (h - diameter) // 2
            d.ellipse([ox, oy, ox + diameter - 1, oy + diameter - 1], fill=255)
            r = (diameter / 2) * 0.12
            cx, cy = w / 2, h / 2
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=0)
            if len(self._mask_cache) > 8:
                self._mask_cache.pop(next(iter(self._mask_cache)))
            self._mask_cache[key] = mask
        return mask

    def _bound_music_cache(self) -> None:
        # 24 entries: the fullscreen tile, a disc, a few widget tiles and the
        # editor's preview sizes all fit without evicting each other.
        if len(self._music_cache) > 24:
            self._music_cache.pop(next(iter(self._music_cache)))

    def _source_frames(self, media_id: str, max_side):
        """Decoded (and downscaled) source frames for a media item, cached per
        (media_id, max_side) so editing never re-decodes the original — the
        expensive step happens once, then re-renders are cheap."""
        ck = (media_id, max_side)
        cached = self._source_cache.get(ck)
        if cached is None:
            item = self._library.get(media_id)
            if not item:
                return None
            try:
                frames = decode_source(item.original_path, max_side)
            except Exception:
                log.exception("scene media decode failed")
                return None
            cached = ([im for im, _ in frames], [d for _, d in frames])
            if len(self._source_cache) > 6:  # decoded frames are bigger — bound tighter
                self._source_cache.pop(next(iter(self._source_cache)))
            self._source_cache[ck] = cached
        return cached

    def _media_clip(self, media_id: str, opts: RenderOptions, key: tuple) -> tuple | None:
        """A media item rendered with `opts`: (images, durations in ms, how long it all
        takes), or None if it's gone. Cached; shared by bg + image widgets."""
        cached = self._media_cache.get(key)
        if cached is None:
            # Viewport (window) modes need native pixels; fit modes only ever
            # shrink to the tile, so a working-size cap keeps decode/render cheap.
            max_side = None if opts.window is not None else 512
            src = self._source_frames(media_id, max_side)
            if not src or not src[0]:
                return None
            src_images, durations = src
            try:
                images = [process_frame(im, opts) for im in src_images]
            except Exception:
                log.exception("scene media render failed")
                return None
            cached = (images, durations, sum(durations) or 100)
            if len(self._media_cache) > 16:  # bound the cache
                self._media_cache.pop(next(iter(self._media_cache)))
            self._media_cache[key] = cached
        return cached

    def _clip_frame(self, clip: tuple, at_ms=None) -> Image.Image:
        """The picture of an animation that's due by wall-clock, or at `at_ms`."""
        images, durations, total = clip
        if len(images) <= 1:
            return images[0]
        # It moves — let the compositor tick fast enough for it.
        self._note_anim(min((d for d in durations if d and d > 0), default=100), total)
        t = (at_ms if at_ms is not None else time.monotonic() * 1000) % total
        acc = 0
        for i, d in enumerate(durations):
            acc += d
            if t < acc:
                return images[i]
        return images[-1]
