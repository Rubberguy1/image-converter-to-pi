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

## Quick start: the starter village

Scene editor → **Worlds** tab → **Open the starter village**. You get a small
town with a helper (Pip, the star) and five neighbours, saved as the scene
"Village" and running on your local time:

- **They keep a day.** The baker is in before dawn, the angler is on the jetty
  by 05:30, everyone's home by 23:00 and the night watch takes over.
- **Light follows the real sun**: dawn, day, dusk and night for your date and
  location. Lamps and windows come on as it gets dark.
- **The weather is yours too**: rain, storms, snow, fog or cloud when that's
  what it's doing outside.
- **Pip talks to you.** A notification appears in Pip's speech bubble. If Pip is
  asleep indoors, they step outside with a lantern, say it, and go back in.

Set your location in the scene editor's **Weather location** box. Without it the
sky is clear and the days are a typical length. Routines use the Pi's clock, so
check its time zone too (`timedatectl`; `sudo timedatectl set-timezone
America/Chicago`): with the wrong one, people are up at odd hours.

To make it yours, select **Pip** in the layers and pick your own sprite. The
routine, star role and speech stay. Give your sprite a `walk` animation (see
below) so it doesn't slide.

## Quick start: your own scene

1. Scene editor → **Worlds** tab → **Sample: Top-down** (or **Side view**).
2. Click the sample to place it (it goes under everything else, filling the panel).
3. Add one or more sprites, select each, and set **On world** to the world.
4. Pick a start point, **Wander** or **Stand**, range and speed.
5. Select the world to choose the **Star** (the camera follows it), the **Time
   of day**, the **Weather** and the **Camera**.

The editor preview is alive too: everyone goes about their day as on the panel. Select
somebody to see where their speech bubble goes. (Browsers that can't play it show the
start points instead.)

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
| Point object with class `light` | A **lamp**: a pool of light after dark (no name needed) |
| Rectangle object with class `light` | A **window**: the rectangle itself lights up, with a glow around it |

Lights can have these custom properties: `radius` (float, px, default 22),
`color` (default warm `#FFC36B`) and `hours` (string, e.g. `17:00-23:00`; default
all night). A light only shines when it's dark, within its hours.

Collision is per tile: a tile is solid or it isn't (its exact shape is ignored).
In **side view**, solid tiles are floors and walls: characters stand on top of
them, fall when nothing is underneath, and turn around at walls and ledges
(no jumping or climbing yet). In **top-down**, characters walk in four
directions and never enter solid tiles.

**Looping**: on a looping axis a character walking off one edge appears on the
other, and the camera scrolls forever. On a non-looping axis the camera stops
at the map edge; a map smaller than the viewport is centred.

Camera shots are where the camera stops when it tours the map. Paths are
imported now and will be used by NPC brains (coming next).

## NPC options (sprite widget → On world)

| Option | Meaning |
|---|---|
| Starts at | A spawn point or spot; empty = the first spawn. A point inside a wall moves to the nearest free tile. |
| Behaviour | **Wander** (random short walks with pauses, within *range* tiles of the start) or **Stand** |
| Daily routine | Where to be at each time of day (below). Replaces *Starts at* and *Behaviour* once it has a stop. |
| Speed | Walking speed in pixels per second (default 16) |
| Scale | The sprite's usual whole-number scale. Only the **feet** (bottom-centre of the box) count for collision and depth. |

Saved in the widget as `config.world` (the world widget's id), `config.spawn`
and `config.brain` (`{"base": "wander"|"stand", "wander": {"radius": 6, "pause": [2, 6]}, "speed": 16}`).

**Daily routine**: a list of stops, each a time, a named place on the map (spot or
spawn) and what to do there: **wander** around it, **stand**, or go **inside** (it
disappears through the door). NPCs find their own way round walls. Each stop lasts
until the next, and the last one runs past midnight. If the panel restarts at
3am, everyone is already where they should be. Several NPCs sent to one
place spread out. A stop can also name an animation to play while it's there. Saved as
`config.brain.routine`:

```json
"routine": [
  { "at": "08:00", "spot": "market", "do": "stand", "clip": "wave" },
  { "at": "22:30", "spot": "home_helper", "do": "inside" }
]
```

In side view, characters can only walk along the floor they're on, so give them
places on the same level.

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
| Time of day (`clock`) | `real`, `fast` (a whole day every `day_minutes`, to see it all quickly), a fixed `"HH:MM"`, or `off` |
| Weather (`weather`) | `real`, or always `clear` / `cloudy` / `fog` / `rain` / `storm` / `snow`, or `off` |
| Camera (`camera`) | `star`, or `tour`: a live wallpaper that drifts between the map's shots and whoever is out. Both go to the star when it has something to say, and tour while the star is indoors. |
| Camera smoothing | How quickly the camera catches up (higher = snappier) |
| Viewport | The box on the panel the world is drawn into (default the whole panel) |

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/worlds` | `{worlds: [...]}` |
| POST | `/api/worlds` (multipart `file`, optional `name`) | Import a Tiled zip |
| POST | `/api/worlds/sample` (form `view` = `topdown` \| `side`) | Add a built-in sample |
| POST | `/api/worlds/village` | Add the starter village and save it as a scene; returns `{scene, created}`. Asking again returns the one you have. |
| GET / DELETE | `/api/worlds/{id}` | Details (incl. `spot_points`, `spawn_points`) / delete |
| GET | `/api/worlds/{id}/overview?v=` | The whole map as a PNG |

`GET /api/scene` includes `status.worlds`: the time, light and weather in each world,
and where every NPC is and is heading. Useful for bots and dashboards.

Weather comes from [Open-Meteo](https://open-meteo.com/) (no key), and only when
you've set a location and a widget or world uses real weather.

## Where things live

- `backend/app/world/tiled.py` — the Tiled importer (all upload validation).
- `backend/app/world/store.py` — `WorldStore`: `data/worlds.json` + `data/worlds/<id>/`.
- `backend/app/world/render.py` — pre-renders below/above layers; `crop_view` cuts the camera view (wrap-aware).
- `backend/app/world/sim.py` — `Grid`, `Npc`, `step_npc` (wander, collision, gravity), `find_path` (A*), `step_camera`.
- `backend/app/world/routine.py` — daily routines: which stop is in force, walking there, going indoors.
- `backend/app/world/ambience.py` — the clock, sun height, light colour, lamps and weather. Stateless.
- `backend/app/world/sample.py` — the built-in sample maps.
- `backend/app/world/village.py` — the starter village: map, characters and routines, all drawn in code.
- `backend/app/scene/runner.py` — `_draw_world` (simulate, draw, bubbles), `_npc_links`, `_world_star`; `_draw_sprite(..., npc=...)`.
- `frontend/src/components/WorldsPanel.jsx`, `SceneControls.jsx` (world + "On world" controls).
- Tests: `backend/tests/test_world_*.py` (`pip install -r backend/requirements-dev.txt`, then `pytest` in `backend/`).

## Coming next (milestone 2)

NPC **brains**: reactions that run a sequence of actions per event — walk to a
named spot, face the viewer, play an animation, speak, wait, move the camera to
a shot — so a song can send everyone to the town square to dance. Paths for
patrols. (Pathfinding, routines and camera tours are done.)
