import random

from app.world.sim import Camera, Grid, Npc, spawn_npc, step_camera, step_npc

T = 8


def world(rows, view="topdown", wrap_x=False, wrap_y=False, spawns=None, spots=None):
    """'#' = solid, '.' = free."""
    return {"view": view, "wrap_x": wrap_x, "wrap_y": wrap_y, "tile_w": T, "tile_h": T,
            "cols": len(rows[0]), "rows": len(rows),
            "solid": [1 if ch == "#" else 0 for row in rows for ch in row],
            "spawns": spawns or {}, "spots": spots or {}, "paths": {}, "shots": {}, "layers": [], "tilesets": []}


ROOM = world([
    "##########",
    "#........#",
    "#..##....#",
    "#........#",
    "#....#...#",
    "#........#",
    "##########",
], spawns={"s": [12, 12]})

SIDE = world([
    "................",
    "................",
    "....####........",
    "................",
    "................",
    "################",
], view="side", spawns={"air": [44, 4], "floor": [80, 40]})

WANDER = {"base": "wander", "wander": {"radius": 6, "pause": [0.1, 0.5]}, "speed": 24}


def run(npc, grid, brain, seconds, dt=1 / 30, seed=1, check=None):
    rng, now = random.Random(seed), 0.0
    for _ in range(int(seconds / dt)):
        now += dt
        step_npc(npc, grid, brain, dt, now, rng, False)
        if check:
            check(npc)


def foot_tile(grid, npc):
    return grid.tile_at(npc.x, npc.y - 1)


def test_wander_never_enters_solid():
    g = Grid(ROOM)
    npc = spawn_npc(g, ROOM, "s")
    seen = set()

    def check(n):
        assert not g.solid(*foot_tile(g, n))
        seen.add(foot_tile(g, n))

    run(npc, g, WANDER, 100, check=check)
    assert len(seen) > 5  # it actually wandered


def test_wander_stays_in_radius():
    g = Grid(ROOM)
    npc = spawn_npc(g, ROOM, "s")
    home = g.tile_at(npc.home[0], npc.home[1] - 1)
    brain = {**WANDER, "wander": {"radius": 2, "pause": [0.1, 0.2]}}

    def check(n):
        tx, ty = foot_tile(g, n)
        assert max(abs(tx - home[0]), abs(ty - home[1])) <= 3

    run(npc, g, brain, 60, check=check)


def test_side_gravity_lands():
    g = Grid(SIDE)
    npc = spawn_npc(g, SIDE, "floor")
    npc.y = 4.0  # drop it from the sky
    run(npc, g, {"base": "stand"}, 2)
    assert npc.y == 5 * T and npc.vy == 0


def test_side_turns_at_ledge():
    g = Grid(SIDE)
    npc = spawn_npc(g, SIDE, "air")  # lands on the 4-tile platform (row 2)
    run(npc, g, {"base": "stand"}, 1)
    assert npc.y == 2 * T

    def check(n):
        assert n.y == 2 * T

    run(npc, g, WANDER, 20, check=check)


def test_side_spawn_falls_to_floor():
    g = Grid(SIDE)
    npc = spawn_npc(g, SIDE, "floor")
    run(npc, g, {"base": "stand"}, 2)
    assert npc.y == 5 * T


def test_large_dt_no_tunnel():
    w = world(["#######", "#..#..#", "#######"])
    g = Grid(w)
    npc = Npc(x=1 * T + 4, y=2 * T, home=(1 * T + 4, 2 * T))
    npc.target, npc.facing, npc.moving = (5 * T + 4, 2 * T), "right", True
    rng = random.Random(1)
    for i in range(20):
        step_npc(npc, g, WANDER, 5.0, float(i), rng, False)
        assert foot_tile(g, npc)[0] < 3


