# Sprite Worlds — Milestone 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import a Tiled map as a world, place it in a scene, put sprites on it as NPCs that stand or wander (side view or top-down) with collision, depth, looping and a camera that follows the star — driven by the sprites' existing triggers.

**Architecture:** A new `backend/app/world/` package (Tiled importer, store, layer renderer, movement/camera simulation) that `SceneRunner` calls when a scene has a `world` widget. NPCs are ordinary sprite widgets with `config.world` set; the runner draws them through the existing `_draw_sprite` path in an "NPC mode". Frontend adds a Worlds library tab and world/NPC controls to the scene editor.

**Tech Stack:** Python 3.12, FastAPI, Pillow 11.1, pytest (new, dev only); React + Vite.

**Spec:** `docs/superpowers/specs/2026-11-16-sprite-worlds-design.md` (Milestone 1 only; brains/reactions/paths/shots are M2).

## Global Constraints

- Simulation lives once, in Python on the Pi. No engine code in the browser.
- A sprite widget **without** `config.world` must behave exactly as today (presence, bubble, triggers).
- Worlds render 1:1; NPCs use the sprite widget's whole-number `scale` (1–16). Collision, pathing and depth use the **foot point** (bottom-centre of the sprite box) only.
- World cap **2048×2048 px**. Upload: zip ≤ 10 MB, ≤ 64 entries, ≤ 50 MB uncompressed; only `.tmj/.json/.tsj/.png` read; entry paths must resolve inside the zip root; orthogonal, non-infinite maps only.
- Music mode on → it always wins: world + NPCs fade with the scene; NPCs never ride on top (`presence.music` ignored for NPCs).
- Notification/track/`say` bubbles: **star only** (a `say` with a specific `widget_id` makes that NPC speak). Other NPCs play the event animation silently.
- Events say/notification/track/music **pause** wandering; value/time only change the clip during pauses.
- UI follows DESIGN.md (Signal Board tokens, no emoji icons).
- **Do not commit.** `runner.py`, `routes.py`, `model.py` and others already hold Joshua's uncommitted work; each task ends with a checkpoint (tests green) instead.

## Review Focus

1. External tileset in a subfolder referencing its image with `../` (e.g. `tilesets/a.tsj` → `../img/a.png`) must resolve inside the zip; anything escaping the zip root is rejected → Task 1 test `test_external_tileset_relative_paths` and `test_rejects_path_escape`.
2. Spawn on a solid tile, or a map with no spawns → NPC is placed on the nearest walkable tile; a map with no walkable tile at all → NPC stands still, no crash → Task 4 `test_spawn_moves_to_walkable`, `test_no_walkable_tiles`.
3. Deleted world or deleted sprite still referenced by a scene → world widget draws nothing, NPC sprites fall back to normal sprite drawing / "?" placeholder; no exception → Task 5 `test_missing_world_is_skipped`.
4. Looping world narrower than the viewport → the map repeats across the whole view, not just two copies → Task 3 `test_wrap_tiles_small_world`.
5. A long tick gap (Pi hiccup, dt of seconds) must not tunnel an NPC through a wall → Task 4 `test_large_dt_no_tunnel`.

---

### Task 1: Tiled importer + sample world

**Files:**
- Create: `backend/requirements-dev.txt` (`-r requirements.txt` + `pytest==8.3.4`), `backend/pytest.ini` (`[pytest]\ntestpaths = tests\npythonpath = .`)
- Create: `backend/app/world/__init__.py`, `backend/app/world/tiled.py`, `backend/app/world/sample.py`
- Test: `backend/tests/test_world_tiled.py`

**Interfaces:**
- Produces:
  - `class WorldImportError(ValueError)` — message is shown to the user verbatim.
  - `import_tiled_zip(data: bytes) -> tuple[dict, dict[str, bytes]]` — returns the internal world dict and `{filename: png_bytes}` for tileset images (renamed `ts0.png`, `ts1.png`, …).
  - `sample_zip() -> bytes` — a valid Tiled project zip built in code with Pillow: 32×16 tiles of 8 px, `view=topdown`, `wrap_x=true`, a tileset with grass / wall (has a collision shape) / tree-canopy tiles, a ground layer, an `above` canopy layer, border walls, spawns `a` and `b`, a spot `town_square`, a shot `square`. `sample_zip(view="side")` variant: floor row + two platforms.
  - Internal world dict (also the on-disk `world.json`):
    ```
    {"view": "side"|"topdown", "wrap_x": bool, "wrap_y": bool,
     "tile_w", "tile_h", "cols", "rows",
     "tilesets": [{"file", "firstgid", "columns", "tilecount", "tile_w", "tile_h", "margin", "spacing"}],
     "layers": [{"name", "above": bool, "data": [int gid incl. flip bits, len cols*rows]}],
     "solid": [0|1, len cols*rows],
     "spots": {name: [x, y]}, "spawns": {name: [x, y]},
     "paths": {name: {"points": [[x, y], ...], "closed": bool}}, "shots": {name: [x, y]}}
    ```
