# Music mode

Music mode is a **per-scene** setting. A scene shows as designed; the moment a
track starts playing (from whichever Music source is on), the panel crossfades
into a fullscreen music view, and fades back when playback stops.

```
 scene (clock, sprite, …)  ──crossfade──▶  album art, cropped to fill the panel
                                            + waveform bars (optional)
                           ◀──crossfade──   + title / artist band (scrolls if long)
```

## Turning it on

- Header ▸ **Music mode** button (desktop), the Music mode card on mobile Home,
  or the checkbox at the top of the scene controls. This is saved with the scene
  immediately, like *Show on panel*.
- The other options live in the scene controls' **Music mode** section and save
  with the scene (Save / Save as):

| Option | Meaning |
|---|---|
| Art style | **Cover**: the art fills the panel, cropped to the panel's aspect (multi-panel walls too). **Spinning disc**: the disc renderer at panel size. **Visualizer**: no art — a slow diagonal gradient in two colours pulled from the album art (its most vivid colour and its average), breathing with the overall level and rippling per band. `viz` picks the flavour; only `gradient` exists so far. |
| Transition | Crossfade in/out, seconds. Between two songs there's none: the last one stays until the next one's art is ready. |
| Show track title & artist | A translucent band at the bottom; text scrolls when it doesn't fit. |
| Waveform | **Off**, **Live audio, else synthesized** (bars follow real levels when a browser is sending them, otherwise a gentle fake spectrum), or **Live audio only**. Colour and height are adjustable. |
| Dim art | Darkens the art so the bars and text read better. |
| Preview music mode in the editor | Renders the music view in the editor even with nothing playing, so you can tune it. The bars in a preview are always made up, also when real audio is coming in. |

The mode needs a Music source (header ▸ Music) so the backend knows what is
playing and has the album art. Any source works: Browser extension, Last.fm,
Plex, VLC.

## Waveform: where the audio comes from

The Pi hears nothing, so a **browser** captures the audio and streams a few
frequency bands to the backend several times a second:

- Header ▸ Music ▸ **Send audio levels for the waveform**. Pick *Shared tab /
  screen audio* (Chromium: tick "Share audio" in the picker) or *Microphone*.
- Needs HTTPS or localhost (the browser's capture rule, same as the screen
  mirror). Otherwise, or when nothing is being sent, the waveform is synthesized.
- Any other program can feed levels too: `POST /api/music/levels` with
  `{"bands": [0..1, …]}` (up to 64 bands). Levels older than 1.5 s expire.

## Where it lives

- `backend/app/scene/model.py` — `default_music()` and `Scene.music`.
- `backend/app/scene/runner.py` — `_music_blend_step()` (the blend, stepped per
  tick toward 1 while a track's art is ready and 0 otherwise), `_music_view()`
  (art / dim / waveform / title), `_music_layout()`, `_draw_waveform()`,
  `_draw_marquee()`.
- `native/engine/draw/src/scene/music.rs` — the same for [the engine](../native/engine/README.md),
  which also plays the editor's preview in the browser. `_music_view()` in
  `backend/app/scene/plan.py` describes the view to it. A change to how it looks has to be
  made in both; `backend/tests/test_engine_scenes.py` compares them pixel by pixel.
- `backend/app/music/levels.py` — the live-level store + `synth_levels()`.
- `frontend/src/components/AudioLevels.jsx` — browser audio capture → bands.
- `frontend/src/hooks/useScene.js` — `MUSIC_MODE_DEFAULTS`, `updateMusic`,
  `setMusicMode`, `musicPreview`.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/music-mode` `{enabled}` | Toggle the active scene's music mode (persisted) |
| POST | `/api/music/levels` `{bands: [...]}` | Live audio levels for the waveform |
| POST | `/api/scene/plan` with `music: true` | Describe the music view of a (possibly unsaved) scene, for the editor's preview |
| POST | `/api/scene/preview?music=1` | The same as a picture, for browsers that can't play previews |

## Performance and flicker

With the engine on, the view moves at up to 60 frames a second and the app only says when
something changes, so the rest of this section is about panels without it.

Rendering a music-mode frame is cheap: under 2 ms at 64×64 on a PC with every
option on (cover + scrolling title + waveform ≈ 0.7 ms, visualizer ≈ 1.6 ms), so
expect roughly 10–25 ms on a Pi 3. What matters more is *how often* and *how
evenly* frames go out:

- **Frame rate** (scene controls ▸ Music mode ▸ Frame rate, default 12 fps) caps
  how often the waveform, marquee and visualizer redraw. (With the engine it's
  only how often live audio levels reach the panel.) The crossfade runs at
  least 20 fps for smoothness. Static views push nothing: identical frames are
  skipped, so a still cover with no title costs the matrix nothing.
- **Fixed-rate pacing.** The compositor sleeps until the next deadline instead
  of a full interval after each render, so a slow tick (a preview request, the
  first render of a new track's art) doesn't stretch the period and then let
  the animation race to catch up.
- **No fade pulsing.** The fullscreen art is kept per track; if the
  album-art cache is cold for a moment (the editor previewing at another size,
  a music widget), the view keeps what it showed instead of fading out and in.
- **The scene behind it rests.** Once the music view is entirely there, the scene is only
  drawn four times a second, so that it's up to date when it's seen again.

If the LEDs themselves flicker (a shimmer in brightness, not our animation),
the matrix refresh thread is being starved. On the Pi:

1. `bash deploy/tune-pi.sh` and reboot — the display driver gets a core to itself. See PI_SETUP.md.
2. Settings ▸ Panel: **Refresh limit** (`MATRIX_LIMIT_REFRESH_RATE_HZ`, e.g. 120)
   so the refresh stays constant under load instead of wobbling with CPU use.
3. Lower **PWM bits** to 8–9 and/or raise **PWM LSB ns** (see the flicker recipe
   in PI_SETUP.md); fewer colour steps = a faster, steadier refresh.
4. Lower the music-mode frame rate to 8–10 and prefer *Cover* over *Spinning
   disc* on a Pi 3 (the disc animates every frame).

In the browser emulator, "full speed then slow" is usually the emulator's own
JPEG/WebSocket stream lagging, not the compositor — the live mirror in the app
is a better judge.
