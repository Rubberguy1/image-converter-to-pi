"""Driver for the engine (native/engine): a small program that owns the panel.

The app tells it what to show, over a local socket. The engine plays animations and whole
scenes and lays notifications over them by itself, and keeps the panel lit while the app is
busy, restarting or gone. If the engine isn't there, the app runs on and keeps trying.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import select
import socket
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import CancelledError, Future

from PIL import Image

from .. import storage
from ..config import DATA_DIR, settings
from ..imaging import Frame
from ..scene.plan import ScenePlan
from .base import MatrixDisplay
from .layout import identify_frame, normalize_map, safe_wiring

log = logging.getLogger(__name__)

PROTOCOL = 2
CONFIG_FILE = DATA_DIR / "engine.json"
# Longer animations are sent frame by frame as they play, like a scene.
MOST_BYTES = 48 * 1024 * 1024
_RETRY = 1.0           # seconds between attempts to connect
_HEALTH_EVERY = 5.0
_SCENE_EVERY = 1.0     # with a scene on, that also says what's going on in it
_ANSWER_WITHIN = 2.0
_SEND_WITHIN = 10.0    # the largest map is over 30 MB
# After a start, how long to wait before telling the engine that there's nothing to
# show: it still has the last picture up, and usually the next one is on its way.
_SETTLE = 5.0


def engine_config() -> dict:
    """What the engine has to know before it can start. It reads this from a file, so
    it doesn't need the app for that; a change takes a restart of the engine."""
    chain, parallel = safe_wiring(settings)
    return {
        "cols": settings.matrix_panel_cols,
        "rows": settings.matrix_panel_rows,
        "chain": chain,
        "parallel": parallel,
        "wide": max(1, settings.matrix_panels_wide),
        "tall": max(1, settings.matrix_panels_tall),
        "orientation": settings.matrix_orientation % 360,
        "hardware_mapping": settings.matrix_hardware_mapping,
        "panel_type": settings.matrix_panel_type,
        "gpio_slowdown": settings.matrix_gpio_slowdown,
        "slowdown_data": settings.matrix_slowdown_data,
        "slowdown_clock": settings.matrix_slowdown_clock,
        "pwm_bits": settings.matrix_pwm_bits,
        "pwm_lsb_nanoseconds": settings.matrix_pwm_lsb_nanoseconds,
        "pwm_dither_bits": settings.matrix_pwm_dither_bits,
        "limit_refresh_rate_hz": settings.matrix_limit_refresh_rate_hz,
        "multiplexing": settings.matrix_multiplexing,
        "row_address_type": settings.matrix_row_address_type,
        "show_refresh": os.environ.get("MATRIX_SHOW_REFRESH", "").lower() in ("1", "true", "yes"),
    }


def _same(a, b) -> bool:
    if not isinstance(a, list) or not isinstance(b, list):
        return a is b
    return len(a) == len(b) and all(
        x.image is y.image and x.duration_ms == y.duration_ms for x, y in zip(a, b)
    )


