"""How fast is this machine at driving the panel? Run it on the Pi:

    cd backend && .venv/bin/python -m app.bench

Takes about a minute and a half. It needs no panel and no root, works in a temporary
folder (your library and scenes are never opened), and prints nothing that
identifies you, so the output is safe to paste into an issue. For clean numbers
stop the service first (`sudo systemctl stop pixel-pusher`) and start it after.

Frame gaps are measured at the point where a frame is handed to the matrix
library. The panel's own refresh rate is separate: see MATRIX_SHOW_REFRESH.

If the engine (native/engine) is there, it plays the same village, without a panel.
"""
from __future__ import annotations

import asyncio
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SIZES = ((64, 64), (128, 64), (256, 128))
SECONDS = 1.0        # per compositor workload
PACE_SECONDS = 5.0   # per frame-pacing run


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="ignore").strip("\0\n ")
    except OSError:
        return ""


def machine() -> list[str]:
    import PIL

    cmdline = _read("/proc/cmdline")
    mem = next((x.split()[1] for x in _read("/proc/meminfo").splitlines() if x.startswith("MemTotal")), "0")
    temp = _read("/sys/class/thermal/thermal_zone0/temp")
    return [
        f"machine   {_read('/proc/device-tree/model') or platform.machine()}, {os.cpu_count()} cores, {int(mem) // 1024} MB",
        f"software  Linux {platform.release()}, Python {platform.python_version()}, Pillow {PIL.__version__}",
        f"cpu       governor {_read('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor') or 'unknown'}, "
        f"core set aside for the panel: {'yes' if 'isolcpus' in cmdline else 'no'}"
        + (f", {int(temp) / 1000:.0f} C" if temp.isdigit() else ""),
    ]


def percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p))] if s else 0.0


def _setup():
    """A runner with the starter village, feeding a player with no panel."""
    from . import config

    # Before anything else is imported: every store takes its folder from here.
    config.DATA_DIR = Path(tempfile.mkdtemp(prefix="pixel-pusher-bench-"))
    config.MEDIA_DIR = config.DATA_DIR / "media"

    from .display import Player
    from .matrix.base import MatrixDisplay
    from .scene.runner import SceneRunner
    from .sprites import SpriteStore
    from .world import WorldStore, create_village

    class NullMatrix(MatrixDisplay):
        backend = "none"
        times: list[float] = []

        def set_image(self, image):
            image.tobytes()
            self.times.append(time.perf_counter())

        def set_brightness(self, brightness): ...
        def get_brightness(self): return 100
        def clear(self): ...

    class Screen:  # the only settings the compositor reads here
        content_size = (64, 64)
        weather_lat = weather_lon = 0.0
        weather_unit = "celsius"

    matrix = NullMatrix()
    sprites, worlds = SpriteStore(), WorldStore(config.DATA_DIR)

    def make(size, clock="20:00", weather="rain", player=None):
        screen = Screen()
        screen.content_size = size
        runner = SceneRunner(player or Player(matrix), None, screen, sprites=sprites, worlds=worlds)
        scene = runner.scene = create_village(worlds, sprites, size)
        scene.enabled = True
        scene.widgets[0].config.update(clock=clock, weather=weather)
        return runner, scene

    return make, matrix, config.DATA_DIR


def composite(make, size, clock, weather) -> list[float]:
    runner, scene = make(size, clock, weather)
    runner._world_renderer.ready = runner._world_renderer.layers  # no background warm-up
    for _ in range(3):
        runner.render(scene)
    out, end = [], time.perf_counter() + SECONDS
    while time.perf_counter() < end:
        for st in runner._world_states.values():
            st["last"] -= 0.033  # as if a frame's worth of time had passed
        t = time.perf_counter()
        runner.render(scene).tobytes()
        out.append((time.perf_counter() - t) * 1000)
    return out


async def pacing(make, matrix, size) -> dict[str, list[float]]:
    from .api.routes import _frames_response

    runner, scene = make(size)
    runner._player.start()
    await runner.start()
    matrix.times.clear()
    for _ in range(200):  # a slow Pi needs a while to prepare the map
        await asyncio.sleep(0.1)
        if len(matrix.times) > 20:
            break
    gaps: dict[str, list[float]] = {}
    previews: list[float] = []

    async def edit():
        while True:
            t = time.perf_counter()
            async with runner.preview_lock:
                await asyncio.to_thread(_frames_response, await runner.render_animation_live(scene))
            previews.append((time.perf_counter() - t) * 1000)
            await asyncio.sleep(0.25)

    for label, load in (("panel alone", None), ("while editing in the browser", edit)):
        task = asyncio.create_task(load()) if load else None
        matrix.times.clear()
        await asyncio.sleep(PACE_SECONDS)
        times = list(matrix.times)
        gaps[label] = [(b - a) * 1000 for a, b in zip(times, times[1:])]
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    gaps["preview"] = previews
    await runner.stop()
    runner._player.shutdown()
    return gaps


