# The engine

A small program that owns the LED panel. The app (`backend/`) tells it what to show; the
engine plays animations and whole scenes, lays notifications over them and keeps the panel
lit, also while the app is busy, restarting or gone.

It's optional. Without it, the app drives the panel itself, as always. To try it on a Pi,
see "Trying the engine" in [PI_SETUP.md](../../docs/PI_SETUP.md). Why it exists and what
comes next: [performance architecture](../../docs/superpowers/specs/2026-12-31-performance-architecture.md).

| Folder | What's in it |
|---|---|
| `draw/` | Pictures, animations, the overlay, and how panels are arranged. No files, clock or hardware, so it also builds for the browser. |
| `draw/src/scene/` | Scenes: worlds and who lives there, characters, speech bubbles, daylight, weather, music mode. |
| `daemon/` | The program: socket, settings, timing, and the matrix library. |
| `web/` | `draw/` for the web app, which previews scenes with it. |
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
cargo build --release -p pixel-draw --example replay
cd ../../backend && python -m pytest tests/test_engine.py tests/test_engine_live.py tests/test_engine_scenes.py
```

The app can draw scenes too (`SceneRunner.render`), for panels without the engine. `test_engine_scenes.py` makes up scenes, lets things happen in them and compares the
two pixel by pixel, so **a change to how something looks or moves has to be made in both**.
`SCENE_SEEDS=500 SCENE_FIRST=1000` tries 500 other scenes than usual.

### In the browser

The editor's previews are played by this same drawing code, compiled to
`frontend/src/engine/draw.wasm`. That file is in git, because the web app also gets built
where there's no Rust. **After a change to `draw/` or `web/`, build it again** and commit it
(needs [rustup](https://rustup.rs)):

```bash
native/engine/web/build.sh
```

GitHub rebuilds it on every change and fails if the one in git is any different. To compare
its pictures with the app's:

```bash
cd backend && PIXEL_REPLAY=../native/engine/web/replay.mjs python -m pytest tests/test_engine_scenes.py
```

The browser gets a scene from `POST /api/scene/plan`: the same message as below, with a few
things added that `frontend/src/engine/` needs. `backend/app/scene/preview.py` has the rest.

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
| `scene` | A scene to play; see below |
| `brightness` | `value`, 0–100 |
| `map` | `cells`: which panel hangs where, and how it's turned |
| `snapshot`, `health` | Asks for the answers below. `logical: true`: the picture as people see it, not as the panels are wired. To watch the panel, add `after`, the `number` of the last picture: the answer comes when there's another one. That holds up what follows on the same connection, so watch on one of its own. |
| `restart` | Ends the program so it starts again with new settings (systemd starts it) |

| From the engine | |
|---|---|
| `hello` | On connecting: `protocol`, `version`, `panel`, the `config` it runs with, and a `problem` if the panel can't be used |
| `snapshot` | `width`, `height` and the pixels that are on the panel now. If `logical`, also the `number` of the picture. Only that if there was no other one than `after` within a second. |
| `health` | `frames`, `draw_ms`, `refresh_hz`, `lowest_refresh_hz`, and what's going on in the `scene` |
| `refused` | The `reason` a scene makes no sense. The app then draws it itself. |

Unknown messages are ignored. An app that connects sends everything again, so nothing depends
on earlier messages.

### Scenes

The app decides **what** happens: which animation a character plays, what it says, what the
clock reads. It looks ten times a second and only sends what changed. The engine does what
happens **in between**, up to 60 times a second: walking, routines, typing, the camera,
daylight, lamps, rain.

```json
{"type": "scene", "bytes": 81920,
 "parts": [{"key": "sprite/ab12/3", "kind": "sprite", "...": "..."}],
 "layers": [{"kind": "fill", "color": [0, 0, 0]}, {"kind": "world", "map": "map/cd34/1", "people": ["..."]}]}
```

- `layers`, from back to front, is always the whole scene. Kinds: `fill`, `picture` (anything
  the app drew), `sprite`, `world` and `music` (music mode's view, over all before it). The fields are in `draw/src/scene/`.
- `parts` are what the layers use, by name, and only those the engine doesn't have yet. Their
  pixels follow the line in the same order. Kinds: `picture`, `sprite`, `map` and `font`. A
  part no layer uses any more is forgotten.
- Whoever is in the scene before and after a change carries on where they were. That's also
  true when the app restarts, because characters and maps keep their names.
- `music` says what's playing and whether the view should be `up`. The engine fades it in
  and out, turns the disc, scrolls the title and moves the bars. What's entirely behind it
  only moves on four times a second.
- When the app goes away, people stop talking and live on, and the music view fades away.
- The app saves the last scene as `backend/data/engine-scene.bin`, a `scene` message. The
  engine starts with it, so after a power cut there's something to see before the app is up.

### Settings

Settings that need a restart (panel size, wiring, timing) are in `backend/data/engine.json`.
The app writes that file; the engine only reads it, so it can start first. If the app sees
in `hello` that the engine runs with other settings, it asks for a restart.

The engine starts as root to reach the pins and gives that up right after.

## License

The code here is MIT, like the rest of the project. The matrix library is under the GPL,
version 2 or later, so a program built with it may only be passed on under the GPL's terms.
The builds GitHub makes come with both licenses and a pointer to the source.
