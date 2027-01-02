"""The live view: what's on the panel, in a browser, as it happens.

The browser asks for every picture (any message will do), so nothing ever piles up: a slow
phone gets fewer pictures instead of late ones, and a page in the background none. When the
panel stands still, nothing is sent.

A picture goes out as its width and height (two bytes each, the lowest first), and then, for
each colour of each pixel, how much to add to the picture before it (modulo 256). The first
one, and one of another size, adds to black. That's mostly zeros, which the WebSocket packs
to about a tenth.
"""
from __future__ import annotations

import asyncio
import struct
import time
from contextlib import aclosing

from fastapi import WebSocket, WebSocketDisconnect
from PIL import Image, ImageChops

from ..config import settings
from ..imaging import simulate_bit_depth
from .player import Player

_MOST_PER_SECOND = 30


def difference(picture: Image.Image, before: Image.Image | None) -> bytes | None:
    """The message that turns one into the other. None: they're the same."""
    if before is None or before.size != picture.size:
        changes = picture
    else:
        changes = ImageChops.subtract_modulo(picture, before)
        if not changes.getbbox():
            return None
    return struct.pack("<HH", *picture.size) + changes.tobytes()


async def send_live(ws: WebSocket, player: Player) -> None:
    """Until the browser is gone."""
    await ws.accept()
    wanted = asyncio.Semaphore(0)

    async def listen() -> None:
        while (await ws.receive())["type"] != "websocket.disconnect":
            wanted.release()
        raise WebSocketDisconnect

    async def send() -> None:
        before = None
        async with aclosing(player.watch()) as pictures:
            while True:
                await wanted.acquire()
                message = None
                while message is None:
                    picture = simulate_bit_depth((await anext(pictures)).convert("RGB"), settings.matrix_pwm_bits)
                    message = difference(picture, before)
                sent_at = time.monotonic()
                await ws.send_bytes(message)
                before = picture
                await asyncio.sleep(sent_at + 1 / _MOST_PER_SECOND - time.monotonic())

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(listen())
            tasks.create_task(send())
    except* WebSocketDisconnect:
        pass