def find_engine() -> Path | None:
    native = Path(__file__).resolve().parents[2] / "native" / "engine"
    places = (native / "dist" / "pixel-engine", native / "target" / "release" / "pixel-engine")
    return next((p for p in places if p.is_file()), None)


async def engine(make, folder: Path, program: Path, size) -> str:
    """The village on a rainy night, played by the engine."""
    from .config import settings
    from .display import Player
    from .matrix.engine import EngineDriver

    settings.matrix_engine_socket = str(folder / "engine.sock")
    settings.matrix_panel_cols = settings.matrix_panel_rows = 64
    settings.matrix_panels_wide, settings.matrix_panels_tall = size[0] // 64, size[1] // 64
    settings.matrix_orientation, settings.matrix_panel_map = 0, []
    driver = EngineDriver()
    process = subprocess.Popen(
        [program, "--panel", "none", "--config", folder / "engine.json", "--socket", settings.matrix_engine_socket],
        stderr=subprocess.DEVNULL,
    )
    runner, _ = make(size, player=Player(driver))
    runner._player.start()
    await runner.start()

    async def next_numbers() -> tuple[float, dict, int]:
        """As soon as there are new ones."""
        before = driver.status()["frames"]
        while driver.status()["frames"] == before:
            await asyncio.sleep(0.005)
        ticks = _read(f"/proc/{process.pid}/stat").rsplit(")", 1)[1].split()[11:13]
        return time.perf_counter(), driver.status(), sum(map(int, ticks))

    async def measure() -> str:
        while not (driver.scene_status() or {}).get("worlds"):
            await asyncio.sleep(0.05)
        await next_numbers()
        t0, first, cpu0 = await next_numbers()
        await asyncio.sleep(PACE_SECONDS)
        t1, last, cpu1 = await next_numbers()
        cpu = (cpu1 - cpu0) / os.sysconf("SC_CLK_TCK") / (t1 - t0) * 100
        return f"{last['draw_ms']:.2f} ms per picture   {(last['frames'] - first['frames']) / (t1 - t0):.1f} fps   {cpu:.0f}% of one core"

    try:
        return await asyncio.wait_for(measure(), 60)
    except TimeoutError:
        return f"didn't work: {driver.status()['problem'] or 'no scene'}"
    finally:
        await runner.stop()
        runner._player.shutdown()
        process.terminate()
        process.wait()


def main() -> None:
    import shutil

    t = time.perf_counter()
    make, matrix, folder = _setup()
    try:
        print("\n".join(machine()))
        print(f"start-up  {time.perf_counter() - t:.1f} s to load the code\n")
        print("Drawing one frame of the village, ms (typical / slowest 1%)")
        looks = (("noon, clear", "12:00", "clear"), ("night, clear", "20:00", "clear"), ("night, rain", "20:00", "rain"))
        print(f"{'':10s}" + "".join(f"{name:>18s}" for name, *_ in looks))
        for size in SIZES:
            cells = []
            for _, clock, weather in looks:
                ms = composite(make, size, clock, weather)
                cells.append(f"{percentile(ms, .5):.1f} / {percentile(ms, .99):.1f}")
            print(f"{size[0]}x{size[1]:<6d}" + "".join(f"{c:>18s}" for c in cells))
        for size in (SIZES[0], SIZES[-1]):
            print(f"\nTime between frames on a {size[0]}x{size[1]} panel, night rain, ms")
            gaps = asyncio.run(pacing(make, matrix, size))
            previews = gaps.pop("preview")
            for label, g in gaps.items():
                print(f"  {label:30s} {len(g) / PACE_SECONDS:5.1f} fps   typical {percentile(g, .5):.0f}   "
                      f"slowest 1% {percentile(g, .99):.0f}   worst {max(g, default=0):.0f}")
            print(f"  one editor preview takes {percentile(previews, .5):.0f} ms" if previews
                  else f"  an editor preview takes over {PACE_SECONDS:.0f} s")
        if program := find_engine():
            print("\nThe same, played by the engine")
            for size in SIZES:
                name = f"{size[0]}x{size[1]}"
                print(f"  {name:10s}{asyncio.run(engine(make, folder, program, size))}")
        pages = _read("/proc/self/statm").split()
        if pages:
            print(f"\nmemory    {int(pages[1]) * os.sysconf('SC_PAGE_SIZE') / 1e6:.0f} MB")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
