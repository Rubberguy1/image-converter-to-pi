"""World movement + camera. Pure logic (no Pillow), stepped by the scene runner.

Positions are world pixels of an NPC's **foot point**: the bottom-centre of its
sprite box, so the box spans [y - h, y). The tile an NPC stands in is
`tile_at(x, y - 1)`; in side view it is supported when `tile_at(x, y)` (the
tile under the foot line) is solid.
"""
from __future__ import annotations

import heapq
import math
import random
from collections import deque
from dataclasses import dataclass, field

GRAVITY = 96.0         # px/s², side view
MAX_FALL = 240.0       # px/s; a bottomless looping column must not cost more per tick forever
MAX_DT = 0.1           # a long tick gap is simulated as at most this much
DEFAULT_BRAIN = {"base": "wander", "wander": {"radius": 6, "pause": [2, 6]}, "speed": 16}
_DIRS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


class Grid:
    def __init__(self, world: dict) -> None:
        self.view = world.get("view", "topdown")
        self.wrap_x, self.wrap_y = bool(world.get("wrap_x")), bool(world.get("wrap_y"))
        self.cols, self.rows = world["cols"], world["rows"]
        self.tw, self.th = world["tile_w"], world["tile_h"]
        self.w_px, self.h_px = self.cols * self.tw, self.rows * self.th
        self._solid = world["solid"]

    def solid(self, tx: int, ty: int) -> bool:
        if self.wrap_x:
            tx %= self.cols
        elif not 0 <= tx < self.cols:
            return True
        if self.wrap_y:
            ty %= self.rows
        elif not 0 <= ty < self.rows:
            return True
        return bool(self._solid[ty * self.cols + tx])

    def tile_at(self, px: float, py: float) -> tuple[int, int]:
        return math.floor(px / self.tw), math.floor(py / self.th)

    def nearest_walkable(self, tx: int, ty: int, avoid=frozenset()) -> tuple[int, int] | None:
        """The closest free tile, skipping any in `avoid` (tiles others have claimed)."""
        tx, ty = min(max(tx, 0), self.cols - 1), min(max(ty, 0), self.rows - 1)
        seen, q = {(tx, ty)}, deque([(tx, ty)])
        while q:
            x, y = q.popleft()
            if not self.solid(x, y) and (x, y) not in avoid:
                return x, y
            for dx, dy in _DIRS.values():
                n = ((x + dx) % self.cols if self.wrap_x else x + dx, (y + dy) % self.rows if self.wrap_y else y + dy)
                if 0 <= n[0] < self.cols and 0 <= n[1] < self.rows and n not in seen:
                    seen.add(n)
                    q.append(n)
        return None

    def foot_of(self, tx: int, ty: int) -> tuple[float, float]:
        """Foot point standing in the middle of a tile."""
        return tx * self.tw + self.tw / 2, (ty + 1) * self.th

    def wrap(self, x: float, y: float) -> tuple[float, float]:
        return (x % self.w_px if self.wrap_x else x), (y % self.h_px if self.wrap_y else y)


@dataclass
class Npc:
    x: float
    y: float
    home: tuple[float, float]
    facing: str = "down"
    moving: bool = False
    vy: float = 0.0
    target: tuple[float, float] | None = None
    pause_until: float = 0.0
    # Daily routine (see routine.py): which stop it is on, the tiles still to
    # walk to get there, and whether it has gone indoors (not drawn).
    stop: str = ""
    goal: tuple[int, int] | None = None
    path: list = field(default_factory=list)
    arrived: bool = False
    inside: bool = False
    routine_raw: object = None   # the config list `stops` was parsed from
    stops: list = field(default_factory=list)


def spawn_npc(grid: Grid, world: dict, spawn: str) -> Npc:
    spawns, spots = world.get("spawns") or {}, world.get("spots") or {}
    pt = spawns.get(spawn) or spots.get(spawn) or next(iter(spawns.values()), None) or [grid.w_px / 2, grid.h_px / 2]
    px, py = float(pt[0]), float(pt[1])
    tile = grid.nearest_walkable(*grid.tile_at(px, py - 1))
    if tile is not None:
        px, py = grid.foot_of(*tile)
    return Npc(x=px, y=py, home=(px, py), facing="right" if grid.view == "side" else "down")


def brain_settings(brain: dict | None) -> tuple[str, float, float, float, float]:
    """(what it does when left alone, how far from home, how fast, shortest and longest pause)"""
    b = {**DEFAULT_BRAIN, **(brain or {})}
    wander = {**DEFAULT_BRAIN["wander"], **(b.get("wander") or {})}
    lo, hi = (list(wander.get("pause") or [2, 6]) + [6])[:2]
    return (str(b.get("base") or "wander"), max(0.0, float(wander.get("radius", 6))),
            max(1.0, float(b.get("speed") or 16)), float(lo), max(float(lo), float(hi)))