- Rules: map JSON = the single `.tmj` (or `.json` with `"type": "map"`); map properties `view`, `wrap_x`, `wrap_y`; tile layer `above=true` → above; layer named `collision` or property `collision=true` → only feeds `solid` (not in `layers`); a tile with `objectgroup` in its tileset `tiles` entry is solid wherever used; point objects: class/type `spawn` → spawns, `shot` → shots, else named → spots; rectangle with class `shot` → its centre; polyline → open path, polygon → closed path (points offset by object x/y). Flip bits `0x80000000|0x40000000|0x20000000` stripped when resolving solidity. Group layers: flatten in order. Unknown/unnamed objects ignored.

- [ ] **Step 1: Install pytest** — `backend/.venv/Scripts/python -m pip install -r backend/requirements-dev.txt` → pytest importable.
- [ ] **Step 2: Write failing tests** in `test_world_tiled.py`, building zips in-test with `zipfile` + Pillow:
  - `test_sample_imports`: `w, imgs = import_tiled_zip(sample_zip())` → `w["cols"] == 32`, `w["view"] == "topdown"`, `w["wrap_x"] is True`, `"ts0.png" in imgs`, `"town_square" in w["spots"]`, `set(w["spawns"]) == {"a", "b"}`, `"square" in w["shots"]`, at least one layer with `above` True, `w["solid"][0] == 1` (border wall).
  - `test_collision_layer_not_drawn`: map with a `collision` layer → no layer named `collision` in `w["layers"]`, its non-zero cells are solid.
  - `test_flipped_gid_is_solid`: wall gid with `0x80000000` set → that cell solid.
  - `test_second_tileset_gid`: tileset 2 (`firstgid` 5) solid tile → solid.
  - `test_external_tileset_relative_paths`: map at root, `tilesets/a.tsj` with `"image": "../img/a.png"` → imports.
  - `test_rejects_path_escape`: tileset image `../../evil.png` → `WorldImportError`.
  - `test_rejects_infinite`, `test_rejects_isometric`, `test_rejects_oversize` (cols*tile_w > 2048), `test_rejects_missing_image`, `test_rejects_no_map`, `test_rejects_not_zip` → each `WorldImportError`.
  - `test_paths_offset`: polyline at object x=16,y=8 with points [(0,0),(8,0)] → `[[16,8],[24,8]]`, `closed` False.
- [ ] **Step 3: Run** `cd backend && .venv/Scripts/python -m pytest tests/test_world_tiled.py -q` → FAIL (module missing).
- [ ] **Step 4: Implement** `tiled.py` and `sample.py`. Resolve zip paths with `posixpath.normpath(posixpath.join(dirname(referrer), ref))`; reject results starting with `..` or `/`. Enforce the Global Constraints limits before parsing (sum of `ZipInfo.file_size`). Image tilesets only (`"image"` key); a tileset without one → `WorldImportError("image-collection tilesets aren't supported")`.
- [ ] **Step 5: Run** the tests → PASS. Checkpoint.

### Task 2: WorldStore

**Files:**
- Create: `backend/app/world/store.py`; export from `world/__init__.py`
- Test: `backend/tests/test_world_store.py`

