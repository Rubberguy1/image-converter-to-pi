"""The app and the engine (native/engine) together.

The first half uses a stand-in for the engine and always runs. The second half needs the
real one: `cargo build` in native/engine, or PIXEL_ENGINE=/path/to/pixel-engine.
"""
import json
import os
import queue
import random
import signal
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

import app.matrix.engine as engine
from app.config import settings
from app.display import Player
from app.imaging import Frame
from app.matrix.rgb_driver import RGBMatrixDriver

NATIVE = Path(__file__).resolve().parents[2] / "native" / "engine"


def wait_for(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.01)
    raise AssertionError("waited too long")


def picture(seed, size=(64, 64), mode="RGB"):
    data = random.Random(seed).randbytes(size[0] * size[1] * len(mode))
    return Image.frombytes(mode, size, data)


@pytest.fixture
def panel(monkeypatch, tmp_path):
    """Settings for the test, a place for the files, and drivers that get closed."""
    monkeypatch.setattr(engine, "CONFIG_FILE", tmp_path / "engine.json")
    monkeypatch.setattr(engine, "_RETRY", 0.05)
    monkeypatch.setattr(engine, "_HEALTH_EVERY", 0.05)
    monkeypatch.setattr(settings, "matrix_engine_socket", str(tmp_path / "s"))
    monkeypatch.setattr(settings, "matrix_backend", "engine")
    drivers = []

    class Panel:
        folder = tmp_path

        @staticmethod
        def set(**values):
            for key, value in values.items():
                monkeypatch.setattr(settings, f"matrix_{key}", value)

        @staticmethod
        def driver():
            drivers.append(engine.EngineDriver())
            return drivers[-1]

    yield Panel
    for driver in drivers:
        driver.close()


# --- with a stand-in ---
class StandIn:
    """Answers like the engine and writes down what it's told."""

    def __init__(self, path, config, **hello):
        self.hello = {"type": "hello", "protocol": engine.PROTOCOL, "version": "test", "panel": "none", "problem": None,
                      "config": config, **hello}
        self.got = queue.Queue()
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(str(path))
        self._listener.listen()
        self._path = path
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                self._sock, _ = self._listener.accept()
            except OSError:
                return
            with self._sock, self._sock.makefile("rb") as lines:
                self._sock.sendall(json.dumps(self.hello).encode() + b"\n")
                try:
                    for line in lines:
                        message = json.loads(line)
                        pixels = lines.read(message.pop("bytes", 0))
                        if message["type"] == "health":
                            self._sock.sendall(b'{"type": "health", "refresh_hz": 120.5}\n')
                            continue
                        self.got.put((message, pixels))
                        if message["type"] == "restart":
                            break
                except OSError:
                    pass

    def next(self):
        return self.got.get(timeout=5)

    def quit(self):
        self._listener.close()
        self._path.unlink()
        self._sock.shutdown(socket.SHUT_RDWR)


def test_tells_a_new_engine_everything_and_then_only_what_changed(panel):
    driver = panel.driver()
    red, blue = Image.new("RGB", (64, 64), "red"), Image.new("RGB", (64, 64), "blue")
    frames = [Frame(red, 100), Frame(blue, 50)]
    assert driver.show(frames, None)  # nobody there yet
    assert not driver.status()["connected"] and driver.status()["problem"]
    driver.set_brightness(33)

    for _ in range(2):  # the second time after a crash of the engine
        there = StandIn(panel.folder / "s", engine.engine_config())
        messages = [there.next() for _ in range(4)]
        assert [m["type"] for m, _ in messages] == ["brightness", "map", "content", "overlay"]
        assert messages[0][0]["value"] == 33
        assert messages[2][0] == {"type": "content", "width": 64, "height": 64, "durations": [100, 50]}
        assert messages[2][1] == red.tobytes() + blue.tobytes()
        assert wait_for(lambda: driver.status()["refresh_hz"]) == 120.5
        assert driver.status()["connected"] and driver.status()["problem"] is None

        driver.show(list(frames), None)  # the same again
        note = Image.new("RGBA", (64, 64), (1, 2, 3, 4))
        driver.show(frames, note)
        driver.show(frames, note)
        assert there.next() == ({"type": "overlay", "width": 64, "height": 64}, note.tobytes())
        driver.show(frames, None)
        assert there.next() == ({"type": "overlay"}, b"")
        there.quit()
        wait_for(lambda: not driver.status()["connected"])


def test_restarts_an_engine_with_older_settings(panel):
    there = StandIn(panel.folder / "s", None)
    panel.driver()
    assert there.next()[0]["type"] == "restart"
    there.hello["config"] = json.loads(engine.CONFIG_FILE.read_text())  # what it reads as it starts again
    assert there.next()[0]["type"] == "brightness"