def _tile_dist(a: int, b: int, n: int, wrap: bool) -> int:
    d = abs(a - b)
    return min(d, n - d) if wrap else d


def _remaining(npc: Npc, grid: Grid) -> float:
    """Pixels left to the target along the facing direction (wrap-aware)."""
    dx, dy = _DIRS[npc.facing]
    if dx:
        r = (npc.target[0] - npc.x) * dx
        return r % grid.w_px if grid.wrap_x else r
    r = (npc.target[1] - npc.y) * dy
    return r % grid.h_px if grid.wrap_y else r


def _stop(npc: Npc, now: float, rng: random.Random, lo: float, hi: float) -> None:
    npc.target, npc.moving = None, False
    npc.pause_until = now + rng.uniform(lo, hi)


def _pick_target(npc: Npc, grid: Grid, rng: random.Random, radius: float) -> None:
    tx, ty = grid.tile_at(npc.x, npc.y - 1)
    hx, hy = grid.tile_at(npc.home[0], npc.home[1] - 1)
    dirs = ["left", "right"] if grid.view == "side" else list(_DIRS)
    for _ in range(8):
        name = rng.choice(dirs)
        dx, dy = _DIRS[name]
        dist = rng.randint(1, 4 if grid.view == "side" else 3)
        gx, gy = tx + dx * dist, ty + dy * dist
        if (_tile_dist(gx, hx, grid.cols, grid.wrap_x) > radius
                or _tile_dist(gy, hy, grid.rows, grid.wrap_y) > radius):
            continue
        if grid.view != "side" and any(grid.solid(tx + dx * k, ty + dy * k) for k in range(1, dist + 1)):
            continue
        npc.facing = name
        npc.target = (npc.x + dx * dist * grid.tw, npc.y + dy * dist * grid.th)
        npc.moving = True
        return


def _blocked(npc: Npc, grid: Grid, nx: float, ny: float) -> bool:
    if grid.solid(*grid.tile_at(nx, ny - 1)):
        return True  # wall
    # Side view: no walking off ledges.
    return grid.view == "side" and not grid.solid(*grid.tile_at(nx, ny))


def fall(npc: Npc, grid: Grid, dt: float) -> bool:
    """Side view: drop when nothing is underfoot. True while the NPC is falling."""
    if grid.view != "side" or grid.solid(*grid.tile_at(npc.x, npc.y)):
        return False
    # Sub-step so a fast fall can't pass through a thin floor.
    npc.moving = False
    npc.vy = min(npc.vy + GRAVITY * dt, MAX_FALL)
    left = npc.vy * dt
    while left > 0:
        step = min(1.0, left)
        left -= step
        ny = npc.y + step
        tx, ty = grid.tile_at(npc.x, ny)
        if grid.solid(tx, ty):
            npc.y, npc.vy = float(ty * grid.th), 0.0
            break
        npc.x, npc.y = grid.wrap(npc.x, ny)
    return True


def step_npc(npc: Npc, grid: Grid, brain: dict, dt: float, now: float, rng: random.Random, paused: bool) -> None:
    dt = max(0.0, min(MAX_DT, dt))
    base, radius, speed, lo, hi = brain_settings(brain)

    if fall(npc, grid, dt):
        return

    if paused or base != "wander":
        npc.target, npc.moving = None, False
        return
    if npc.target is None:
        if now < npc.pause_until:
            return
        _pick_target(npc, grid, rng, radius)
        if npc.target is None:
            _stop(npc, now, rng, lo, hi)
            return

    dx, dy = _DIRS[npc.facing]
    left = min(speed * dt, _remaining(npc, grid))
    while left > 0:
        step = min(1.0, left)
        left -= step
        nx, ny = npc.x + dx * step, npc.y + dy * step
        if _blocked(npc, grid, nx, ny):
            _stop(npc, now, rng, lo, hi)
            return
        npc.x, npc.y = grid.wrap(nx, ny)
    if _remaining(npc, grid) <= 1e-6:
        _stop(npc, now, rng, lo, hi)


# --- walking to a place ---
PATH_BUDGET = 4000     # tiles one search may expand; bounds the cost of a tick on a Pi


def _delta(a: float, b: float, size: float, wrap: bool) -> float:
    """Signed distance from a to b, the short way round on a looping axis."""
    return ((b - a + size / 2) % size) - size / 2 if wrap else b - a