**Interfaces:**
- Consumes: `import_tiled_zip`, `sample_zip` (Task 1).
- Produces:
  - `@dataclass class World: id: str; name: str; version: int; data: dict; dir: Path` with properties `w_px`, `h_px` and `to_json() -> dict` = `{id, name, version, view, wrap_x, wrap_y, w, h, tile_w, tile_h, spots: [names], spawns: [names], paths: [names], shots: [names], overview_url: f"/api/worlds/{id}/overview?v={version}"}`.
  - `class WorldStore(root: Path = DATA_DIR)`: `add(zip_bytes: bytes, name: str | None) -> World` (raises `WorldImportError`), `get(id: str | None) -> World | None`, `list() -> list[World]`, `delete(id) -> bool`, `tileset_path(world, file) -> Path`. Layout `root/worlds.json` index (id, name, version) + `root/worlds/<id>/world.json` + tileset PNGs. Thread-safe with a `threading.Lock`, atomic index writes (`.tmp` + `replace`), mirroring `SpriteStore`. Name defaults to the map file stem; ids `uuid4().hex[:12]`.
- [ ] **Step 1: Failing tests** with `tmp_path`: add sample → `list()` has 1, `get(id).data["cols"] == 32`, files exist on disk; a fresh `WorldStore(tmp_path)` reloads it; `delete` removes dir + index entry; `add(b"junk")` raises `WorldImportError` and leaves no directory behind.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. Checkpoint.

### Task 3: Layer renderer + wrapped crop

**Files:**
- Create: `backend/app/world/render.py`
- Test: `backend/tests/test_world_render.py`

**Interfaces:**
- Consumes: `World`, `WorldStore.tileset_path`.
- Produces:
  - `class WorldRenderer(store)`: `layers(world) -> tuple[Image.Image, Image.Image]` — (below, above) RGBA at `w_px × h_px`, cached by `(id, version)`, max 2 entries. Honour H/V flip bits (`ImageOps.mirror/flip` on the tile); ignore the diagonal bit.
  - `crop_view(img: Image.Image, x: int, y: int, w: int, h: int, wrap_x: bool, wrap_y: bool) -> Image.Image` — RGBA `w×h`. Non-wrapping axes: area outside the image is transparent. Wrapping axes: coordinates taken modulo the image size and the image repeats as many times as needed.
  - `overview_png(world, renderer, max_side: int = 256) -> bytes` — below+above composited, nearest-neighbour downscale.
- [ ] **Step 1: Failing tests:** sample world `layers()` sizes == (256, 128); a wall tile pixel in `below` equals the wall colour from `sample.py`; at a canopy cell `above` has the canopy colour, and at a non-canopy cell `above` alpha is 0; `crop_view` with x=-4 on non-wrap → left 4 columns transparent; `test_wrap_tiles_small_world`: 10×10 image, view 35×10 wrap_x from x=8 → pixel column `i` equals image column `(8+i) % 10` for all i; flipped-gid tile is mirrored (pixel check on an asymmetric test tile).
- [ ] **Step 2–4:** run → FAIL, implement, run → PASS. Checkpoint.

### Task 4: Movement + camera simulation

**Files:**
- Create: `backend/app/world/sim.py`
- Test: `backend/tests/test_world_sim.py`

**Interfaces:**
- Consumes: world dict (Task 1 format).
- Produces:
  - `class Grid(world: dict)`: `solid(tx: int, ty: int) -> bool` (wraps on looping axes; out of bounds on non-looping axes = solid), `tile_at(px: float, py: float) -> tuple[int, int]`, `nearest_walkable(tx, ty) -> tuple[int, int] | None` (BFS), `w_px`, `h_px`, `wrap_x`, `wrap_y`, `view`.
  - `@dataclass class Npc: x: float; y: float; home: tuple[float, float]; facing: str = "down"; moving: bool = False; vy: float = 0.0; target: tuple[float, float] | None = None; pause_until: float = 0.0`
  - `spawn_npc(grid: Grid, world: dict, spawn: str) -> Npc` — position = named spawn, else named spot, else first spawn, else map centre; snapped to the centre-bottom of `nearest_walkable`; if none, the raw point.
  - `step_npc(npc: Npc, grid: Grid, brain: dict, dt: float, now: float, rng: random.Random, paused: bool) -> None`. `brain` = `{"base": "stand"|"wander", "wander": {"radius": 6, "pause": [2, 6]}, "speed": 16}` (these are the defaults for missing keys). `dt` is capped at 0.1 s and movement is sub-stepped in ≤ 1 px increments with a solid check per sub-step.
    - Top-down wander: when idle and `now >= pause_until`, pick a random 4-direction and 1–3 tiles, as long as the target tile is walkable and within `radius` tiles of `home`; walk; stop at a solid tile or the target; then pause `rng.uniform(*pause)`. `facing` ∈ left/right/up/down.
    - Side view: gravity 96 px/s² when the tile under the foot is not solid (falls until it lands on a solid tile top); wander walks left/right; turns around at a wall or a ledge (no solid tile under the next foot position); `facing` ∈ left/right.
    - `paused=True` or `base == "stand"`: no horizontal movement (gravity still applies in side view); `moving=False`.
    - Positions are wrapped modulo `w_px`/`h_px` on looping axes.
  - `@dataclass class Camera: x: float = 0.0; y: float = 0.0; ready: bool = False`
  - `step_camera(cam: Camera, focus: tuple[float, float], view_w: int, view_h: int, grid: Grid, dt: float, smoothing: float = 0.15) -> tuple[int, int]` — top-left of the view. First call (`ready` False) snaps. Exponential follow (`1 - (1 - smoothing) ** (dt * 30)`). Non-wrap axis: clamp to `[0, size - view]`; if world is smaller than the view on that axis, centre it (negative offset). Wrap axis: no clamp, follow takes the shortest way around the seam.
