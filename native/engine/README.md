# The engine

A small program that owns the LED panel. The app (`backend/`) tells it what to show; the
engine plays animations, lays notifications over them and keeps the panel lit, also while
the app is busy, restarting or gone.

It's optional. Without it, the app drives the panel itself, as always. To try it on a Pi,
see "Trying the engine" in [PI_SETUP.md](../../docs/PI_SETUP.md). Why it exists and what
comes next: [performance architecture](../../docs/superpowers/specs/2026-12-31-performance-architecture.md).

| Folder | What's in it |
|---|---|
| `draw/` | Pictures, animations, the overlay, and how panels are arranged. No files, clock or hardware, so it also builds for the browser. |
| `daemon/` | The program: socket, settings, timing, and the matrix library. |
| `virtual-panel/` | A pretend panel for tests. |

## Building and testing

```bash
cargo test                                   # no hardware or library needed
cargo build                                  # a version without a panel (--panel none)
```

With the real [matrix library](https://github.com/hzeller/rpi-rgb-led-matrix), and the tests
that run the app against the engine:

```bash
./fetch-library.sh && cargo build --features hardware && virtual-panel/build.sh
cd ../../backend && python -m pytest tests/test_engine.py
```

`virtual-panel` is loaded into the engine and stands in for the Pi's pins: it follows every
signal the library sends and works out how bright each LED would be. It shows that the
picture is right, not that a real panel is free of flicker. **On a PC, never run the hardware
build as root without it**: the library writes straight to the memory where a Pi has its pins.

## How the app talks to it

A Unix socket (`/run/pixel-pusher/engine.sock`), one JSON object per line. If it has
`"bytes": N`, N bytes of pixels follow the line. Pictures are RGB, the overlay is RGBA.

| From the app | |
|---|---|
| `content` | `width`, `height`, `durations` (ms per frame) and all frames in a row. Repeats by itself. No durations: blank. `physical: true`: skip the panel map. |
| `overlay` | `width`, `height` and pixels, laid over the content. Without pixels: take it down. It also goes when the connection that set it closes. |
| `brightness` | `value`, 0–100 |
| `map` | `cells`: which panel hangs where, and how it's turned |
| `snapshot`, `health` | Asks for the answers below |
| `restart` | Ends the program so it starts again with new settings (systemd starts it) |

| From the engine | |
|---|---|
| `hello` | On connecting: `protocol`, `version`, `panel`, the `config` it runs with, and a `problem` if the panel can't be used |
| `snapshot` | `width`, `height` and the pixels that are on the panel now |
| `health` | `frames`, `draw_ms`, `refresh_hz`, `lowest_refresh_hz` |

Unknown messages are ignored. An app that connects sends everything again, so nothing depends
on earlier messages.

Settings that need a restart (panel size, wiring, timing) are in `backend/data/engine.json`.
The app writes that file; the engine only reads it, so it can start first. If the app sees
in `hello` that the engine runs with other settings, it asks for a restart.

The engine starts as root to reach the pins and gives that up right after.

## License

The code here is MIT, like the rest of the project. The matrix library is under the GPL,
version 2 or later, so a program built with it may only be passed on under the GPL's terms.
The builds GitHub makes come with both licenses and a pointer to the source.
