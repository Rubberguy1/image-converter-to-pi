"""Push-based now-playing provider.

Unlike the polling providers (Plex/VLC/Last.fm), the source PUSHES state to us:
the browser extension POSTs to /api/music/nowplaying whenever what's playing in
any tab changes. We stash the latest push in a module-level store so the HTTP
endpoint and the poller's provider instance share it, regardless of which was
created first or when the provider is swapped at runtime.
"""
from __future__ import annotations

import asyncio
import base64
import time

from .base import MusicProvider, NowPlaying

# If no push arrives within this window we treat playback as stopped, so the
# panel clears even if the browser/extension vanishes without a final "paused".
# The extension is event-driven (it posts on track / play / pause changes and
# tab close/navigate) plus a slow keepalive every ~5 minutes, so this must
# comfortably exceed that interval.
_STALE_SECONDS = 12 * 60.0


class _Store:
    def __init__(self) -> None:
        self._np = NowPlaying(playing=False)
        self._at = 0.0

    def update(self, np: NowPlaying) -> None:
        self._np = np
        self._at = time.monotonic()

    def get(self) -> NowPlaying:
        if not self._np.playing:
            return self._np
        if time.monotonic() - self._at > _STALE_SECONDS:
            return NowPlaying(playing=False)
        return self._np


_store = _Store()

# Wakes the poller immediately when a push arrives, so the panel reacts within
# a tick instead of after the next poll. Created lazily on the running loop;
# record() is called from a request handler on that same loop.
_changed: asyncio.Event | None = None


def _event() -> asyncio.Event:
    global _changed
    if _changed is None:
        _changed = asyncio.Event()
    return _changed


async def wait_for_push(timeout: float) -> bool:
    """Block until a push arrives (True) or `timeout` seconds pass (False)."""
    ev = _event()
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout)
        return True
    except asyncio.TimeoutError:
        return False
    finally:
        ev.clear()


def notify_push() -> None:
    """Wake anything waiting in wait_for_push() (e.g. after the provider is
    switched) without recording a new state."""
    try:
        _event().set()
    except RuntimeError:
        pass


def push_age() -> float | None:
    """Seconds since the last push, or None if nothing has been pushed."""
    return None if _store._at == 0.0 else time.monotonic() - _store._at


def record(
    *,
    playing: bool,
    title: str = "",
    artist: str = "",
    album: str = "",
    art_url: str | None = None,
    art_b64: str | None = None,
) -> None:
    """Record the latest now-playing state pushed by an external source.

    Art may arrive as base64 bytes (preferred — survives blob:/cookie-gated
    images the Pi can't fetch itself) or as a plain URL the poller downloads.
    """
    art_bytes: bytes | None = None
    if art_b64:
        try:
            art_bytes = base64.b64decode(art_b64)
        except (ValueError, TypeError):
            art_bytes = None
    np = NowPlaying(
        playing=bool(playing),
        title=title or "",
        artist=artist or "",
        album=album or "",
        # Prefer bytes; only keep a URL when we have no bytes.
        art_url=(art_url or None) if not art_bytes else None,
        art_bytes=art_bytes,
    )
    # Safety net: if an art-less update arrives for the SAME track we already
    # have art for (e.g. a heartbeat), keep the existing art rather than dropping
    # to the placeholder.
    prev = _store._np
    if (
        np.playing
        and np.art_bytes is None
        and not np.art_url
        and prev.playing
        and prev.track_key == np.track_key
    ):
        np.art_bytes = prev.art_bytes
        np.art_url = prev.art_url
    _store.update(np)
    try:
        _event().set()
    except RuntimeError:
        pass  # no running loop (tests); the poller's timeout still catches it


class PushProvider(MusicProvider):
    """Serves whatever an external source (the browser extension) last pushed."""

    name = "browser"

    async def fetch(self) -> NowPlaying:
        return _store.get()