- [ ] **Step 1: Failing tests** (sample worlds, `random.Random(1)`):
  - `test_wander_never_enters_solid`: top-down, 3000 steps of dt 1/30 → after every step `not grid.solid(*grid.tile_at(npc.x, npc.y - 1))`.
  - `test_wander_stays_in_radius`: radius 2 → tile distance from home ≤ 3 always.
  - `test_side_gravity_lands`: spawn in the air above the floor → after 2 s simulated, foot y is on a floor tile top and `vy == 0`.
  - `test_side_turns_at_ledge`: NPC on a 4-tile platform wandering 20 s never falls off.
  - `test_large_dt_no_tunnel`: NPC next to a wall, target beyond it, one `step_npc(dt=5)` → still on the near side.
  - `test_paused_does_not_move`, `test_stand_does_not_move`.
  - `test_spawn_moves_to_walkable`: spawn point inside a wall → resulting tile not solid. `test_no_walkable_tiles`: all-solid map → `spawn_npc` returns an Npc, `step_npc` runs without error.
  - `test_wrap_position`: wrap_x world, NPC walking right past `w_px` → `0 <= x < w_px`.
  - `test_camera_clamps`: focus at (0,0), view 64×64, non-wrap 256×128 world → (0, 0); focus far right → x == 256-64.
  - `test_camera_centres_small_world`: 32×32 world, 64×64 view → (-16, -16).
  - `test_camera_wrap_no_clamp`: wrap_x, focus x=2 → camera x negative or wrapped (not clamped to 0): assert `cam_x == 2 - 32` after snap.
- [ ] **Step 2–4:** run → FAIL, implement, run → PASS. Checkpoint.

### Task 5: Scene integration (runner + model)

