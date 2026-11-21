# Worlds: maps your sprites live on

A **world** is a tilemap — bigger than the panel if you like — that sprites
walk around on as **NPCs**. A camera follows one of them (the **star**), who
also talks to you: notifications and "say" messages appear in the star's speech
bubble. The other NPCs react silently with their animations.

Sprites are unchanged on their own. Any sprite can still be placed freely in a
scene; only when you set it **On world** does it become an NPC on that map.

```
 Tiled ──zip──▶ Worlds tab ──click──▶ scene: world widget (the camera viewport)
                                           └─ sprite widgets "On world" = NPCs
```

## Quick start

1. Scene editor → **Worlds** tab → **Sample: Top-down** (or **Side view**).
2. Click the sample to place it (it goes under everything else, filling the panel).
3. Add one or more sprites, select each, and set **On world** to the world.
4. Pick a start point, **Wander** or **Stand**, range and speed.
5. Select the world to choose the **Star** (the camera follows it).

The editor preview shows NPCs at their start points; the panel (or the
emulator at :8888) shows them moving.

## Making a map in Tiled

[Tiled](https://www.mapeditor.org/) is a free map editor. Make an
**orthogonal**, fixed-size (not *Infinite*) map, then:

1. *File → Save As…* → **JSON map files (\*.tmj)**. Use *Map → Tile Layer Format → CSV*.
2. Put the `.tmj`, any external tilesets (`.tsj`), and their **PNG** images in one
   folder and **zip it** (subfolders are fine; relative paths are followed but
   must stay inside the zip).
3. Worlds tab → **Upload Tiled zip**.

Limits: zip ≤ 10 MB (≤ 64 files, ≤ 50 MB unpacked), map ≤ 2048 × 2048 px,
tileset images ≤ 4096 px a side. One map per zip. Not supported: infinite,
isometric/hex maps, image-collection tilesets, tile rotation (horizontal and
vertical flips work), animated tiles.

### Conventions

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

Collision is per tile: a tile is solid or it isn't (its exact shape is ignored).
In **side view**, solid tiles are floors and walls: characters stand on top of
them, fall when nothing is underneath, and turn around at walls and ledges
(no jumping or climbing yet). In **top-down**, characters walk in four
directions and never enter solid tiles.

**Looping**: on a looping axis a character walking off one edge appears on the
other, and the camera scrolls forever. On a non-looping axis the camera stops
at the map edge; a map smaller than the viewport is centred.

Paths and camera shots are imported now and used by NPC brains (coming next).

## NPC options (sprite widget → On world)

| Option | Meaning |
|---|---|
| Starts at | A spawn point or spot; empty = the first spawn. A point inside a wall moves to the nearest free tile. |
| Behaviour | **Wander** (random short walks with pauses, within *range* tiles of the start) or **Stand** |
| Speed | Walking speed in pixels per second (default 16) |
| Scale | The sprite's usual whole-number scale. Only the **feet** (bottom-centre of the box) count for collision and depth. |

Saved in the widget as `config.world` (the world widget's id), `config.spawn`
and `config.brain` (`{"base": "wander"|"stand", "wander": {"radius": 6, "pause": [2, 6]}, "speed": 16}`).

**Walk animations**: while moving, an NPC plays `walk`. Top-down sprites can
also have `walk_side` (mirrored for left), `walk_up` and `walk_down`; missing
ones fall back to `walk`, then the idle animation.

**Events**: the sprite's normal triggers still pick the animation. Say,
notification, new track and music make a wandering NPC **stop** and play that
animation where it is, then carry on; value and time triggers only change the
animation while it's standing still.

## Who talks, and music mode

- Notifications, new-track announcements and `POST /api/sprite/say` go to the
  **star** only. `say` with a `widget_id` makes that specific NPC speak.
- If the scene's **music mode** is on, it always wins: when a track plays, the
  whole scene — world and NPCs — fades to the album art, and notifications show
  as the normal banner. With music mode off, the world stays up and NPCs react
  to the music themselves.

## World widget options

| Option | Meaning |
|---|---|
| World | Which imported world |
| Star | The NPC the camera follows and who talks (empty = the first NPC on the world) |
| Camera smoothing | How quickly the camera catches up (higher = snappier) |
| Viewport | The box on the panel the world is drawn into (default the whole panel) |

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/worlds` | `{worlds: [...]}` |
| POST | `/api/worlds` (multipart `file`, optional `name`) | Import a Tiled zip |
| POST | `/api/worlds/sample` (form `view` = `topdown` \| `side`) | Add a built-in sample |
| GET / DELETE | `/api/worlds/{id}` | Details (incl. `spot_points`, `spawn_points`) / delete |
| GET | `/api/worlds/{id}/overview?v=` | The whole map as a PNG |

## Where things live

- `backend/app/world/tiled.py` — the Tiled importer (all upload validation).
- `backend/app/world/store.py` — `WorldStore`: `data/worlds.json` + `data/worlds/<id>/`.
- `backend/app/world/render.py` — pre-renders below/above layers; `crop_view` cuts the camera view (wrap-aware).
- `backend/app/world/sim.py` — `Grid`, `Npc`, `step_npc` (wander, collision, gravity), `step_camera`.
- `backend/app/world/sample.py` — the built-in sample maps.
- `backend/app/scene/runner.py` — `_draw_world` (simulate, draw, bubbles), `_npc_links`, `_world_star`; `_draw_sprite(..., npc=...)`.
- `frontend/src/components/WorldsPanel.jsx`, `SceneControls.jsx` (world + "On world" controls).
- Tests: `backend/tests/test_world_*.py` (`pip install -r backend/requirements-dev.txt`, then `pytest` in `backend/`).

## Coming next (milestone 2)

NPC **brains**: reactions that run a sequence of actions per event — walk to a
named spot, face the viewer, play an animation, speak, wait, move the camera to
a shot — so a song can send everyone to the town square to dance. Paths for
patrols, and pathfinding around obstacles.
