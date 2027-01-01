# Performance architecture: a native engine and a dedicated OS

Status: phases 1 to 3 built, all waiting for a real Pi. The engine is off until you
switch it on. Rust approved (2026-12-31).

## Intent

The Pi stays the brain. Everything still runs on it: the living world, the
assistant, notifications, music, the web UI. The aim is to get the most out of
that one box: smooth motion, a flicker-free panel, a quick and quiet boot, and
updates that can't leave it broken.

Two pieces get us there, and they don't depend on each other:

1. **An engine**: a small native program that owns the panel and draws every
   frame. Python keeps deciding *what* to show and stops drawing it.
2. **An appliance image**: an SD card image that boots straight into Pixel
   Pusher, joins your wifi, serves the UI, and updates itself safely.

## Recommendation in short

- Run the benchmark on the real Pi first (`python -m app.bench`). It decides how
  urgent the engine is.
- Write the engine in **Rust**, moving one widget at a time. The app keeps
  working after every step. It joins the Rust workspace the desktop Sprite Studio
  started (`native/`).
- Build the image with **rpi-image-gen**, Raspberry Pi's own image tool. Don't
  start with Buildroot, and don't write an OS from scratch.
- For the 256×128 wall, settle how the panels are driven before buying parts.
  That choice affects flicker more than any software here.

## Where we are

### Measured

These numbers are from a **cloud server, not a Pi**. They show which parts are
slow relative to each other. A Pi 3 will be several times slower, and how many
times is exactly what the benchmark is for.

Drawing one frame of the village, typical ms:

| Panel | noon, clear | night, clear | night, rain |
|---|---|---|---|
| 64×64 | 0.3 | 0.5 | 0.6 |
| 128×64 | 0.4 | 0.5 | 0.6 |
| 256×128 | 0.5 | 1.1 | 1.5 |

Other results from the same machine:

| What | Result |
|---|---|
| Music visualizer background, one frame | 0.8 ms at 64×64: more than a whole village frame |
| One editor preview | about 290 ms at 64×64, 560 ms at 256×128 |
| Longest gap between frames with the editor open, before / after the fix below | 292 / 52 ms at 64×64, 373 / 52 ms at 256×128 |
| Memory | 74–88 MB |
| UI download | 362 KB of JavaScript, sent uncompressed (110 KB if compressed) |
| Rust test of an equivalent night-rain frame, 256×128 | 0.12 ms, roughly 12 times faster |

The Rust test used made-up art and no real scene logic, so treat "about 10 times
faster" as a direction, not a promise.

### Fixed along the way

- **The editor froze the panel.** Every edit rendered a preview on the same loop
  that draws the panel. Previews now give the panel a turn after every frame, and
  GIF encoding happens on another thread. Image previews in the library editor are
  rendered off the loop too.
- **A dead internet connection froze the panel** for up to 8 seconds at a time
  while the weather fetch timed out. It now runs in the background.