**Files:**
- Modify: `backend/app/scene/model.py:22` — add `"world"` to `WIDGET_TYPES`.
- Modify: `backend/app/scene/runner.py` — `__init__` (accept `worlds=None`, build `WorldRenderer`, `self._world_states = {}`), `set_scene` (drop stale world states), `say`, `_update_signals`, `render`, `_draw_sprite`; new `_draw_world`.
- Test: `backend/tests/test_world_scene.py`

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces / rules:
  - World widget config: `{"world_id", "w", "h", "star": "" (sprite widget id; "" = first NPC on this world), "smoothing": 0.15}`; viewport = `(widget.x, widget.y, w or panel w, h or panel h)`.
  - NPC = sprite widget whose `config.world` names an existing, non-hidden world widget in the scene whose world loads. NPC config: `spawn: ""`, `brain: {...}` (Task 4 defaults). If the world widget is missing → draw the sprite as a normal widget; if it exists but is hidden or its world is gone → draw nothing for it.
  - `self._world_states[widget_id]`: `{"key": (world id, version, frozenset of npc ids), "npcs": {sprite_widget_id: Npc}, "camera": Camera, "last": monotonic}`; rebuilt when the key changes. Live dt = `now - last`.
  - `_draw_world(base, widget, npcs: list[Widget], at_ms) -> None`: below crop → NPC frames (top-down sorted by foot y; side in widget order), drawn via `_draw_sprite(view, npc_widget, at_ms, npc=...)` → above crop → paste view at viewport → then the returned deferred bubbles drawn on `base`. Preview (`at_ms is not None`): fresh NPCs at spawn, no stepping, camera snapped on the star. Calls `_note_anim(33.0, 0)` while any NPC moves or the camera is > 0.5 px from its target.
  - Per NPC per live tick: `clip, text, event = self._sprite_intent(sp, cfg, state, now, False)`; `paused = event in {"say", "notification", "track", "music"}`; then `step_npc`.
  - `_draw_sprite(..., npc: dict | None = None) -> Callable[[], None] | None`. `npc = {"pos": (screen_x, screen_y) top-left of the sprite box, "flip": bool, "walk_clip": str | None, "talks": bool}`. In NPC mode: skip the presence block (`ph = "in"`), use `npc["pos"]`, flip = `npc["flip"]` XOR `cfg.flip`; if `event is None` and `walk_clip` → use it; if `walk_clip` is set and `event in {value, time}` → still walk clip; if not `talks` → `bubble_text = ""`; return a closure that draws the bubble instead of drawing it (non-NPC calls unchanged, return None). The frame cache flip uses `SpriteRenderer.frames(sp, scale, flip)` as today.
  - Walk clip choice (when `moving`): top-down `walk_down`/`walk_up`/`walk_side` by facing, falling back to `walk`; side `walk`; flip = facing == "left" (for `walk_side`/`walk`). Not moving → `None`.
  - `talks` = NPC is the star, or the active `say` was targeted at it (`_SpriteState.say_widget: bool`, set in `say()` when `widget_id` matched).
  - `say(text, widget_id=None)`: without `widget_id`, skip NPCs that aren't their world's star.
  - `render`: skip NPC widgets in the main loop (drawn by their world); never add NPCs to `on_top`. World widget drawn at its list position.
  - `_update_signals` `presenting`: NPCs count only if they are their world's star, and only when `music_up` is False.
- [ ] **Step 1: Failing tests.** Fixture `make_runner(tmp_path, monkeypatch)`: monkeypatch `DATA_DIR`-derived paths (scene path, sprites dir) to `tmp_path`; `SceneRunner(player=Mock(), library=Mock(), settings=<stub with content_size=(64, 64) and the attributes render touches>, sprites=SpriteStore(...), worlds=WorldStore(tmp_path))`. Create a sprite from a generated 2-frame PNG sheet with clips `idle`, `walk`.
  - `test_render_world_smoke`: scene = world widget (sample) + 2 NPC sprite widgets → `runner.render(scene)` returns a 64×64 image whose pixels are not all background.
  - `test_npc_hidden_under_above_layer`: put an NPC's spawn under a canopy tile (custom tiny world) → canopy colour at that pixel.
  - `test_missing_world_is_skipped`: world widget with unknown `world_id` + NPC → render succeeds; NPC with unknown `config.world` widget id renders as a normal sprite at its x/y.
  - `test_say_targets_star_only`: two NPCs, `say("hi")` → only the star's state has `say_until` set; `say("hi", widget_id=other)` → that one.
  - `test_music_mode_hides_npcs`: `_update_signals` with music view up → banner not suppressed even with a star present.
  - `test_plain_sprite_unchanged`: a scene with one non-world sprite (scale 1, anchor top-left, opaque 1st frame) → `_draw_sprite(base, w)` returns `None` and `base.getpixel((w.x, w.y))` is the frame's top-left colour.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run all backend tests** `cd backend && .venv/Scripts/python -m pytest -q` → PASS. Checkpoint.

### Task 6: API + wiring

**Files:**
- Modify: `backend/app/api/routes.py` (after the sprites block, ~line 983), `backend/app/main.py:35,62-63,79`
- Test: `backend/tests/test_world_api.py`