def find_path(grid: Grid, start: tuple[int, int], goal: tuple[int, int], budget: int = PATH_BUDGET) -> list[tuple[int, int]]:
    """A* over walkable tiles, wrap-aware; the tiles to step through, without
    `start`. If the goal can't be reached (or the budget runs out) this is the
    way to the closest tile found, so an NPC walks as near as it can get."""
    def h(t):
        return (_tile_dist(t[0], goal[0], grid.cols, grid.wrap_x)
                + _tile_dist(t[1], goal[1], grid.rows, grid.wrap_y))

    came, cost = {start: None}, {start: 0}
    heap = [(h(start), 0, start)]
    best, best_h, n = start, h(start), 0
    while heap and n < budget:
        _, neg_g, cur = heapq.heappop(heap)
        if -neg_g > cost[cur]:
            continue  # stale entry
        n += 1
        if h(cur) < best_h:
            best, best_h = cur, h(cur)
        if best_h == 0:
            break
        for dx, dy in _DIRS.values():
            nx, ny = cur[0] + dx, cur[1] + dy
            if grid.solid(nx, ny):
                continue
            nxt = (nx % grid.cols if grid.wrap_x else nx, ny % grid.rows if grid.wrap_y else ny)
            g = cost[cur] + 1
            if g < cost.get(nxt, 1 << 30):
                cost[nxt], came[nxt] = g, cur
                heapq.heappush(heap, (g + h(nxt), -g, nxt))
    out = []
    while best != start:
        out.append(best)
        best = came[best]
    return out[::-1]


def walk_path(npc: Npc, grid: Grid, speed: float, dt: float) -> bool:
    """Top-down: follow npc.path tile by tile. True once it's finished."""
    left = speed * max(0.0, min(MAX_DT, dt))
    while npc.path:
        wx, wy = grid.foot_of(*npc.path[0])
        dx = _delta(npc.x, wx, grid.w_px, grid.wrap_x)
        dy = _delta(npc.y, wy, grid.h_px, grid.wrap_y)
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            npc.x, npc.y = wx, wy
            npc.path.pop(0)
            continue
        if left <= 0:
            break
        npc.moving = True
        if abs(dx) >= 1e-6:  # one axis at a time, so corners are never cut
            step = min(left, abs(dx))
            npc.facing = "right" if dx > 0 else "left"
            npc.x, npc.y = grid.wrap(npc.x + math.copysign(step, dx), npc.y)
        else:
            step = min(left, abs(dy))
            npc.facing = "down" if dy > 0 else "up"
            npc.x, npc.y = grid.wrap(npc.x, npc.y + math.copysign(step, dy))
        left -= step
    if not npc.path:
        npc.moving = False
        return True
    return False


def walk_toward(npc: Npc, grid: Grid, goal_x: float, speed: float, dt: float) -> bool:
    """Side view: along the floor toward x, stopping at a wall or a ledge.
    True once it's there, or as close as it can get."""
    left = speed * max(0.0, min(MAX_DT, dt))
    while left > 0:
        dx = _delta(npc.x, goal_x, grid.w_px, grid.wrap_x)
        step = min(1.0, left, abs(dx))
        nx = npc.x + math.copysign(step, dx)
        if step < 1e-6 or _blocked(npc, grid, nx, npc.y):
            npc.moving = False
            return True
        npc.facing, npc.moving = ("right" if dx > 0 else "left"), True
        npc.x, npc.y = grid.wrap(nx, npc.y)
        left -= step
    return False


@dataclass
class Camera:
    x: float = 0.0
    y: float = 0.0
    ready: bool = False
    rests: bool = False     # it won't move any more unless the focus does


def _cam_axis(cur: float, focus: float, view: int, size: int, wrap: bool, k: float, snap: bool) -> tuple[float, float]:
    """(where it is now, where it's going)"""
    want = focus - view / 2
    if not wrap:
        want = (size - view) / 2 if size <= view else min(max(want, 0.0), float(size - view))
        return (want, want) if snap else (cur + (want - cur) * k, cur + (want - cur))
    if snap:
        return want, want
    diff = ((want - cur + size / 2) % size) - size / 2  # the short way round the seam
    return cur + diff * k, cur + diff


def step_camera(cam: Camera, focus: tuple[float, float], view_w: int, view_h: int, grid: Grid,
                dt: float, smoothing: float = 0.15) -> tuple[int, int]:
    k = 1.0 - (1.0 - max(0.01, min(1.0, smoothing))) ** (max(0.0, min(MAX_DT, dt)) * 30)
    snap = not cam.ready
    cam.x, to_x = _cam_axis(cam.x, focus[0], view_w, grid.w_px, grid.wrap_x, k, snap)
    cam.y, to_y = _cam_axis(cam.y, focus[1], view_h, grid.h_px, grid.wrap_y, k, snap)
    cam.ready = True
    at = round(cam.x), round(cam.y)
    cam.rests = at == (round(to_x), round(to_y))
    return at