def test_does_not_restart_it_forever(panel):
    there = StandIn(panel.folder / "s", {"cols": 1})
    driver = panel.driver()
    assert [there.next()[0]["type"] for _ in range(4)] == ["restart"] * 3 + ["brightness"]
    assert "engine.json" in wait_for(lambda: driver.status()["connected"] and driver.status()["problem"])


def test_a_restart_of_the_app_does_not_blank_the_panel(panel, monkeypatch):
    there = StandIn(panel.folder / "s", engine.engine_config())
    driver = panel.driver()
    assert [there.next()[0]["type"] for _ in range(3)] == ["brightness", "map", "overlay"]
    driver.show([], None)  # nothing to show yet: leave the last picture up
    monkeypatch.setattr(driver, "_settled_at", 0)
    driver.show([], None)  # still nothing: then it really is empty
    assert there.next() == ({"type": "content", "durations": []}, b"")
    driver.close()
    with pytest.raises(queue.Empty):
        there.got.get(timeout=0.1)


def test_long_animations_are_left_to_the_player(panel, monkeypatch):
    monkeypatch.setattr(engine, "MOST_BYTES", 64 * 64 * 3)
    driver = panel.driver()
    assert not driver.show([Frame(picture(1)), Frame(picture(2))], None)
    assert driver.show([Frame(picture(1))], None)