**Interfaces:**
- Consumes: `WorldStore`, `WorldRenderer`, `overview_png`, `sample_zip`.
- Produces: `GET /api/worlds` → `{"worlds": [World.to_json()]}`; `POST /api/worlds` (multipart `file`, optional `name`; reject > 10 MB with 413, `WorldImportError` → 400 with its message); `POST /api/worlds/sample` (form `view`: `topdown`|`side`) → the new world; `GET /api/worlds/{id}` → `to_json()` plus `spot_points`/`spawn_points` dicts; `DELETE /api/worlds/{id}`; `GET /api/worlds/{id}/overview` → PNG, `Cache-Control: public, max-age=31536000` (v in query busts it). 404 for unknown ids. `main.py`: `worlds = WorldStore()`, pass `worlds=worlds` to `SceneRunner`, `app.state.worlds = worlds`.
- [ ] **Step 1: Failing tests** using a bare `FastAPI()` with `app.include_router(router, prefix=<same as main.py>)` and `app.state.worlds = WorldStore(tmp_path)` + a runner stub exposing `_world_renderer`: sample POST → 200 and listed; overview → `image/png`; bad zip → 400 with message; unknown id → 404; delete → gone.
- [ ] **Step 2–4:** FAIL → implement → PASS. Checkpoint.

### Task 7: Scene editor UI

**Files:**
- Modify: `frontend/src/api.js` (worlds methods next to sprites, ~line 150), `frontend/src/hooks/useScene.js` (`newWidget("world")`, `addWorld`), `frontend/src/App.jsx:314-350` (Worlds library tab), `frontend/src/components/MobileShell.jsx:47-80` (WorldsPanel in the editor tab), `frontend/src/components/SceneControls.jsx` (world section; sprite section "On world"), `frontend/src/components/SceneSidebar.jsx:4-18` (label), `frontend/src/components/SceneCanvas.jsx:11` (world is a tile; NPC sprites get no canvas box), `frontend/src/components/Icon.jsx` (a `world` icon in the existing stroke style)
- Create: `frontend/src/components/WorldsPanel.jsx`

**Interfaces:**
- Consumes: Task 6 endpoints.
- Produces:
  - `api.listWorlds()`, `api.uploadWorld(file, name)`, `api.addSampleWorld(view)`, `api.getWorld(id)`, `api.deleteWorld(id)`, `api.worldOverviewUrl(id, v)`.
  - `sc.addWorld(world, cols, rows)` → world widget at (0,0), `config = {world_id, w: cols, h: rows, star: "", smoothing: 0.15}`, inserted **first** in `widgets` (drawn under everything).
  - `WorldsPanel({ worlds, onAddWorld, onChanged, onToast })`: hint linking to Tiled + `docs/WORLDS.md` conventions; upload `.zip`; "Sample world: Top-down / Side view" buttons; thumbs (overview image, `w×h · view · loops`), click to place, delete with confirm. Same markup/classes as `SpritesPanel`.
  - SceneControls, world widget: world select, star select (sprite widgets whose `config.world === sel.id`, "" = first), smoothing slider, read-only spots/spawns list.
  - SceneControls, sprite widget: "On world" select (none + world widgets in the scene). When set: hide position/presence/music-presence controls; show spawn select (spawns, then spots, "" = first spawn), base behaviour (Stand / Wander), wander radius (1–20 tiles), speed (4–64 px/s); bubble + triggers controls stay. Writes `config.world`, `config.spawn`, `config.brain`.
- [ ] **Step 1: Implement.**
- [ ] **Step 2: Build:** `cd frontend && npm run build` → `✓ built`.
- [ ] **Step 3: Browser check** with `npm run dev` (repo root): Worlds tab → "Sample world: Top-down" → click to place → place two sprites → set both "On world" → preview shows the map and both NPCs at their spawns; emulator view (:8888) shows them wandering, walking behind the canopy, camera following the star; switch the star and the camera moves. Repeat with "Side view". Checkpoint.

### Task 8: Docs + end-to-end check

**Files:**
- Create: `docs/WORLDS.md` — what a world is; the Tiled conventions table from the spec (§1) verbatim; how to save as JSON and zip; limits; NPC options (spawn, stand/wander, radius, speed); walk clip names (`walk`, `walk_side`, `walk_up`, `walk_down`); who talks; music-mode rule; the sample worlds; what's coming in M2.
- Modify: `docs/SPRITES.md` (Roadmap → link to WORLDS.md; mention `config.world` in "Widget config").

- [ ] **Step 1: Write the docs.**
- [ ] **Step 2: Full check:** `cd backend && .venv/Scripts/python -m pytest -q` → all pass; `cd frontend && npm run build` → built; on the dev server, push a notification (`POST /api/notifications`) → only the star types it; play music with music mode off → NPCs pause and play their music clip; turn music mode on → the art takes over and the banner shows the notification.
- [ ] **Step 3:** Report results to Joshua (do not commit).
