# Roadmap & future plans

A living list of ideas and planned improvements. Nothing here is committed —
it's a place to capture direction. Contributions welcome; open an issue to
discuss before starting something big.

Status key: 🟢 easy · 🟡 medium · 🔴 large · 💡 idea/needs design

## Known issues

Found by going through the whole code base in December 2026, worst first in each
list. Bold ones were checked twice.

**Losing work**

- 🟢 **A late first connection wipes the Pi's scene.** The scene is loaded once, when
  the page opens, and a failure is swallowed. If the Pi answers later, the editor shows
  an empty scene as if it were the real one, and *Show on panel* saves it over the Pi's
  (`frontend/src/hooks/useScene.js`). Fix: load again when the first status arrives, and
  keep Save / Show off until something was loaded.
- 🟡 **Two open devices overwrite each other.** *Show on panel* sends the whole scene as
  that device last saw it (`useScene.js`, `toggle`). Fix: switch it on or off without
  sending the scene, refetch on focus, and refuse stale saves.
- 🟢 **Edits made while a save is running count as saved**, and so does a scene whose
  toggle failed (`useScene.js`, `save`, `toggle`, `markSaved`).
- 🟡 Scenes with a non-Latin name share one file and replace each other
  (`backend/app/scene/model.py`).
- 🟢 The crop window ignores where you dragged the picture for cover / pixel-lock, and a
  click beside it throws the crop away (`CropModal.jsx`, `PixelCropper.jsx`).
- 🟢 Saving Settings puts the brightness back to what it was when the window opened, and
  always claims a restart is needed (`SettingsModal.jsx`).

**The panel**

- 🟢 **Clear, sleep and wake answer 404.** `POST /display/{media_id}` is declared before
  `/display/stop`, `/sleep` and `/wake`, so it takes them (`backend/app/api/routes.py`).
  Clear should also switch the scene off, and the status bar should show the error.
- 🟢 The weather widget freezes the panel while the internet is down
  (`scene/runner.py`): fetch in the background and keep the last value.
- 🟡 A failed self-update is never retried, and the old code keeps running
  (`deploy/update.sh`).
- 🟡 GIF caches are limited by count, not size, and can use up the Pi's memory
  (`scene/runner.py`, `imaging/processor.py`).
- 🟡 Big renders run on the event loop and stall the panel for up to half a second.
- 🟢 WLED mirror mode puts the panel to sleep for good when the music pauses
  (`integrations/wled.py`); a paused Plex counts as playing (`music/plex.py`).
- 🟢 Switching music sync off can leave the art on the panel (`music/poller.py`).
- 🟢 The music source, WLED on/off and brightness are forgotten on restart
  (`settings_store.py`).
- 🟢 Photos with an EXIF rotation come out sideways, transparent PNGs get a solid box,
  and animated WebP / APNG leave trails (`imaging/processor.py`, `library/store.py`).

**The web app and extension**

- 🟢 The extension clears the panel when a page navigates within itself
  (`extension/background.js`).
- 🟢 Screen mirroring freezes when its tab is in the background (`ScreenMirror.jsx`).
- 🟢 Scene undo skips or repeats steps, and the arrow keys stop working after a click on
  the canvas (`useScene.js`, `SceneCanvas.jsx`).
- 🟢 Scene previews can arrive out of order and cost the Pi more than they need to
  (`useScene.js`).
- 🟢 Number fields in the scene, notification and game-server panels fight typing (the
  Sprite Studio's `NumInput.jsx` doesn't: use it there too).
- 🟢 Losing the Pi shows nothing; the header's brightness ignores the keyboard; on the
  phone it sends some 40 requests per drag.

## Display & content

- 🔴 **Custom panel layouts / zones.** *(Mostly there: scenes place images, album art,
  worlds, sprites and text freely, and can be saved by name. Left: GIF and video sources
  per zone on their own schedule.)* Divide the panel into rectangular zones,
  each showing independent content — e.g. on a 64×128, the spinning album disc on
  the top 64×64 and a clock or a second image on the bottom. Design:
  - A *layout* = named zones, each `{x, y, w, h}` in panel pixels + a *source*
    (library image/GIF, music album disc, clock/text, or blank).
  - Replace the single-content player with a **compositor**: each render tick,
    sample every zone's current frame (each source animates on its own timer) and
    paste it at the zone's position into the full panel buffer.
  - Zone sources reuse the existing renderers (`render_to_frames`,
    `render_disc_frames`) targeted at the zone size — the true-circle disc fix
    already makes the album disc drop into any zone cleanly.
  - UI: a layout editor (drag/resize zones on a grid, assign a source to each),
    saved as named layouts you can switch between.
  - Good first step: a fixed "split" layout (2 zones) for the 64×128 case before
    the full drag-and-drop editor.
- 🟢 **Scrolling text.** Text, clock and weather widgets exist; long text doesn't scroll.
- 🟡 **Playlists & scheduling.** Queue multiple images/GIFs with per-item durations;
  schedule what shows by time of day (e.g. clock in the morning, art in the evening).
- 🟡 **Transitions & effects.** *(Music mode fades.)* Crossfade / wipe / slide between items instead of a
  hard cut. Optional per-item effects.
