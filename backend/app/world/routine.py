"""Daily routines: where an NPC is meant to be at this time of day.

A routine lives on the placed sprite, in `config.brain.routine`: a list of stops

    {"at": "07:00", "spot": "market", "do": "wander" | "stand" | "inside", "clip": ""}

At each stop's time the NPC walks to that named spot and does its thing until
the next stop. The last stop of the day carries on past midnight. Without a
routine an NPC behaves exactly as before (wander or stand around its spawn).
Pure logic, like sim.py.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from .sim import DEFAULT_BRAIN, MAX_DT, Grid, Npc, fall, find_path, spawn_npc, step_npc, walk_path, walk_toward

DOINGS = ("wander", "stand", "inside")


@dataclass(frozen=True)
class Stop:
    at: int            # minutes after midnight
    spot: str
    do: str = "wander"
    clip: str = ""     # animation while there ("" = the usual idle)

    @property
    def key(self) -> str:
        return f"{self.at}/{self.spot}/{self.do}"


def parse_hm(text) -> int | None:
    """"HH:MM" → minutes after midnight, or None."""
    try:
        h, m = str(text).split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None


def parse_routine(brain: dict | None) -> list[Stop]:
    """The valid stops, in time order. Scenes are hand-editable JSON, so
    anything malformed is dropped rather than raised."""
    raw = (brain or {}).get("routine")
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        at, spot = parse_hm(s.get("at")), str(s.get("spot") or "").strip()
        if at is None or not spot:
            continue
        do = str(s.get("do") or "wander")
        out.append(Stop(at, spot, do if do in DOINGS else "wander", str(s.get("clip") or "")))
    return sorted(out, key=lambda s: s.at)


def current_stop(stops: list[Stop], hour: float) -> Stop | None:
    """The stop in force at `hour` (0–24): the latest one that has begun, or
    yesterday's last one before the first stop of the day."""
    if not stops:
        return None
    minute = (hour % 24) * 60
    begun = [s for s in stops if s.at <= minute]
    return begun[-1] if begun else stops[-1]


def _spot(world: dict, name: str):
    return (world.get("spots") or {}).get(name) or (world.get("spawns") or {}).get(name)


def _claim(npc: Npc, grid: Grid, world: dict, stop: Stop, others) -> tuple[int, int] | None:
    """The tile to head for. People share a doorway, but anyone staying outside
    takes the nearest tile nobody else has claimed, so a crowd spreads out."""
    pt = _spot(world, stop.spot)
    if pt is None:
        return None
    tile = grid.tile_at(float(pt[0]), float(pt[1]) - 1)
    taken = set() if stop.do == "inside" else {o.goal for o in others if o is not npc and o.goal and not o.inside}
    return grid.nearest_walkable(*tile, avoid=taken) or grid.nearest_walkable(*tile)


def _arrive(npc: Npc, stop: Stop) -> None:
    npc.arrived, npc.path, npc.target, npc.moving = True, [], None, False
    npc.home = (npc.x, npc.y)  # wander around here now
    npc.inside = stop.do == "inside"
    npc.facing = "down" if stop.do != "wander" else npc.facing


def place_npc(grid: Grid, world: dict, spawn: str, brain: dict | None, hour: float, others=()) -> Npc:
    """Where an NPC is when the world loads: already at its current stop (a
    restart at 3am must not find everyone walking home), else its spawn."""
    npc = spawn_npc(grid, world, spawn)
    stop = current_stop(parse_routine(brain), hour)
    if stop is None:
        return npc
    goal = _claim(npc, grid, world, stop, others)
    if goal is not None:
        npc.goal = goal
        npc.x, npc.y = grid.foot_of(*goal)
        _arrive(npc, stop)
        npc.stop = stop.key
    return npc


def step_life(npc: Npc, grid: Grid, world: dict, brain: dict | None, hour: float, dt: float, now: float,
              rng: random.Random, paused: bool, others=()) -> Stop | None:
    """Advance one NPC: follow its routine, or plain wander/stand without one.
    Returns the stop it is at (None while walking there, or with no routine)."""
    brain = brain or {}
    dt = max(0.0, min(MAX_DT, dt))
    if npc.routine_raw is not brain.get("routine"):  # parse once per edit, not once per tick
        npc.routine_raw, npc.stops = brain.get("routine"), parse_routine(brain)
    stop = current_stop(npc.stops, hour)
    if stop is None or _spot(world, stop.spot) is None:
        npc.stop, npc.goal, npc.path, npc.arrived, npc.inside = "", None, [], False, False
        step_npc(npc, grid, brain, dt, now, rng, paused)
        return None

    if npc.stop != stop.key:  # time to be somewhere else
        npc.stop, npc.arrived, npc.inside, npc.target = stop.key, False, False, None
        npc.goal = _claim(npc, grid, world, stop, others)
        npc.path = []
        if npc.goal is not None and grid.view != "side":
            here = grid.tile_at(npc.x, npc.y - 1)
            # Via the middle of its own tile, so every leg runs along one axis.
            npc.path = [here, *find_path(grid, here, npc.goal)]

    if npc.arrived:
        step_npc(npc, grid, {**brain, "base": "wander" if stop.do == "wander" else "stand"}, dt, now, rng, paused)
        return stop
    if fall(npc, grid, dt):
        return None
    if paused:
        npc.moving = False
        return None
    speed = max(1.0, float(brain.get("speed") or DEFAULT_BRAIN["speed"]))
    if npc.goal is None:
        done = True
    elif grid.view == "side":
        done = walk_toward(npc, grid, grid.foot_of(*npc.goal)[0], speed, dt)
    else:
        done = walk_path(npc, grid, speed, dt)
    if done:
        _arrive(npc, stop)
        return stop
    return None
