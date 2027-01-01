"""The live view: a browser gets what's on the panel, with the engine and without."""
import asyncio
import queue
import struct
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageChops

from app.api.routes import router
from app.config import settings
from app.display import Player
from app.imaging import Frame, simulate_bit_depth
from app.matrix import MatrixDisplay
from test_engine import ask, connected, panel, picture, real, running, wait_for  # noqa: F401


class Shelf(MatrixDisplay):
    """A panel that only has to be there."""

    def set_image(self, image):
        pass

    def clear(self):
        pass

    def set_brightness(self, brightness):
        pass

    def get_brightness(self):
        return 70


class Browser:
    """Puts the pictures together the way frontend/src/live.js does."""

    def __init__(self, ws):
        self._ws, self.picture, self.sizes = ws, None, []

    def ask(self):
        self._ws.send_text("")

    def take(self):
        got = queue.Queue()  # it would wait forever by itself
        threading.Thread(target=lambda: got.put(self._ws.receive_bytes()), daemon=True).start()
        message = got.get(timeout=10)
        size, rest = struct.unpack("<HH", message[:4]), message[4:]
        self.sizes.append(len(message))
        if self.picture is None or self.picture.size != size:
            self.picture = Image.new("RGB", size)
        self.picture = ImageChops.add_modulo(self.picture, Image.frombytes("RGB", size, rest))
        return self.picture

    def next(self):
        self.ask()
        return self.take()


@contextmanager
def watching(player):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.player = player
    with TestClient(app).websocket_connect("/api/display/live") as ws:
        yield Browser(ws)


@pytest.fixture
def player():
    player = Player(Shelf())
    player.start()
    yield player
    player.shutdown()


BLACK = Image.new("RGB", (64, 64))


def same(a, b):
    return a.size == b.size and a.tobytes() == b.tobytes()


def test_shows_each_new_picture(player):
    with watching(player) as browser:
        assert same(browser.next(), BLACK)
        for image in (picture(1), picture(2), picture(1)):
            player.play([Frame(image)], "a picture")
            assert same(browser.next(), image)
        player.stop()
        assert same(browser.next(), BLACK)


def test_shows_what_lies_over_the_content_and_sleep(player):
    image, note = picture(1), Image.new("RGBA", (64, 64))
    note.paste((255, 200, 0, 128), (0, 0, 64, 9))
    with_note = image.copy()
    with_note.paste(note, (0, 0), note)
    player.play([Frame(image)], "a picture")
    with watching(player) as browser:
        wait_for(lambda: same(browser.next(), image))
        player.set_overlay(note)
        assert same(browser.next(), with_note)
        player.sleep()
        assert same(browser.next(), BLACK)
        player.wake()
        assert same(browser.next(), with_note)


def test_sends_nothing_that_is_not_new_or_not_asked_for(player):
    player.play([Frame(picture(1))], "a picture")
    with watching(player) as browser:
        wait_for(lambda: same(browser.next(), picture(1)))
        browser.ask()
        player.play([Frame(picture(1))], "the same again")
        time.sleep(0.1)
        player.play([Frame(picture(2))], "another one")
        assert same(browser.take(), picture(2))  # the same again was no news
        for image in (picture(3), picture(4), picture(5)):
            player.play([Frame(image)], "too quick for this browser")
            wait_for(lambda: player._picture is image)
        assert same(browser.next(), picture(5))  # not 3, which nobody asked for


def test_an_animation_comes_through_but_not_faster_than_it_should(player):
    colors = [Image.new("RGB", (64, 64), c) for c in ("red", "green", "blue")]
    player.play([Frame(c, 50) for c in colors], "a gif")
    with watching(player) as browser:
        seen = [browser.next().getpixel((0, 0)) for _ in range(13)][1:]
    assert len(set(seen)) == 3 and all(a != b for a, b in zip(seen, seen[1:]))
    player.play([Frame(Image.new("RGB", (64, 64), (i, 0, 0)), 5) for i in range(1, 200)], "a quick one")
    with watching(player) as browser:
        for _ in range(3):  # a browser asks ahead
            browser.ask()
        started = time.monotonic()
        for _ in range(16):
            browser.next()
        assert time.monotonic() - started >= 15 / 30


def test_shows_the_colors_that_the_panel_can_make(player, monkeypatch):
    monkeypatch.setattr(settings, "matrix_pwm_bits", 5)
    player.play([Frame(picture(1))], "a picture")
    with watching(player) as browser:
        wait_for(lambda: same(browser.next(), simulate_bit_depth(picture(1), 5)))
    assert not same(simulate_bit_depth(picture(1), 5), picture(1))


def test_stops_looking_when_the_browser_is_gone():
    left = threading.Event()

    async def watch():
        try:
            yield picture(1)
            while True:
                yield picture(1)
                await asyncio.sleep(0.01)
        finally:
            left.set()

    with watching(SimpleNamespace(watch=watch)) as browser:
        assert same(browser.next(), picture(1))
        browser.ask()  # waits for a picture that never comes
        time.sleep(0.05)
        assert not left.is_set()
    assert left.wait(2)


# --- with the real engine ---
def viewers(panel):  # noqa: F811
    """Connections that look at the panel, as the system sees them."""
    with open("/proc/net/unix") as sockets:
        return sum(line.rstrip().endswith(settings.matrix_engine_socket) and " 03 " in line for line in sockets) - 1


@real
@pytest.mark.parametrize("wall", [{}, {"orientation": 90}, {"panels_wide": 2, "panel_map": [
    {"physical": 1, "rot": 180}, {"physical": 0, "rot": 0}]}], ids=["one panel", "turned", "two, mixed up"])
def test_shows_the_engines_picture_upright(running, wall):  # noqa: F811
    running.set(**wall)
    player = Player(connected(running.driver()))
    player.start()
    size = settings.content_size
    try:
        with watching(player) as browser:
            player.play([Frame(picture(8, size))], "a picture")
            wait_for(lambda: same(browser.next(), picture(8, size)))  # until then it says that it's waiting
            for seed in range(3):
                player.play([Frame(picture(seed, size))], "a picture")
                assert same(browser.next(), picture(seed, size))
            player.set_identify(True)  # isn't upright for anyone: stays with what was there
            browser.ask()
            time.sleep(0.2)
            player.play([Frame(picture(9, size))], "a picture")
            player.set_identify(False)
            assert same(browser.take(), picture(9, size))
            assert viewers(running) == 1
        wait_for(lambda: viewers(running) == 0)
    finally:
        player.shutdown()


@real
def test_goes_on_when_the_engine_starts_again(running):  # noqa: F811
    player = Player(connected(running.driver()))
    player.start()
    try:
        player.play([Frame(picture(1))], "a picture")
        with watching(player) as browser:
            wait_for(lambda: same(browser.next(), picture(1)))
            running.program.process.kill()
            player.play([Frame(picture(2))], "another one")
            wait_for(lambda: same(browser.next(), picture(2)))
    finally:
        player.shutdown()


@real
def test_a_slow_viewer_holds_nothing_up(running):  # noqa: F811
    player = Player(connected(running.driver()))
    player.start()
    try:
        player.play([Frame(picture(i), 20) for i in range(50)], "a gif")
        with watching(player) as browser:
            browser.next()  # and then nothing for a while
            before = ask(running, "health")[0]["frames"]
            time.sleep(1)
            assert ask(running, "health")[0]["frames"] - before >= 30  # of 50; GitHub's computers are slow
    finally:
        player.shutdown()