- **Phase 1** (see [Order of work](#order-of-work)) removed the wait for the network at
  boot, the web app build on the Pi, and saves that a power cut could break. The
  visualizer now takes 0.2 ms instead of 0.8.

### Still in the way

- One Python process does everything. Python runs one thread of its own code at
  a time, so a busy integration can still delay a frame, and a crash takes the
  panel down with it.
- The whole process runs as root, including the web server, because the panel
  needs it. The UI has no login.

## What "every metric" means

| Metric | How we measure it | Target |
|---|---|---|
| Frame time | benchmark, slowest 1% | under 8 ms (half of a 60 fps frame) |
| Smoothness | gaps between frames, slowest 1% | within 2 ms of the intended gap, editor open or not |
| Panel refresh | `MATRIX_SHOW_REFRESH=1` | 150 Hz or more, never under 100 |
| Notification to first pixel | timestamp from request to frame | under 50 ms |
| Power-on to first picture | stopwatch, `systemd-analyze` | under 10 s, without waiting for wifi |
| Recovery from a crash in the web side | kill it and watch | panel never stops |
| Memory | benchmark | under 150 MB in total |
| CPU and heat | `/api/perf`, temperature | no throttling after an hour of night rain |
| SD card writes | `/proc/diskstats` over a day | none unless you change something |
| Failed update | pull the power mid-update | boots the previous version by itself |
| Editor preview | time from edit to picture | under 50 ms, and no Pi CPU at all |

The targets are goals I chose, not predictions. Phase 1 fills in today's Pi
numbers beside them. The one refresh figure already on record is in PI_SETUP.md:
tuning took a Pi 3 from about 98 to 125 Hz.

## The design

```mermaid
flowchart LR
  UI["Browser: UI and live preview<br/>(engine compiled to WebAssembly)"]
  subgraph Pi
    Brain["Brain (Python)<br/>API, library, scenes, notifications,<br/>music, weather, schedules"]
    Engine["Engine (Rust)<br/>world simulation, drawing, light, weather"]
    Refresh["Refresh thread<br/>on its own CPU core"]
  end
  UI <--> Brain
  Brain -- "scenes, events and pictures (socket)" --> Engine
  Engine -- "live mirror, health" --> Brain
  Engine --> Refresh --> Panel["LED panel"]
```

### Who does what

**Brain** (today's Python app, mostly unchanged). Everything that talks to people
or the network. It turns uploads into ready-to-draw pixels, then tells the engine
what should be on screen. In the end it never handles a frame and doesn't need root
(it still runs as root for now, so that switching back stays easy).

**Engine** (new). Everything that happens 30–60 times a second: walking, routines,
speech bubbles, light, rain, blending, and handing frames to the matrix library.
It keeps the panel alive if Python stops. At boot it shows the last scene before Python has
started, or three dim dots if there is none.

Splitting it this way is what makes the targets reachable. Whatever the brain is
doing (fetching, parsing, serving a page, restarting), the engine doesn't wait.

### How they talk

One local socket with small JSON messages, easy to read in a log. They're described in
[native/engine/README.md](../../../native/engine/README.md).

- Pixels follow their JSON line on the same socket. The first plan was files in a
  memory-backed folder, but then both sides have to agree on when to delete them.
- If the brain reconnects, it sends the full current state. Nothing depends on
  having seen earlier messages.
- A scene is sent as layers, and the pictures in it only once. The brain looks ten times a
  second and sends the layers again when one changed. The first plan had separate messages for
  events and weather. One message that always holds the whole scene can't get out of step.
- **What the engine can't draw, Python draws** and sends as a picture when it changes. A clock
  changes once a minute, so that costs almost nothing. Each widget moved to the engine is its
  own small step.

### Which core does what (Pi 3 and Pi 4)

| Core | Job |
|---|---|
| 3 | Panel refresh only: `isolcpus=domain,managed_irq,3 nohz_full=3 rcu_nocbs=3 irqaffinity=0,1,2`, as the matrix library recommends |
| 2 | Engine: simulation and drawing |
| 0–1 | Brain, wifi, everything else |

### One engine, in two places

The world design had a rule: never two engines. This keeps it. The drawing part of
the engine has no knowledge of the Pi, so the same code compiles to WebAssembly and
runs in the editor. Previews become instant, cost the Pi nothing, and match the
panel exactly. The live mirror becomes the panel's real pixels over a WebSocket
instead of a GIF that is re-encoded on every poll.

The Python compositor stays only until the engine matches it, then it's deleted.

### Why Rust

| | For | Against |
|---|---|---|
| **Rust** (recommended) | Fast with no pauses, compiles to WebAssembly, whole classes of crashes ruled out | A second language in the repo |
| C++ | Same language as the matrix library | Memory bugs in a program that runs as root all day |
| Go | Easy to write | Garbage-collector pauses, large WebAssembly files |
| Faster Python (numpy, Cython) | No new language | One process still does everything; no browser preview |

The matrix library is GPL. The app's own code can stay MIT, but a published engine
binary or SD image that includes the library has to follow the GPL's terms. For a
public repo that builds in the open, that mostly means shipping the source.

### Repo layout

```
backend/                  the brain (as today)
  app/matrix/engine.py    connects to the engine and tells it what to show (exists)
native/
  core/                   sprites: slicing, timing, transparency
  studio/                 the desktop Sprite Studio
  engine/                 its own Rust workspace, so a Pi never has to build the Studio
    draw/                 drawing; no files, clock or hardware (exists)
    daemon/               socket, settings, matrix library, health numbers (exists)
    virtual-panel/        pretend panel for tests (exists)
    web/                  `draw` compiled for the browser (exists)
image/                    SD card image definition (rpi-image-gen)
frontend/src/engine/      plays the preview in the browser (exists)
```

The engine doesn't use the Studio's `core` after all. `core` reads sprite files and cuts up
sheets, which brings in image decoding; Python has already done that when the engine gets a
sprite as pixels and timings.

Because `draw` gets the time, the random seed and the state passed in, the same
input always gives the same frame. Tests draw made-up scenes with both the Python and the Rust
version, so "it looks the same" is checked, not judged by eye.

## The panel itself

Faster drawing doesn't reduce flicker. Refresh rate comes from the wiring and the
matrix settings, so it gets its own list, biggest effect first:

1. **More parallel chains, fewer panels per chain.** The library's author suggests
   a 3-output board whenever possible. The Adafruit HAT has one output.
2. **The GPIO4–GPIO18 solder mod** for steadier brightness (already in PI_SETUP.md).
3. **Shorter brightness steps and fewer of them**: `pwm_lsb_nanoseconds`,
   `pwm_bits` and `pwm_dither_bits`.
4. **Separate data and clock slowdown**: newer library settings that can beat the
   single `gpio_slowdown`.
5. **An isolated core**, as above: `deploy/tune-pi.sh`.

A tuning page could try combinations, show the measured Hz, and ask "is this
clean?", in place of the trial and error in PI_SETUP.md.

**For the 256×128 wall**, compare two ways of driving it before buying:

- *Pi 4 + Active-3 board*: the current plan. The library is known to work well on
  the Pi 4.
- *A receiver card* (the kind used in commercial LED walls), fed by the Pi over
  Ethernet. The card does all the refreshing, so the Pi's timing stops mattering.
  From general knowledge, not checked: these need gigabit Ethernet, which rules out
  the Pi 3 B. It would replace only the engine's `panel` part.

About the Pi 5: our docs say to avoid it. The library's README now lists support
for it in one place and says it isn't official in another. Check again before
buying; Pi 4 is the safe choice today.

## A dedicated OS

### Options

| | Boot | Effort to keep up | Verdict |
|---|---|---|---|
| Raspberry Pi OS Lite, tuned | Slowest | None | Where we are; phase 1 improves it |
| **Appliance image with rpi-image-gen** | Quick once trimmed | Low: same packages as Raspberry Pi OS | **Recommended** |
| Buildroot | Quickest | High: we'd own every security update and wifi driver | Later, only if boot time still bothers you |
| Yocto | Quick | Highest | Built for product teams, not one panel |
| Written from scratch | – | – | No: it would need its own wifi, drivers and Python |

I found no trustworthy boot timings for a Pi 3. Tutorials claim 15–35 s for the
stock system and 3–10 s for Buildroot, which is why the table has no numbers.

### What the image does

- **Boots into the panel.** The engine starts early and shows the last scene. Wifi
  and Python follow.
- **Joins your wifi.** With no known network it opens its own hotspot, shows the
  name and a joining QR code *on the panel*, and serves a page to pick your network.
  The hotspot password is random on every device.
- **Serves the UI** at `http://pixelpusher.local`, already compressed, with no Node
  on the Pi.
- **Can't be worn out or corrupted easily.** The system is read-only and logs stay
  in memory. Only your library, scenes and settings are on a writable partition.
- **Updates safely.** There are two copies of the system. An update goes to the
  spare, boots it once as a trial, and switches over only if the engine reports a
  healthy frame. Otherwise the next restart is back on the old one.
- **Is locked down.** The engine is the only part with hardware access. SSH is off
  until you add a key. The UI gets an optional PIN, which matters more once this is
  something other people install.

The tool already has a Pi 3 target and a layout with two read-only systems plus one
data partition (`image-rota`). Raspberry Pi's documentation says every model
supports the trial boot (`tryboot`). **I haven't confirmed that this layout boots on
a Pi 3 B**, so that is the first thing to test, on a spare SD card.

Images would be built by GitHub Actions from this repo. Your current SD card stays
as it is, so going back means swapping cards.

## Order of work

Each phase is useful by itself, and we can stop after any of them.

**Phase 0: stop the freezes.** Done, with the benchmark.

**Phase 1: measure and tune the Pi you have.** Built; the measuring is left.
- [x] Light the panel without waiting for the network. Discord keeps retrying, and
  game servers aren't reported offline when it's the Pi that is.
- [x] Data and clock slowdown and dithering in Settings; `deploy/tune-pi.sh` for the
  isolated core.
- [x] Every save replaces the old file in one step.
- [x] The web app is built by GitHub, downloaded ready-made and sent compressed.
- [x] Faster visualizer; no log line for every request.
- [ ] On the Pi: run the benchmark, record refresh rate and boot time, fill in the
  table above.

**Phase 2: engine takes the panel.** Built, off by default; `deploy/use-engine.sh` switches
it on and goes back by itself if the panel doesn't work.
- *Go if* the panel looks identical, and stopping Python leaves it running.
- [x] Identical, without a Pi: the old and the new way were run through the real matrix
  library on a pretend panel, and every LED got the same brightness.
- [x] The picture, or a GIF, goes on when Python stops, and comes back after a crash of
  the engine.
- [x] Python being busy no longer shows. On a PC, a 25 fps GIF (40 ms per picture) with
  three threads keeping Python busy had gaps of up to 122 ms before and 43 ms with the
  engine.
- [ ] On the Pi: look at it, and compare the refresh rate and flicker with the old way.

**Phase 3: worlds and sprites move into the engine.** These are what's animated
most of the time, so nearly all the gain is here.
- *Go if* the frames match and the frame-time and smoothness targets are met on
  the Pi.
- [x] The frames match. In thousands of made-up scenes, with everything happening that can
  happen in one, every pixel is the same, also with the builds for 64- and 32-bit Pis.
- [x] Smoother, on a PC. The village on a rainy night, on a 64×64 panel:

  | | Pictures per second | Longest gap | Processor, both together |
  |---|---|---|---|
  | Drawn by Python | 26 | 52 ms | 4% of a core |
  | Played by the engine | 60 | 20 ms | 2% of a core |
  | Python, while kept busy by three threads | 6–8 | 385 ms | |
  | Engine, while Python is kept busy | 60 | 20 ms | |
- [x] The village lives on while Python restarts, and nobody has to start over. It comes back
  after a crash of the engine, and is there before Python after a power cut.
- [ ] On the Pi: run `app.bench`, which now measures the engine too, and look at it.

**Phase 4: previews in the browser.** WebAssembly build, live pixel mirror. Built; works
with and without the engine on the Pi.
- *Go if* editing a scene adds no load to the Pi.
- [x] Next to none. The Pi describes the scene and sends what's new in it; the browser
  draws. One edit of the village on a rainy night, on a PC:

  | | Processor time | Sent |
  |---|---|---|
  | Drawn by Python, as an animated GIF | 246 ms | 141 KB |
  | Described, and played by the browser | 1.6 ms | 1.2 KB |

  The first time it's 33 KB for the village, and 125 KB for the drawing code.
- [x] Dragging shows at once and asks the Pi nothing until you stop.
- [x] The same pixels as Python and the engine, in the same made-up scenes.
- [x] The music view too, since the engine plays it (phase 5).
- [x] The live mirror: the panel's real pixels over a WebSocket, in place of a GIF, with the
  engine and without. The browser asks for each picture and gets what changed since the last
  one, at most 30 times a second. A page that nobody looks at costs nothing. On a PC, over
  the village on a rainy night, with the engine: 30 pictures a second, never more than 40 ms
  apart, about 1 KB each; one viewer takes 2.7 % of a core from the app and 0.5 % from the
  engine.

**Phase 5: remaining widgets**, then delete the Python compositor.
- [x] Music mode: the cover, the spinning disc, the visualizer, the bars, the title and the
  crossfade, with every pixel the same as in Python. On a PC, over the village on a rainy
  night, with live audio:

  | | Pictures per second | Longest gap | Processor, both together |
  |---|---|---|---|
  | Cover, drawn by Python for the engine | 12 | 85 ms | 3.2% of a core |
  | Cover, played by the engine | 60 | 18 ms | 2.6% of a core |
  | Visualizer, drawn by Python for the engine | 12 | 85 ms | 4.1% of a core |
  | Visualizer, played by the engine | 60 | 18 ms | 3.0% of a core |
- [ ] Clock, text, weather, value and now-playing widgets. Python draws those and sends a
  picture when they change, which is seldom, so there's little to gain.

**Phase 6: the SD card image.** Can start any time after phase 1. The Pi 3 boot test
comes first.
- *Go if* it survives having its power pulled during an update.

### When the engine is *not* worth it

If a night-rain frame takes under 8 ms on your Pi 3, Python is fast enough for one
or two panels. Then phase 6 will feel like the bigger upgrade and should come first.
The engine becomes necessary for the wall at 60 fps, or if you want the panel to
survive restarts and light up early at boot.

## Risks

| Risk | What we do about it |
|---|---|
| Two languages make the project harder to contribute to | Small engine, plain JSON between the parts, Python still works without the engine until phase 5 |
| The port drifts from the original | Both draw the same scenes in tests on every change, and so does the build for the browser |
| Isolating a core starves the others on a Pi 3 | Measured in phase 1 before anything relies on it |
| The A/B layout doesn't boot on a Pi 3 B | Tested first; the fallback is a read-only system with one copy |
| Work clashes with the Sprite Studio update | Nothing here touches the studio before phase 4 |

## Decisions needed

1. **Benchmark numbers from your Pi.** These settle how urgent the SD card image is.
2. ~~Is Rust in the repo OK?~~ Yes.
3. **Is this Pi only for the panel?** The image takes over the whole SD card.
   Anything else running on it needs to move or be added.
4. **The wall:** Active-3 or receiver card. Only needed before you buy parts.