class EngineDriver(MatrixDisplay):
    backend = "engine"

    def __init__(self) -> None:
        self.width, self.height = settings.content_size
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        # What should be on the panel. Kept so it can be sent again when the engine
        # comes back. None: nothing said yet.
        self._content: list[Frame] | ScenePlan | None = None
        self._has: set[str] = set()     # the parts of scenes that the engine has
        self._pictures: deque[Future] = deque()  # asked for, in the order they'll come
        self._identify: Image.Image | None = None
        self._overlay: Image.Image | None = None
        self._map: list | None = None
        self._brightness = settings.matrix_brightness

        self._problem: str | None = "connecting"
        self._hello: dict = {}
        self._refused = False
        self._health: dict = {}
        self._settled_at = time.monotonic() + _SETTLE

        self._config = engine_config()
        self._write_config()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()

    def _write_config(self) -> None:
        try:
            if json.loads(CONFIG_FILE.read_text(encoding="utf-8")) == self._config:
                return
        except (OSError, ValueError):
            pass
        storage.save(CONFIG_FILE, json.dumps(self._config, indent=2))

    # --- what to show ---
    def show(self, frames: list[Frame] | ScenePlan, overlay: Image.Image | None) -> bool:
        if isinstance(frames, list) and sum(3 * f.image.width * f.image.height for f in frames) > MOST_BYTES:
            return False
        with self._lock:
            if not frames and self._content is None and time.monotonic() < self._settled_at:
                return True
            if self._map != settings.matrix_panel_map:
                self._send_map()
            if self._identify is not None or not _same(self._content, frames):
                self._identify = None
                self._content = frames
                self._send_content()
            if overlay is not self._overlay:
                self._overlay = overlay
                self._send_overlay()
        return True

    def set_image(self, image: Image.Image) -> None:
        self.show([Frame(image, 0)], None)

    def clear(self) -> None:
        self.show([], None)

    def show_identify(self) -> None:
        with self._lock:
            if self._identify is None:
                self._identify = identify_frame(
                    self._config["cols"], self._config["rows"], self._config["chain"], self._config["parallel"],
                )
                self._send_content()

    def set_brightness(self, brightness: int) -> None:
        with self._lock:
            self._brightness = max(0, min(100, int(brightness)))
            self._send({"type": "brightness", "value": self._brightness})

    def get_brightness(self) -> int:
        return self._brightness

    def status(self) -> dict:
        with self._lock:
            return {
                "connected": self._sock is not None,
                "problem": self._problem,
                "version": self._hello.get("version"),
                "plays_scene": isinstance(self._content, ScenePlan),
                **{k: self._health.get(k) for k in ("refresh_hz", "lowest_refresh_hz", "draw_ms", "frames")},
            }

    @property
    def plays_scenes(self) -> bool:
        """Also while it's away: it gets the scene when it's back. Not if it turned one
        down, or is from before it could."""
        return not self._refused and self._hello.get("protocol", PROTOCOL) == PROTOCOL

    def scene_status(self) -> dict | None:
        return self._health.get("scene")

    def picture(self) -> Image.Image | None:
        answer: Future = Future()
        with self._lock:
            if self._sock is None:
                return None
            self._pictures.append(answer)
            self._send({"type": "snapshot", "logical": True})
        try:
            return answer.result(_ANSWER_WITHIN)
        except (TimeoutError, CancelledError):
            return None

    async def watch(self) -> AsyncIterator[Image.Image]:
        """Over a connection of its own, so that the scene never waits for a viewer. Keeps
        trying while the engine is away."""
        while True:
            try:
                answers, questions = await asyncio.open_unix_connection(settings.matrix_engine_socket)
                try:
                    await answers.readline()  # hello
                    ask, number = {"type": "snapshot", "logical": True}, None
                    while True:
                        questions.write(json.dumps({**ask, "after": number}).encode() + b"\n")
                        answer = json.loads(await answers.readline())
                        number = answer["number"]
                        if size := answer.get("bytes"):
                            pixels = await answers.readexactly(size)
                            yield Image.frombytes("RGB", (answer["width"], answer["height"]), pixels)
                finally:
                    questions.close()
            except (OSError, EOFError, ValueError):
                await asyncio.sleep(_RETRY)

    def close(self) -> None:
        """Leaves the panel as it is: the engine keeps it lit while the app restarts."""
        self._stop.set()
        with self._lock:
            self._hang_up()
        self._thread.join(timeout=3)

    # --- sending (all with the lock held) ---
    def _send(self, message: dict, pixels: bytes = b"") -> None:
        if self._sock is None:
            return
        if pixels:
            message["bytes"] = len(pixels)
        self._send_raw(json.dumps(message).encode() + b"\n", pixels)

    def _send_raw(self, *data: bytes) -> None:
        try:
            self._sock.sendall(b"".join(data))
        except OSError as exc:
            log.warning("engine: %s", exc)
            self._hang_up()

    def _send_content(self) -> None:
        if self._identify is not None:
            images, message = [self._identify], {"type": "content", "physical": True, "durations": [0]}
        elif self._content is None:
            return
        elif isinstance(self._content, ScenePlan):
            self._send_scene(self._content)
            return
        else:
            images = [f.image for f in self._content]
            message = {"type": "content", "durations": [max(0, int(f.duration_ms)) for f in self._content]}
        if images:
            message["width"], message["height"] = images[0].size
        self._send(message, b"".join(im.convert("RGB").tobytes() for im in images))

    def _send_scene(self, plan: ScenePlan) -> None:
        if self._sock is None:
            return
        line, new = plan.message(self._has)
        # It forgets what a scene doesn't use any more.
        self._has = set(plan.parts)
        self._send_raw(line, *(part.pixels() for part in new))

    def _send_overlay(self) -> None:
        if self._overlay is None:
            self._send({"type": "overlay"})
        else:
            w, h = self._overlay.size
            self._send({"type": "overlay", "width": w, "height": h}, self._overlay.convert("RGBA").tobytes())

    def _send_map(self) -> None:
        self._map = list(settings.matrix_panel_map or [])
        cells = normalize_map(self._map, settings.total_panels) if settings.total_panels > 1 else []
        self._send({"type": "map", "cells": cells})

    def _hang_up(self) -> None:
        """Wakes the thread below, which then connects again."""
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._sock = None

    # --- staying connected ---
    def _run(self) -> None:
        restarts = 0
        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(_SEND_WITHIN)
                    sock.connect(settings.matrix_engine_socket)
                    with sock.makefile("rb") as answers:
                        hello = json.loads(answers.readline() or b"null") or {}
                        if hello.get("config") != self._config and restarts < 3:
                            # It started with older settings, or before there were any.
                            restarts += 1
                            log.info("engine: restarting it with the current panel settings")
                            sock.sendall(b'{"type": "restart"}\n')
                            answers.read()  # until it's gone
                        else:
                            if self._start_talking(sock, hello):
                                restarts = 0
                            self._listen(sock)
                problem, detail = "the engine isn't running", "it hung up"
            except (OSError, ValueError) as exc:
                problem, detail = "the engine isn't running", f"{type(exc).__name__}: {exc}"
            except Exception as exc:
                log.exception("engine: connection failed")
                problem, detail = "the engine sent something unexpected", str(exc)
            with self._lock:
                self._sock = None
                self._health = {}
                while self._pictures:
                    self._pictures.popleft().cancel()
                changed, self._problem = self._problem != problem, problem
            if changed and not self._stop.is_set():
                log.warning("engine: %s (%s); trying again every %g s", problem, detail, _RETRY)
            self._stop.wait(_RETRY)

    def _start_talking(self, sock: socket.socket, hello: dict) -> bool:
        """Tells a new engine everything. True if it runs with the right settings."""
        right = hello.get("config") == self._config
        problem = hello.get("problem")
        if hello.get("protocol") != PROTOCOL:
            problem = "the engine and the app are from different versions; run the update again"
        elif not right:
            problem = f"the engine doesn't use {CONFIG_FILE}"
        with self._lock:
            if self._stop.is_set():
                return right
            self._sock, self._hello, self._problem = sock, hello, problem
            self._has, self._refused = set(), False
            self._send({"type": "brightness", "value": self._brightness})
            self._send_map()
            self._send_content()
            self._send_overlay()
        if problem:
            log.error("engine: %s", problem)
        else:
            log.info("engine: connected (version %s, panel: %s)", hello.get("version"), hello.get("panel"))
        return right

    def _listen(self, sock: socket.socket) -> None:
        """Until the engine is gone."""
        buffer = bytearray()
        ask_at = time.monotonic()
        while not self._stop.is_set():
            wait = ask_at - time.monotonic()
            if wait <= 0:
                with self._lock:
                    self._send({"type": "health"})
                    ask_at = time.monotonic() + (_SCENE_EVERY if isinstance(self._content, ScenePlan) else _HEALTH_EVERY)
                continue
            if not select.select([sock], [], [], wait)[0]:
                continue
            data = sock.recv(1 << 16)
            if not data:
                return
            buffer += data
            while (end := buffer.find(b"\n")) >= 0:
                message = json.loads(buffer[:end])
                size = message.get("bytes", 0)
                if len(buffer) < end + 1 + size:
                    break  # the rest is on its way
                pixels = bytes(buffer[end + 1:end + 1 + size])
                del buffer[:end + 1 + size]
                self._hear(message, pixels)

    def _hear(self, message: dict, pixels: bytes) -> None:
        kind = message.get("type")
        with self._lock:
            if kind == "health":
                self._health = message
            elif kind == "snapshot" and self._pictures:
                answer = self._pictures.popleft()
                if not answer.done():
                    answer.set_result(Image.frombytes("RGB", (message["width"], message["height"]), pixels))
            elif kind == "refused":
                self._refused = True
                log.error("engine: it can't play the scene, so the app draws it: %s", message.get("reason"))