# --- with the real one ---
def _program(*places):
    found = [Path(p) for p in places if p and Path(p).is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


PROGRAM = _program(os.environ.get("PIXEL_ENGINE")) or _program(
    NATIVE / "target/debug/pixel-engine", NATIVE / "target/release/pixel-engine")
VIRTUAL_PANEL = NATIVE / "target/virtual-panel.so"
real = pytest.mark.skipif(PROGRAM is None, reason="the engine isn't built")


class Engine:
    """Runs the program, and starts it again when it ends, as systemd does."""

    def __init__(self, folder, kind="none", **env):
        self._command = [str(PROGRAM), "--config", str(folder / "engine.json"), "--socket", str(folder / "s"),
                         "--panel", kind]
        self._env = {**os.environ, **env}
        self.log = open(folder / "log", "ab")
        self._stop = False
        self._thread = threading.Thread(target=self._run)
        self._thread.start()

    def _run(self):
        while not self._stop:
            self.process = subprocess.Popen(self._command, env=self._env, stderr=self.log)
            self.process.wait()

    def quit(self):
        self._stop = True
        self.process.terminate()
        self._thread.join(10)
        self.log.close()
        return self.process.returncode


@pytest.fixture
def running(panel):
    program = Engine(panel.folder)
    panel.program = program
    yield panel
    assert program.quit() == 0


def ask(panel, what):
    """A second connection, so it also works with the app gone."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(settings.matrix_engine_socket)
        with sock.makefile("rb") as answers:
            answers.readline()
            sock.sendall(json.dumps({"type": what}).encode() + b"\n")
            header = json.loads(answers.readline())
            return header, answers.read(header.get("bytes", 0))


def on_panel(panel):
    header, pixels = ask(panel, "snapshot")
    return Image.frombytes("RGB", (header["width"], header["height"]), pixels)


def connected(driver):
    wait_for(lambda: driver.status()["connected"])
    assert driver.status()["problem"] is None
    return driver


def as_today(image, overlay):
    """The same through the driver and player that the engine replaces."""
    if overlay:
        image = image.copy()
        image.paste(overlay, (0, 0), overlay)
    today = RGBMatrixDriver.__new__(RGBMatrixDriver)
    today._orientation = settings.matrix_orientation % 360
    config = engine.engine_config()
    today._chain, today._parallel = config["chain"], config["parallel"]
    return today._to_physical(image)


WALLS = {
    "one panel": {},
    "turned left": {"orientation": 90},
    "upside down": {"orientation": 180},
    "turned right": {"orientation": 270},
    "not square": {"panel_cols": 64, "panel_rows": 32},
    "not square, turned": {"panel_cols": 64, "panel_rows": 32, "orientation": 90},
    "two on one chain": {"panels_wide": 2},
    "two rows on a HAT": {"panels_tall": 2},
    "two rows, two chains": {"panels_tall": 2, "hardware_mapping": "regular"},
    "in any order": {"panels_wide": 2, "panels_tall": 2, "hardware_mapping": "regular", "panel_map": [
        {"physical": 3, "rot": 180}, {"physical": 0, "rot": 90}, {"physical": 2, "rot": 0}, {"physical": 1, "rot": 270}]},
    "in any order, not square": {"panels_wide": 3, "panel_cols": 64, "panel_rows": 32, "panel_map": [
        {"physical": 2, "rot": 90}, {"physical": 1, "rot": 180}, {"physical": 0, "rot": 270}]},
}


@real
@pytest.mark.parametrize("wall", WALLS.values(), ids=WALLS)
def test_looks_the_same_as_without_the_engine(running, wall):
    running.set(**wall)
    driver = connected(running.driver())
    size = (driver.width, driver.height)
    for seed in range(4):
        image, note = picture(seed, size), picture(seed, size, "RGBA") if seed % 2 else None
        driver.show([Frame(image)], note)
        expected = as_today(image, note)
        wait_for(lambda: on_panel(running).tobytes() == expected.tobytes())
    driver.show_identify()
    config = engine.engine_config()
    numbers = engine.identify_frame(config["cols"], config["rows"], config["chain"], config["parallel"])
    wait_for(lambda: on_panel(running).tobytes() == numbers.tobytes())


@real
def test_moving_a_panel_in_the_map_applies_right_away(running):
    running.set(panels_wide=2)
    driver = connected(running.driver())
    frames = [Frame(picture(5, (128, 64)))]
    driver.show(frames, None)
    process = running.program.process
    running.set(panel_map=[{"physical": 1, "rot": 90}, {"physical": 0, "rot": 0}])
    driver.show(frames, None)
    wait_for(lambda: on_panel(running).tobytes() == as_today(frames[0].image, None).tobytes())
    assert running.program.process is process


@real
def test_other_panel_settings_restart_the_engine(running):
    connected(running.driver()).close()
    first = running.program.process
    running.set(panels_wide=2)
    driver = connected(running.driver())
    assert running.program.process is not first and first.returncode == 0
    driver.show([Frame(picture(6, (128, 64)))], None)
    wait_for(lambda: on_panel(running).tobytes() == picture(6, (128, 64)).tobytes())


@real
def test_the_panel_plays_on_when_the_app_is_gone(running):
    player = Player(connected(running.driver()))
    player.start()
    colors = [Image.new("RGB", (64, 64), c) for c in ("red", "green", "blue")]
    player.play([Frame(c, 60) for c in colors], "a gif")
    note = Image.new("RGBA", (64, 64))
    note.paste((255, 255, 255, 255), (0, 0, 64, 8))
    player.set_overlay(note)
    wait_for(lambda: on_panel(running).getpixel((0, 0)) == (255, 255, 255))
    player.shutdown()

    seen = set()
    wait_for(lambda: on_panel(running).getpixel((0, 0)) != (255, 255, 255))  # nobody would take it down
    wait_for(lambda: seen.add(on_panel(running).tobytes()) or len(seen) == 3)
    assert seen == {c.tobytes() for c in colors}


@real
def test_the_app_puts_the_picture_back_after_a_crash_of_the_engine(running):
    player = Player(connected(running.driver()))
    player.start()
    player.play([Frame(picture(7))], "a picture")
    wait_for(lambda: on_panel(running).tobytes() == picture(7).tobytes())
    crashed = running.program.process
    crashed.send_signal(signal.SIGKILL)
    crashed.wait(5)
    wait_for(lambda: running.program.process is not crashed)

    def back():
        try:
            return on_panel(running).tobytes() == picture(7).tobytes()
        except OSError:
            return False
    wait_for(back)
    player.shutdown()


@real
@pytest.mark.skipif(not VIRTUAL_PANEL.is_file(), reason="the virtual panel isn't built")
@pytest.mark.parametrize("extra", [
    {}, {"brightness": 25}, {"slowdown_data": 0, "slowdown_clock": 1}, {"gpio_slowdown": 0, "panels_wide": 2},
], ids=["one panel", "dim", "split slowdown", "two panels"])
def test_the_leds_light_up_right(panel, extra):
    """Through the real matrix library, down to the pins (native/engine/virtual-panel)."""
    panel.set(**{"gpio_slowdown": 1, "brightness": 100, **extra})
    width, height = settings.content_size
    leds = panel.folder / "leds"
    program = Engine(panel.folder, "hardware", LD_PRELOAD=str(VIRTUAL_PANEL), VIRTUAL_PANEL=str(leds),
                     VIRTUAL_PANEL_SIZE=f"{width}x{height}")
    try:
        driver = connected(panel.driver())
        image = picture(8, (width, height))
        driver.show([Frame(image)], None)

        def level(color):  # the library's brightness curve
            v = color * settings.matrix_brightness / 255
            return int(2047 * (v / 902.3 if v <= 8 else ((v + 16) / 116) ** 3) + 0.5)
        expected = struct.pack(f"<{width * height * 3}H", *map(level, image.tobytes()))
        wait_for(lambda: leds.read_bytes()[4:] == expected, 20)
        assert wait_for(lambda: driver.status()["refresh_hz"], 20) > 0
        owner = Path(f"/proc/{program.process.pid}").stat().st_uid
        assert owner != 0 or os.geteuid() != 0, "it should give up root once it has the pins"
    finally:
        assert program.quit() == 0
    assert not any(leds.read_bytes()[4:]), "a stopped engine leaves no light on"