- 🟢 **Per-item playback speed** for GIFs (slow-mo / speed-up).
- 💡 **Video clip support.** Short MP4 → frames pipeline (careful with size/CPU).
- 💡 **Live drawing / pixel-art editor** in the browser, pushed straight to the panel.
- 🔴💡 **Retro "arcade mode" (GBA/SNES/NES at 60fps).** A *separate* program on the
  Pi (not the web app — 60fps can't stream over HTTP): a libretro frontend
  (mGBA/snes9x) that opens the RGBMatrix with the app's saved panel config and
  pushes each emulated frame, with a USB/Bluetooth gamepad. Realities:
  - Native 1:1 needs many panels — SNES/NES 256×240 ≈ 4×4 = 256×256 (16× 64×64,
    16px letterbox); GBA 240×160 ≈ 4×3 with a border. 64×32 panels tile SNES
    256×224 exactly (4×7). This is a big, ~300W+ wall for full native.
  - Needs Pi 4 + Active-3 (parallel chains) and reduced `pwm_bits` (7–8) to hold
    a 100Hz+ refresh while accepting 60fps.
  - Pi 4 emulates these systems at full speed easily; the panel side is the limit.
  - Integrate loosely: the web app could offer a "launch arcade mode" button that
    stops the display service and starts the emulator, sharing panel settings.

## Music sync

- 🟡 **Sync brightness/color to the track** (e.g. dim during quiet passages) via
  Last.fm/Spotify audio features or Plex metadata.
- 🟡 **Spotify provider.** Add Spotify Web API alongside Plex/VLC/Last.fm.
- 🟢 **Configurable spin speed / direction from the UI** (currently `.env` only).
- 💡 **Beat-reactive spin** — vary rotation speed with tempo (needs tempo data).
- 💡 **Progress ring** around the album disc showing track position.

## WLED & home automation

- 🟡 **MQTT transport for WLED sync** — instant, event-driven instead of polling.
- 🟡 **Brightness/color/effect mirroring** with WLED (ambient match), not just on/off.
- 🟡 **Home Assistant integration** *(its REST commands can already push values,
  notifications and lines for a sprite)* — expose the panel as an HA device (MQTT
  discovery or a REST endpoint) so it joins scenes/automations.
- 💡 **Multiple WLED devices / groups.**

## Multi-panel & hardware

- 🔴 **Multi-panel walls.** *(The software side is in; untested on a real wall.)* Support chains + parallel chains with a pixel-mapper for
  physical layouts (see [SCALING_PLAN.md](SCALING_PLAN.md)). The config already
  exposes `chain_length`, `parallel`, width/height, and panel type.
- 💡 **Auto power-saving** — dim or sleep on a schedule / ambient light sensor.

## App & platform

- 🟡 **Restore last-shown content** across restarts *(scenes come back; a single image
  or GIF doesn't)*.
- 🟢 **Auth / access control** for the web UI (optional PIN) for shared networks.
- 🟢 **Health/metrics endpoint** *(`/api/status` has some of it)* (refresh rate, CPU temp, current draw estimate).
- 🟡 **Dockerize the emulator dev environment** for one-command local setup.
- 🟢 **More tests** — sprites, worlds and the desktop app are covered and run on every
  push; the imaging pipeline, scenes and the sync coordinators are not.

## Sprites

- 🟡 **Sprite files in the browser** — export and import the desktop app's `.ppsprite`
  files, to back up and share sprites without it.
- 🟡 **More events**: game server online/offline, weather, WLED state.
- 🟢 **Random idle variations** (blink, look around) with weighted picks.
- 🟢 **Renaming an animation updates the scenes** that use it by name.
- 💡 **Sprite-to-sprite conversations** when a scene has two characters.
- 💡 **Drawing in the desktop studio**: touch up single pixels without another program.

## Done ✅

- Desktop Sprite Studio for Linux and Windows ([native/](../native/README.md))
- Sprite Studio: undo, per-frame durations, flip, Aseprite import, and room for sheets
  with tens of thousands of frames
- CI: tests and builds for the backend, the web app and the desktop app
- Named scenes, and panel geometry in Settings

- Image/GIF upload, crop, live preview
- Fit modes: cover / contain / native (1:1) / integer-zoom / stretch
- Animated-GIF preview and playback
- Color-depth (PWM bit-depth) simulation in the preview
- Music album-art sync (Plex / VLC / Last.fm) with spinning-CD effect
- True-circle spinning disc (correct on non-square panels)
- Panel-based geometry (panels wide/tall), orientation, and power/PSU estimate
- Settings menu (panel layout + color/flicker tuning + credentials + WLED), live apply
- Live panel mirror in the music panel
- WLED power sync (panel ↔ lights, HTTP)
- Screen mirror (browser screen capture → WebSocket → panel, live)
- Custom scenes: background + placeable clock / text / weather / value widgets,
  composited persistently on the Pi (visual grid editor)
- Emulator-based dev workflow + `npm run dev` orchestrator + `update.sh`
- FM6126A / panel-type + GPIO / PWM-LSB / refresh tuning (incl. flicker recipe)
- systemd service + one-shot Pi installer
