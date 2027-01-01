"""Playback engine.

A single background thread continuously renders the "effective" content to the
matrix. There are two content sources with a fixed priority:

    music override  >  manual selection

When the music poller pushes album art it takes over the panel; when music stops
the panel reverts to whatever was last shown manually (or blank). Content swaps
are thread-safe and wake the render loop immediately rather than waiting out the
current frame's duration.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass

from PIL import Image

# While a notification overlay is up we re-composite at this rate so it animates
# smoothly over whatever's underneath.
_OVERLAY_TICK = 1.0 / 30.0
_WATCH_TICK = 1.0 / 60.0  # how often a viewer looks for a new picture

from ..config import settings
from ..imaging import Frame
from ..matrix import MatrixDisplay

log = logging.getLogger(__name__)


@dataclass
class NowShowing:
    source: str          # "manual" | "music" | "idle"
    label: str           # human label (filename / track)
    media_id: str | None
    frame_count: int
    animated: bool


class Player:
    def __init__(self, matrix: MatrixDisplay) -> None:
        self._matrix = matrix
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()

        self._manual: list[Frame] = []
        self._manual_meta = ("idle", "Nothing playing", None)
        self._music: list[Frame] | None = None
        self._music_meta = ("music", "", None)
        # Live screen-mirror frame (highest content priority below sleep). Each
        # streamed frame replaces the previous one in place.
        self._live: Image.Image | None = None
        # The custom scene: a composited frame, or a plan for the engine to play
        # (scene/plan.py). Below live, above music.
        self._scene = None
        # When music mode is on, the panel is dedicated to album art: the manual
        # image is suppressed entirely (blank between tracks), not used as a
        # fallback. Turning it off returns control to the manual selection.
        self._music_mode = False
        # Highest-priority state: when asleep the panel is blanked regardless of
        # music/manual content (used by e.g. WLED power sync). Waking restores
        # whatever was showing.
        self._asleep = False
        # Panel-identify test pattern (above everything) — used while configuring
        # a multi-panel layout so you can see which physical panel is which.
        self._identify = False
        # Notification overlay (RGBA, panel-sized). Composited on top of whatever
        # content is showing; the NotificationManager pushes/clears it. Above all
        # content, below sleep/identify.
        self._overlay: Image.Image | None = None
        # What's on the panel, unless the display does that by itself. None: nothing.
        self._picture: Image.Image | None = None

        self._gen = 0
        self._thread = threading.Thread(target=self._run, name="player", daemon=True)

    # --- lifecycle ---
    def start(self) -> None:
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=2)
        self._matrix.close()

    # --- content control ---
    def play(self, frames: list[Frame], label: str, media_id: str | None = None) -> None:
        with self._lock:
            self._manual = frames
            self._manual_meta = ("manual", label, media_id)
            self._gen += 1
        self._wake.set()
        log.info("play manual: %s (%d frames)", label, len(frames))

    def stop(self) -> None:
        """Clear the manual selection (and music) -> blank panel."""
        with self._lock:
            self._manual = []
            self._manual_meta = ("idle", "Nothing playing", None)
            self._music = None
            self._gen += 1
        self._wake.set()

    def enter_music_mode(self) -> None:
        """Dedicate the panel to album art. Immediately hides the custom image;
        shows blank until a track's artwork arrives."""
        with self._lock:
            self._music_mode = True
            self._music = None
            self._music_meta = ("music", "Waiting for playback…", None)
            self._gen += 1
        self._wake.set()
        log.info("music mode ON")

    def exit_music_mode(self) -> None:
        """Leave music mode and return control to the manual selection."""
        with self._lock:
            self._music_mode = False
            self._music = None
            self._gen += 1
        self._wake.set()
        log.info("music mode OFF")

    def set_music(self, frames: list[Frame], label: str) -> None:
        with self._lock:
            self._music = frames
            self._music_meta = ("music", label, None)
            self._gen += 1
        self._wake.set()
        log.info("play music: %s (%d frames)", label, len(frames))

    def clear_music(self) -> None:
        """Clear current artwork. Stays in music mode (blank), so the custom
        image is not revealed between tracks."""
        with self._lock:
            if self._music is None:
                return
            self._music = None
            self._gen += 1
        self._wake.set()

    def sleep(self) -> None:
        """Blank the panel (power-save), keeping current content to restore on
        wake. Highest priority — overrides music and manual."""
        with self._lock:
            if self._asleep:
                return
            self._asleep = True
            self._gen += 1
        self._wake.set()
        log.info("panel sleep")

    def wake(self) -> None:
        """Leave sleep and restore whatever was showing."""
        with self._lock:
            if not self._asleep:
                return
            self._asleep = False
            self._gen += 1
        self._wake.set()
        log.info("panel wake")

    def is_asleep(self) -> bool:
        with self._lock:
            return self._asleep

    def set_identify(self, on: bool) -> None:
        """Show/hide the panel-identify pattern (top priority)."""
        with self._lock:
            if self._identify == on:
                return
            self._identify = on
            self._gen += 1
        self._wake.set()
        log.info("panel identify %s", "on" if on else "off")

    def is_identifying(self) -> bool:
        with self._lock:
            return self._identify

    def is_active(self) -> bool:
        """True when the panel is awake AND actually showing content — i.e. the
        display is 'on'. Used by WLED sync in the panel->lights direction."""
        with self._lock:
            if self._asleep:
                return False
            frames, _ = self._effective_locked()
            return len(frames) > 0

    def set_live(self, image: Image.Image) -> None:
        """Show a live streamed frame (screen mirror). Replaces the previous
        frame in place; starting a stream takes over the panel."""
        with self._lock:
            starting = self._live is None
            self._live = image
            if starting:
                self._gen += 1
        self._wake.set()

    def clear_live(self) -> None:
        with self._lock:
            if self._live is None:
                return
            self._live = None
            self._gen += 1
        self._wake.set()

    def plays_scenes(self) -> bool:
        """Does set_scene take a plan (scene/plan.py)?"""
        return self._matrix.plays_scenes

    def scene_status(self) -> dict | None:
        """What's going on in the scene that the engine plays, as of a moment ago."""
        return self._matrix.scene_status()

    def set_scene(self, scene) -> None:
        """Show a composited custom-scene frame (dashboard), or a plan of one."""
        with self._lock:
            starting = self._scene is None
            self._scene = scene
            if starting:
                self._gen += 1
        self._wake.set()

    def clear_scene(self) -> None:
        with self._lock:
            if self._scene is None:
                return
            self._scene = None
            self._gen += 1
        self._wake.set()

    def set_overlay(self, image: Image.Image | None) -> None:
        """Show (or replace) the notification overlay — an RGBA, panel-sized image
        composited on top of the current content. Pass None to clear it.

        Deliberately does NOT bump _gen: the overlay isn't content, so the
        underlying animation must keep its position (not restart) when a
        notification appears or ends. Just wake the loop to re-render promptly."""
        with self._lock:
            self._overlay = image
        self._wake.set()

    def clear_overlay(self) -> None:
        self.set_overlay(None)

    def set_brightness(self, value: int) -> None:
        self._matrix.set_brightness(value)

    # --- status ---
    def current_frames(self) -> list[Frame]:
        """A snapshot of the frames currently on the panel (empty if blank), so
        the UI can mirror the live output. Includes the notification overlay so
        the mirror shows what the panel really shows. May wait a moment for the
        engine, so not for the event loop."""
        with self._lock:
            frames, _ = self._effective_locked()
            overlay = self._overlay if not self._asleep else None
        if not isinstance(frames, list):
            image = self._matrix.picture()  # only the engine knows
            return [Frame(image)] if image else []
        if overlay is None:
            return frames
        if not frames:
            base = Image.new("RGB", overlay.size, (0, 0, 0))
            base.paste(overlay, (0, 0), overlay)
            return [Frame(base)]
        out = []
        for f in frames:
            im = f.image.convert("RGB")  # copy; don't mutate the cached frame
            im.paste(overlay, (0, 0), overlay)
            out.append(Frame(im, f.duration_ms))
        return out

    async def watch(self) -> AsyncIterator[Image.Image]:
        """What's on the panel now, and then each new picture, as soon as the last one is
        dealt with (so a slow viewer misses some). While the panels show their numbers, it
        stays with what was there before."""
        if (pictures := self._matrix.watch()) is not None:
            async with aclosing(pictures):
                async for picture in pictures:
                    yield picture
        seen = self  # something it never is
        while True:
            if (picture := self._picture) is not seen:
                seen = picture
                yield picture if picture is not None else Image.new("RGB", settings.content_size)
            await asyncio.sleep(_WATCH_TICK)

    def now_showing(self) -> NowShowing:
        with self._lock:
            frames, (source, label, media_id) = self._effective_locked()
        return NowShowing(
            source=source,
            label=label,
            media_id=media_id,
            frame_count=len(frames),
            animated=len(frames) > 1,
        )

    # --- internals ---
    def _effective_locked(self):
        """(frames, or a plan for the engine; what that is)"""
        if self._asleep:
            return [], ("off", "Panel asleep", None)
        if self._live is not None:
            return [Frame(self._live)], ("live", "Screen mirror", None)
        if self._scene is not None:
            scene = [Frame(self._scene)] if isinstance(self._scene, Image.Image) else self._scene
            return scene, ("scene", "Custom scene", None)
        if self._music is not None:
            return self._music, self._music_meta
        if self._music_mode:
            # Dedicated to music: blank rather than falling back to the image.
            return [], self._music_meta
        return self._manual, self._manual_meta

    def _run(self) -> None:
        idx = 0
        seen_gen = -1
        next_at = 0.0  # monotonic time to advance to the next underlying frame
        while not self._stop.is_set():
            with self._lock:
                identify = self._identify
                asleep = self._asleep
                frames, _ = self._effective_locked()
                overlay = self._overlay if not asleep else None  # don't wake a sleeping panel
                gen = self._gen

            if identify:
                try:
                    self._matrix.show_identify()
                except Exception:
                    log.exception("identify render failed")
                self._wait(0.5)
                continue

            try:
                if self._matrix.show(frames, overlay):
                    self._wait(0.5)  # it does the rest; just poll for changes
                    continue
            except Exception:
                log.exception("matrix render failed")
            if not isinstance(frames, list):
                self._wait(0.5)  # a plan is only for the engine; the runner will notice
                continue

            if gen != seen_gen:
                seen_gen = gen
                idx = 0
                next_at = 0.0

            if not frames:
                # Nothing underneath — still show the overlay (over black) if any.
                if overlay is not None:
                    base = Image.new("RGB", overlay.size, (0, 0, 0))
                    base.paste(overlay, (0, 0), overlay)
                    self._render(base)
                    self._wait(_OVERLAY_TICK)
                else:
                    self._matrix.clear()
                    self._picture = None
                    self._wait(0.25)
                continue

            # Advance the underlying animation by wall-clock so it keeps playing at
            # the right speed even while overlay updates wake us early.
            now = time.monotonic()
            if len(frames) > 1 and now >= next_at:
                if next_at != 0.0:
                    idx += 1
                next_at = now + max(0.02, frames[idx % len(frames)].duration_ms / 1000.0)
            frame = frames[idx % len(frames)]

            image = frame.image
            if overlay is not None:
                image = frame.image.convert("RGB")  # copy; don't mutate cached frame
                image.paste(overlay, (0, 0), overlay)
            self._render(image)

            if overlay is not None:
                self._wait(_OVERLAY_TICK)          # animate overlay smoothly
            elif len(frames) == 1:
                self._wait(0.5)                    # static: just poll for changes
            else:
                self._wait(max(0.01, next_at - time.monotonic()))

    def _render(self, image: Image.Image) -> None:
        try:
            self._matrix.set_image(image)
            self._picture = image
        except Exception:  # never let a render error kill the loop
            log.exception("matrix render failed")

    def _wait(self, seconds: float) -> None:
        """Sleep up to `seconds`, returning early if content changed."""
        if self._wake.wait(seconds):
            self._wake.clear()
