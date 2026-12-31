import random

from app.world.routine import current_stop, parse_routine, place_npc, step_life
from app.world.sample import sample_zip
from app.world.sim import Grid, find_path
from app.world.tiled import import_tiled_zip


def world_of(art, spots, view="topdown", **kw):
    """A tiny world from text: '#' is solid. Spots are tile coordinates."""
    rows, cols = len(art), len(art[0])
    return {"view": view, "wrap_x": False, "wrap_y": False, "cols": cols, "rows": rows, "tile_w": 8, "tile_h": 8,
            "solid": [int(ch == "#") for row in art for ch in row], "spawns": {}, "shots": {},
            "spots": {n: [c * 8 + 4, (r + 1) * 8] for n, (c, r) in spots.items()}, **kw}


def day(*rows, speed=60):
    return {"speed": speed, "wander": {"radius": 1, "pause": [0, 0]},
            "routine": [{"at": at, "spot": spot, "do": do} for at, spot, do in rows]}


def live(npc, grid, world, brain, hour, seconds, paused=False, others=()):
    rng, stop = random.Random(1), None
    for i in range(int(seconds * 30)):
        stop = step_life(npc, grid, world, brain, hour, 1 / 30, i / 30, rng, paused, others)
        if grid.view != "side":
            assert not grid.solid(*grid.tile_at(npc.x, npc.y - 1))
    return stop


MAZE = ["#########",
        "#...#...#",
        "#.#.#.#.#",
        "#.#...#.#",
        "#########"]


def test_routine_drops_junk_and_sorts():
    stops = parse_routine({"routine": [{"at": "22:00", "spot": "home", "do": "inside"}, {"at": "7:30", "spot": "shop"}, None, 5,
                                       {"at": "25:00", "spot": "x"}, {"at": "noon", "spot": "x"}, {"at": "09:00"},
                                       {"at": "10:00", "spot": "park", "do": "fly"}]})
    assert [(s.at, s.spot, s.do) for s in stops] == [(450, "shop", "wander"), (600, "park", "wander"), (1320, "home", "inside")]
    assert parse_routine({"routine": "nonsense"}) == [] and parse_routine(None) == []


def test_last_stop_runs_past_midnight():
    stops = parse_routine(day(("07:00", "a", "stand"), ("22:00", "b", "inside")))
    assert current_stop(stops, 3.0).spot == "b"
    assert current_stop(stops, 7.0).spot == "a"
    assert current_stop(stops, 21.99).spot == "a"
    assert current_stop(stops, 22.0).spot == "b"


def test_path_goes_round_walls():
    grid = Grid(world_of(MAZE, {}))
    path = find_path(grid, (1, 3), (7, 3))
    assert path[-1] == (7, 3) and not any(grid.solid(*t) for t in path)
    steps = [(1, 3), *path]
    assert all(abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 for a, b in zip(steps, steps[1:]))
    assert len(path) == 14  # up, across, down, across, up, across, down: no shorter way


def test_path_uses_the_seam_on_a_looping_map():
    world = world_of(["." * 20], {}, wrap_x=True)
    world["wrap_x"] = True
    assert find_path(Grid(world), (1, 0), (18, 0)) == [(0, 0), (19, 0), (18, 0)]


def test_unreachable_goal_gets_as_close_as_it_can():
    grid = Grid(world_of(["....#..", "....#.."], {}))
    assert find_path(grid, (0, 0), (6, 0))[-1] == (3, 0)
    assert find_path(grid, (3, 0), (6, 0)) == []


def test_path_search_is_bounded():
    grid = Grid(world_of(["." * 120 + "#."] * 120, {}))
    assert find_path(grid, (0, 0), (121, 119), budget=300)  # gives up early, but still heads that way


def test_walks_to_its_next_stop_and_goes_in():
    world = world_of(MAZE, {"shop": (1, 3), "home": (7, 3)})
    grid, brain = Grid(world), day(("08:00", "shop", "stand"), ("18:00", "home", "inside"))
    npc = place_npc(grid, world, "", brain, 9.0)
    assert (npc.x, npc.y) == (12, 32) and npc.arrived and not npc.inside
    assert live(npc, grid, world, brain, 18.0, 0.5) is None and npc.moving  # on the way
    assert live(npc, grid, world, brain, 18.0, 5).spot == "home"
    assert (npc.x, npc.y) == (60, 32) and npc.inside and not npc.moving
    live(npc, grid, world, brain, 8.0, 0.1)
    assert not npc.inside  # morning: out again


def test_restart_at_night_finds_people_already_home():
    world = world_of(MAZE, {"shop": (1, 3), "home": (7, 3)})
    npc = place_npc(Grid(world), world, "", day(("08:00", "shop", "stand"), ("18:00", "home", "inside")), 3.0)
    assert npc.inside and (npc.x, npc.y) == (60, 32)


def test_an_event_pauses_the_walk_and_it_resumes():
    world = world_of(MAZE, {"shop": (1, 3), "home": (7, 3)})
    grid, brain = Grid(world), day(("08:00", "shop", "stand"), ("18:00", "home", "stand"))
    npc = place_npc(grid, world, "", brain, 9.0)
    live(npc, grid, world, brain, 18.0, 0.5)
    here = (npc.x, npc.y)
    live(npc, grid, world, brain, 18.0, 2, paused=True)
    assert (npc.x, npc.y) == here and not npc.moving
    live(npc, grid, world, brain, 18.0, 5)
    assert (npc.x, npc.y) == (60, 32)


def test_a_crowd_spreads_out():
    world = world_of(["......."] * 5, {"square": (3, 2)})
    grid, brain, npcs = Grid(world), day(("00:00", "square", "stand")), []
    for _ in range(5):
        npcs.append(place_npc(grid, world, "", brain, 12.0, list(npcs)))
    assert len({(n.x, n.y) for n in npcs}) == 5


def test_side_view_walks_along_the_floor():
    world = world_of(["........", "........", "########"], {"a": (1, 1), "b": (6, 1)}, view="side")
    grid, brain = Grid(world), day(("08:00", "a", "stand"), ("12:00", "b", "stand"))
    npc = place_npc(grid, world, "", brain, 9.0)
    assert live(npc, grid, world, brain, 12.0, 3).spot == "b"
    assert (npc.x, npc.y) == (52, 16)


def test_unknown_spot_falls_back_to_wandering():
    world, _ = import_tiled_zip(sample_zip())
    grid, brain = Grid(world), day(("00:00", "no_such_place", "inside"))
    npc = place_npc(grid, world, "a", brain, 12.0)
    start = (npc.x, npc.y)
    assert live(npc, grid, world, brain, 12.0, 5) is None
    assert not npc.inside and (npc.x, npc.y) != start