def test_paused_does_not_move():
    g = Grid(ROOM)
    npc = spawn_npc(g, ROOM, "s")
    start, rng = (npc.x, npc.y), random.Random(1)
    for i in range(300):
        step_npc(npc, g, WANDER, 1 / 30, i / 30, rng, True)
    assert (npc.x, npc.y) == start and not npc.moving


def test_stand_does_not_move():
    g = Grid(ROOM)
    npc = spawn_npc(g, ROOM, "s")
    start = (npc.x, npc.y)
    run(npc, g, {"base": "stand"}, 10)
    assert (npc.x, npc.y) == start


def test_spawn_moves_to_walkable():
    w = world(["#####", "#...#", "#####"], spawns={"s": [4, 4]})  # inside the corner wall
    g = Grid(w)
    npc = spawn_npc(g, w, "s")
    assert not g.solid(*foot_tile(g, npc))


def test_spawn_fallbacks():
    w = world(["#####", "#...#", "#####"], spots={"home": [20, 12]})
    g = Grid(w)
    assert foot_tile(g, spawn_npc(g, w, "home")) == (2, 1)  # named spot
    assert not g.solid(*foot_tile(g, spawn_npc(g, w, "")))  # map centre


def test_no_walkable_tiles():
    w = world(["###", "###"])
    g = Grid(w)
    npc = spawn_npc(g, w, "")
    run(npc, g, WANDER, 2)  # no crash


def test_wrap_position():
    w = world(["........", "########"], view="side", wrap_x=True)
    g = Grid(w)
    npc = Npc(x=60.0, y=T, home=(60.0, T), facing="right")
    npc.target, npc.moving = (60.0 + 24, T), True
    rng = random.Random(1)
    for i in range(60):
        step_npc(npc, g, {**WANDER, "wander": {"radius": 20, "pause": [5, 5]}}, 1 / 30, i / 30, rng, False)
        assert 0 <= npc.x < g.w_px
    assert npc.x < 30  # went over the seam


def test_camera_clamps():
    g = Grid(world(["." * 32] * 16))
    assert step_camera(Camera(), (0, 0), 64, 64, g, 1 / 30) == (0, 0)
    assert step_camera(Camera(), (256, 64), 64, 64, g, 1 / 30) == (256 - 64, 32)


def test_camera_centres_small_world():
    g = Grid(world(["...."] * 4))
    assert step_camera(Camera(), (16, 16), 64, 64, g, 1 / 30) == (-16, -16)


def test_camera_wrap_no_clamp():
    g = Grid(world(["." * 32] * 16, wrap_x=True))
    x, _ = step_camera(Camera(), (2, 64), 64, 64, g, 1 / 30)
    assert x == 2 - 32


def test_camera_follows_smoothly():
    g = Grid(world(["." * 32] * 16))
    cam = Camera()
    step_camera(cam, (100, 64), 64, 64, g, 1 / 30)
    x1, _ = step_camera(cam, (140, 64), 64, 64, g, 1 / 30)
    assert 100 - 32 < x1 < 140 - 32
    for _ in range(200):
        x, _ = step_camera(cam, (140, 64), 64, 64, g, 1 / 30)
    assert x == 140 - 32


def test_camera_wrap_takes_short_way():
    g = Grid(world(["." * 32] * 16, wrap_x=True))  # 256 px wide
    cam = Camera()
    step_camera(cam, (250, 64), 64, 64, g, 1 / 30)  # cam x = 218
    x, _ = step_camera(cam, (4, 64), 64, 64, g, 1 / 30)  # target -28 ≡ 228: move right, not left
    assert x > 218


def test_fall_speed_capped():
    w = world(["...", "..."], view="side", wrap_y=True)  # no floor anywhere: falls forever
    g = Grid(w)
    npc = Npc(x=12.0, y=8.0, home=(12.0, 8.0))
    rng = random.Random(1)
    for i in range(3000):
        step_npc(npc, g, {"base": "stand"}, 0.1, i * 0.1, rng, False)
    assert npc.vy <= 240.0
