# Sprite worlds: tilemaps, NPC brains, and a camera

Status: design, awaiting approval (2026-11-16)

## Intent

Pixel Pusher's sprite assistant is one character standing on the panel. The
goal is a **small game engine for the panel**: worlds (tilemaps) bigger than
the screen, populated by NPC characters that live their own little lives
(wandering, walking a route) and **react to real events**: a notification
arrives and the tracked character comes forward and says it; a song starts and
everyone walks to the town square and dances. Pure ambience and personality,
not a game: nobody fights, takes damage, or picks things up.

Sprites stay independent. A sprite can still be placed in any ordinary scene
exactly as today. Only when a scene also contains a world, and the sprite is
put on it, does the sprite become an NPC on that map.

## Goals

- **Worlds** authored in [Tiled](https://www.mapeditor.org/) and imported into
  the app. Both **side view** (walk left/right on solid ground) and **top-down**
  (walk in four directions around obstacles), chosen per world.
- Worlds can be **larger than the panel**. A **camera** follows the selected
  ("star") NPC and never shows past the map edge. Worlds can **loop**
  horizontally and/or vertically so nothing ever walks off and the camera
  scrolls forever.
- **Collision**: solid tiles block movement and pathing.
- **Depth**: tile layers marked "above" draw over characters (walk behind a
  tree, under a roof); in top-down, characters lower on screen draw in front.
- **Multiple NPCs** per world, each with its own behaviour.
- **NPC brains**: a base behaviour (stand, wander, follow a path) plus
  **reactions**: event → a short sequence of actions (walk to a named spot,
  face the viewer, play an animation, speak, wait, move the camera), then back
  to the base behaviour. Events are the ones sprites already understand: say,
  notification, track change, music playing, pushed value, time window.
- **Camera shots**: a reaction can pan the camera to a named spot (the town
  square) and back to the star afterwards.

## Non-goals (for now)

- Combat, health, damage, inventory, items, scores.
- Jumping, ladders, and climbing in side view. Side-view characters walk along
  the floor they're on and drop off ledges; they don't go up.
- Characters colliding with each other (they may overlap).
- Animated tiles, Tiled "infinite" maps, isometric/hex maps, tile rotation
  (horizontal/vertical tile flips are supported), Tiled image-collection tilesets.
- Pixel-exact collision shapes. Collision is per tile: a tile is solid or not.
- More than one world per scene.
- An in-app map editor. That's milestone 3 and gets its own design.

## Anti-goals (failure even if it works)

- Heavy authoring work running on the Pi. Map editing happens in Tiled;
  brain editing is plain form UI. The Pi only simulates and renders.
- Two engines. The simulation exists once, in Python on the Pi. The editor's
  scene preview is already server-rendered, so it shows the real thing.
- Breaking existing scenes or sprites. A sprite widget with no world behaves
  exactly as it does today (presence, bubble, triggers, all unchanged).

## Constraints

- Pi 3 B, Python + Pillow compositor (`scene/runner.py`), 64×64 panel now,
  128×64 next, 256×128 wall later. The tick is adaptive (`_note_anim`).
- Whole-number pixel scale only. Worlds render 1:1 (one map pixel = one
  panel pixel) in v1.
- No auth on the API. A world upload is a **trust boundary** (see Import).
- UI follows DESIGN.md (Signal Board: tokens, no emoji icons).

## Approaches considered

- **A. Everything in-app**: build a World Studio (tileset slicing, layer
  painting, collision, spots, paths) alongside the engine. One tool, but the
  map editor alone is as big as the Sprite Studio.
- **B. Maps in Tiled only**: import Tiled maps; brains/placement in-app. Fast
  and Tiled is a better map editor than we'd build, but it's a separate
  desktop app.
- **C. B first, A later** (**chosen** by Joshua: "just so I can get a test of
  this going"). Build the engine and brains against real Tiled maps now; an
  in-app editor later saves to the same internal format.
- Rejected: running the simulation in the browser as well, for instant
  previews. It means two engines that drift apart.

## The design

### 1. World import (Tiled → internal world)

Upload a **.zip** of a Tiled project: one map saved as JSON (`.tmj`, or `.json`),
its tilesets (embedded, or external `.tsj`), and their images (PNG). TMX/XML is
not accepted; Tiled saves JSON with *File → Save As → JSON map*.

The importer converts it to an internal world stored at
`data/worlds/<id>/` (`world.json` + tileset PNGs) with an index at
`data/worlds.json`, mirroring `SpriteStore`. Validation at the trust boundary:
max zip size and entry count, no path traversal (entry names resolved inside
the target dir), only `.tmj/.json/.tsj/.png` read, image and map dimension
caps (see below), orthogonal maps only, clear error messages for
anything unsupported. The world cap is **2048×2048 px** (256×256 tiles of 8 px),
which keeps the two pre-rendered layers around 32 MB on the Pi 3 B's 1 GB.

**Conventions inside Tiled** (documented in a new `docs/WORLDS.md`):

| Tiled thing | Meaning |
|---|---|
| Map custom property `view` = `side` \| `topdown` | Movement rules (default `topdown`) |
| Map properties `wrap_x`, `wrap_y` (bool) | Looping axes |
| Tile layers, in order | Drawn bottom to top, **below** characters |
| Tile layer property `above` = true | Drawn **over** characters |
| Tile layer named `collision` (or property `collision` = true) | Any non-empty cell is solid; not drawn |
| A tile with any collision shape in Tiled's tile collision editor | That tile is solid wherever it's used |
| Point object with a name (object layer) | A **named spot** (`town_square`, `home`) |
| Point object with class `spawn` and a name | Spawn point an NPC can start at |
| Polyline/polygon object with a name | A **path** (polygon = closed loop) |
| Point or rectangle object with class `shot` and a name | A **camera shot** (camera centres on it) |

In **side view**, "solid" means floor and walls: a character stands on top of
solid tiles and falls when nothing is under its feet.

### 2. Scene integration

- New widget type **`world`** in `WIDGET_TYPES`. Config: `world_id`, the
  viewport box (`x, y, w, h`, default the whole panel), `star` (the sprite
  widget id the camera follows), camera smoothing. Drawn at its place in
  widget order, like every other widget.
- A **sprite widget** gains `config.world` (the world widget's id, or empty).
  Empty = today's behaviour, untouched. Set = the sprite is an NPC on that
  world: its scene `x/y` are ignored; it has `spawn` (a spawn/spot name or a
  tile coordinate) and a `brain` (below). Presence (leave/return) does not
  apply to NPCs; the camera decides what's visible.
- NPCs are drawn by the world's draw pass, not their own widget slot:
  below-layers, then NPCs (top-down: sorted by foot y; side: in widget order),
  then above-layers. Speech bubbles are drawn after, in panel space, next to
  the NPC's on-screen position, reusing `draw_bubble` and the typewriter.
- The existing clip choice (`_sprite_intent`, the trigger list) still decides
  the **animation** when the brain isn't asking for one. So in milestone 1, before
  brains exist, a wandering NPC already dances when music plays and talks
  notifications, using the triggers the sprite widget already has.
- **Music mode** (Joshua's rule): if the scene's music mode is on, it **always
  wins** — when a track plays the scene, world and NPCs included, fades to the
  music view as today, and NPCs never ride on top of it (`presence.music` does
  not apply to them). The banner then shows notifications over the art, the
  existing "sprite hidden → banner" rule. If music mode is off, the world stays
  up and the NPCs' music triggers/reactions run (the town-square dance).
- **Who talks** (from Joshua: the tracked character "will come on screen and
  talk to the viewer"): notification and `say` bubbles go to the **star only**.
  Other NPCs still play their event animation, silently. `POST /api/sprite/say`
  with a `widget_id` makes that specific NPC speak (and, in M2, can move the
  camera to it); without one it targets the star (plus any non-world sprites,
  as today).
- **Triggers vs walking in M1** (builder-check call): the dialogue/emote events
  (say, notification, track, music) **pause** wandering and play their clip in
  place; wandering resumes when the event ends. `value`/`time` triggers only
  replace the idle clip during pauses, so an all-day time window never freezes
  an NPC. M2 reactions replace this rule for NPCs that have reactions.
- **Scale**: NPCs honour the sprite widget's whole-number `scale`. Collision,
  pathing and depth all use the **foot point** only (no body box), so scale only
  changes how the frame is drawn.
- **Notification banner**: the existing rule holds. While a visible sprite (now
  including an on-camera star) presents notifications, the banner is suppressed.

### 3. Movement and camera (engine, `backend/app/world/`)

- Positions are world pixels (floats), the NPC's **foot point** = bottom
  centre of its box. Movement is time-based (px/s per NPC, default ~16), so a
  slow tick changes smoothness, not speed. While anything moves the runner
  requests ~30 fps via `_note_anim`.
- **Top-down**: 4-direction movement; paths via A* on the tile grid (wrap-aware
  on looping axes). Walk clips: `walk_down`, `walk_up`, `walk_side` (mirrored
  for left), falling back to `walk`, then idle.
- **Side view**: left/right along the current floor; gravity when unsupported;
  turn around at walls and (for wandering) at ledges. "Go to a spot" walks
  horizontally toward it and stops as close as it can get. Walk clip `walk`,
  mirrored for direction.
- **Wrap**: positions are taken modulo the world size on looping axes.
- **Camera**: centred on the star with smoothing, clamped to the world on
  non-looping axes (a world smaller than the viewport is centred). A **shot**
  pans to a named shot/spot and holds while the reaction that asked for it is
  running, then pans back to the star. With no star, the camera rests on the
  first `shot`, else the map's top-left.
- **Rendering**: at load, the world's below- and above-layers are pre-rendered
  to two RGBA images. Each tick crops the viewport out of them (up to four
  crops when the view straddles a wrap seam), so per-tick cost is crops +
  pasting a few sprite frames.

### 4. NPC brain (milestone 2)

Stored on the **placed sprite widget** (`config.brain`), consistent with
triggers living on the widget today, so the same character can behave
differently in different scenes.

```json
"brain": {
  "base": "wander",                       // stand | wander | path
  "wander": { "radius": 6, "pause": [2, 6] }, // tiles from spawn; seconds idle between walks
  "path": { "name": "market_loop", "mode": "loop" }, // loop | pingpong
  "speed": 16,                            // px/s
  "reactions": [
    { "event": "notification", "actions": [
        { "do": "camera", "target": "me" },
        { "do": "face", "dir": "viewer" },
        { "do": "say" },                  // no text = the event's text (notification title/message)
        { "do": "wait", "until": "bubble_done" } ] },
    { "event": "music", "actions": [
        { "do": "go_to", "spot": "town_square" },
        { "do": "play", "clip": "dance" } ] }  // a last action holds while the event lasts
  ]
}
```

- **Actions**: `go_to` (spot | path start | `star`), `face` (`viewer` | left |
  right | up | down; `viewer` = the `walk_down`/front frame, else idle), `play`
  (clip, optional seconds), `say` (text or the event's text), `wait` (seconds |
  `bubble_done`), `camera` (`me` | a shot/spot name | `star`), `return`
  (walk back to where the reaction started).
- **Lifecycle**: when an event starts, the matching reaction runs its actions in
  order; the last action holds while the event is still happening. When the
  event ends, the NPC finishes the current action's step, then resumes its base
  behaviour from where it is (the camera returns to the star). A
  higher-priority event (same ranking as today: say › notification › track ›
  music › value › time) pre-empts a lower one; the lower one restarts when the
  higher finishes, if its event is still happening.
- **Crowding**: several NPCs sent to one spot each take the nearest free
  walkable tile around it, so a town-square dance spreads out instead of stacking.
- A reaction with no `say` but a notification event still shows the bubble on
  the star only if the star's sprite bubble options say so (today's rule).

### 5. UI (in-app)

- **Worlds** tab in the scene editor sidebar, next to Sprites: upload a Tiled
  zip, list worlds with an overview thumbnail, delete, "place in scene".
- **World widget controls**: world, viewport, star (dropdown of sprite widgets on
  this world), camera smoothing, and a read-only list of the map's spots,
  paths and shots.
- **Sprite widget controls**: "On world: none / <world>"; when on a world:
  spawn (dropdown of spawns/spots), and in M1 a small base-behaviour picker
  (`brain.base` stand/wander, `brain.wander.radius`, `brain.speed`; the first
  slice of `config.brain`). In milestone 2 the full brain editor (base
  behaviour fields + a reactions list, each an event row like today's
  `TriggerRow` with action rows under it).
- Scene preview stays server-rendered: NPCs at their spawns, camera on the star.
  Live behaviour is watched on the panel / emulator mirror (existing ScreenMirror).

### 6. API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/worlds` | list |
| POST | `/api/worlds` (multipart zip, optional name) | import |
| GET / DELETE | `/api/worlds/{id}` | details (size, view, wrap, spots, paths, shots) / delete |
| GET | `/api/worlds/{id}/overview?v=` | the whole map as a PNG thumbnail |

## Milestones

1. **"A test going"**: Tiled import, world widget, below/above layers, collision,
   spawns, star camera follow + clamp, looping, `stand`/`wander` in both views,
   y-sorting, bubbles on NPCs, and existing triggers driving animations. Worlds
   tab + world/sprite widget controls (no brain editor). `docs/WORLDS.md` with
   the Tiled conventions and a tiny sample world for testing.
2. **Brains**: paths, reactions + actions, A* `go_to`, crowding, camera shots,
   brain editor UI.
3. **In-app map editor**: separate brainstorm; saves the same internal format.

## Left to the builder

Module layout inside `backend/app/world/`, A* details, smoothing constants,
runtime state shapes, the exact upload limits, how the sample world is
produced, and tests (an import test against the sample zip, collision/wrap/A*
unit tests, and a render smoke test through `SceneRunner.render`).
