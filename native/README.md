# Sprite Studio for the desktop

The Sprite Studio of the web app as a native program for Linux and Windows, written
in Rust. It works without a Pi: open a sprite sheet, slice it, build animations, save
the lot as one `.ppsprite` file. When a Pi is around, it opens sprites from it and
sends them back.

It is one file with nothing to install.

## Get it

Every push that touches this folder builds both programs: open the latest
**Desktop Sprite Studio** run under the repository's *Actions* tab and download
`sprite-studio-linux-x64` or `sprite-studio-windows-x64`. (Downloads from Actions need
a GitHub login, and expire after 90 days.)

- **Windows 10 / 11**: unzip and start `sprite-studio.exe`. The program isn't signed,
  so SmartScreen may ask the first time (*More info*, *Run anyway*).
- **Linux** (x64, glibc 2.28 or newer: Debian 10, Ubuntu 18.10, Fedora 29 and later; X11
  or Wayland): unzip, `chmod +x sprite-studio`, start it.

Or build it (Rust 1.95 or newer, no other libraries needed):

```bash
cd native
cargo build --release
```

The program is then `native/target/release/sprite-studio` (`.exe` on Windows). It also
builds for 64-bit ARM.

### If the window doesn't open

It draws with OpenGL and switches to Vulkan / DirectX 12 by itself when that fails. To
choose: `--renderer gl` or `--renderer wgpu`. Started from a terminal, the Linux version
says what went wrong.

File dialogs on Linux come from `xdg-desktop-portal` or `zenity`, which desktops bring
along. Without either, the app asks for a path instead.

## Use it

Drop an image (PNG, GIF, WebP, BMP) on the window. It is cut into frames by a guess;
**Slice into frames…** sets the real grid. Then add an animation on the right and click
frames in play order, on the sheet or the strip below it.

| Do | How |
|---|---|
| Zoom, pan | wheel or pinch; Space-, middle- or right-drag |
| Crop a region by hand | Regions tool (R), drag on the sheet; arrows nudge, Shift+arrows by 8 px |
| Add frames | Frames tool (F), click |
| Reorder frames | drag them, or Alt+Left / Alt+Right |
| Hold one frame longer | select it, set *hold* (0 = the animation's fps) |
| Mirror | *flip* on the animation |
| Undo, redo | Ctrl+Z, Ctrl+Shift+Z or Ctrl+Y |
| Open, save, save as, close | Ctrl+O, Ctrl+S, Ctrl+Shift+S, Ctrl+W |
| Bigger text | Ctrl and + / - / 0 |
| Aseprite | open its sheet, then *Import Aseprite JSON* (or drop the .json) |

**Raspberry Pi…** takes the address you open Pixel Pusher at (`raspberrypi.local` is
enough). **Send to Pi** updates the sprite it came from, or adds a new one. If someone
changed it there meanwhile, it asks before replacing their version. Which animation
plays for which event is still set in the Pi's scene editor.

For a Pi with a certificate you made yourself ([HTTPS.md](../docs/HTTPS.md), option B),
either trust that certificate on your computer or tick *Accept a self-signed
certificate*, which turns the check off.

The app talks to the address you give it and to nothing else.

## Work on it

- `core/`: the sprite itself, without a window: slicing, frame numbers, timing,
  transparency, Aseprite import, undo, the Pi's JSON and project files. It follows
  `backend/app/sprites/` and `frontend/src/components/studio/spriteGeom.js`; all three
  are tested against [`testdata/sprite-golden.json`](../testdata/sprite-golden.json).
  Change a rule in one and that file tells you about the other two.
- `studio/`: the window (egui). Panels only read the sprite and queue changes, which
  are applied after the frame is drawn; anything slow runs on a thread (`jobs.rs`,
  `sheets.rs`). It redraws only on input or when an animation's next frame is due.

```bash
cd native
cargo run -p sprite-studio -- path/to/sheet.png
```

```bash
cargo test
```

The tests in `studio/tests/ui.rs` click through the real window without a screen. To
also test against a backend: `SPRITE_TEST_SERVER=http://localhost:8000 cargo test -p
sprite-studio --test pi`.

A `.ppsprite` file is a zip: `sprite.json` (the same format as the Pi's API) and the
original sheet images.
