import time
from types import SimpleNamespace

import pytest
from PIL import Image

from app.world import ambience as A
from app.world.sim import Grid
from app.world.tiled import import_tiled_zip
from test_world_tiled import simple_zip, tile_layer, tmap


def local(yday=172, offset=0, h=12):
    return SimpleNamespace(tm_yday=yday, tm_gmtoff=offset * 3600, tm_hour=h, tm_min=0, tm_sec=0)


def look(cfg, hour, yday=172, lat=51.5, lon=-0.1, offset=0, code=None):
    return A.ambience(cfg, hour, lat, lon, code, local(yday, offset))


def test_off_means_off():
    assert A.ambience({}, 3.0) is None
    assert A.ambience({"clock": "off", "weather": "off"}, 3.0) is None


# Published sunrise and sunset times (UTC), where the sun's centre is 0.83° below the horizon.
@pytest.mark.parametrize("lat, lon, yday, rise, sets", [
    (51.5, -0.13, 172, 3 + 43 / 60, 20 + 21 / 60),    # London, 21 June
    (51.5, -0.13, 355, 8 + 4 / 60, 15 + 53 / 60),     # London, 21 December
    (41.88, -87.63, 80, 11 + 53 / 60, 24 + 4 / 60),   # Chicago, 21 March
    (-33.87, 151.21, 355, 18 + 41 / 60, 9 + 5 / 60),  # Sydney, 21 December
])
def test_sun_matches_real_sunrise_and_sunset(lat, lon, yday, rise, sets):
    assert A.sun_height(rise, yday, lat, lon, 0) == (pytest.approx(-0.83, abs=1.5), True)
    assert A.sun_height(sets, yday, lat, lon, 0) == (pytest.approx(-0.83, abs=1.5), False)


def test_day_and_night():
    noon, night = look({"clock": "real"}, 12.0), look({"clock": "real"}, 0.5)
    assert (noon.phase, noon.tint, noon.dark) == ("day", (255, 255, 255), 0.0)
    assert night.phase == "night" and night.dark == 1.0
    assert night.tint[2] > night.tint[0]  # moonlit blue
    assert min(night.tint) >= 60          # still readable on LEDs
    assert look({"clock": "real"}, 4.0).phase == "dawn" and look({"clock": "real"}, 20.2).phase == "dusk"


def test_no_location_still_has_a_normal_day():
    for offset in (-6, 0, 9):
        assert look({"clock": "real"}, 12.5, yday=80, lat=0, lon=0, offset=offset).phase == "day"
        assert look({"clock": "real"}, 0.5, yday=80, lat=0, lon=0, offset=offset).phase == "night"


def test_polar_summer_has_no_night():
    assert all(look({"clock": "real"}, h, lat=78.2, lon=15.6).dark == 0 for h in range(24))


def test_clock_modes():
    assert A.world_hour({"clock": "21:30"}) == 21.5
    assert A.world_hour({"clock": "fast", "day_minutes": 4}, now=60) == 6.0
    assert A.world_hour({"clock": "real"}, local=time.struct_time((2026, 6, 1, 7, 45, 0, 0, 152, 0))) == 7.75


def test_weather_codes():
    kinds = {0: "clear", 2: "clear", 3: "cloudy", 45: "fog", 61: "rain", 81: "rain", 73: "snow", 86: "snow", 95: "storm", None: "clear", "x": "clear"}
    assert {c: A.weather_kind(c) for c in kinds} == kinds


def test_live_weather_is_used_only_when_asked():
    assert look({"weather": "real"}, 12.0, code=61).weather == "rain"
    assert look({"weather": "snow"}, 12.0, code=61).weather == "snow"
    assert look({"clock": "real"}, 12.0, code=61).weather == "clear"


def lamp_world(**props):
    objs = [{"class": "light", "x": 16, "y": 12, "point": True,
             "properties": [{"name": k, "value": v} for k, v in props.items()]},
            {"class": "light", "x": 0, "y": 0, "width": 6, "height": 5}]
    world, _ = import_tiled_zip(simple_zip(tmap([tile_layer("g", [1] * 12), {"type": "objectgroup", "objects": objs}])))
    return world


def test_lights_import_without_names():
    lamp, window = lamp_world(radius=10, color="#ff3366cc", hours="18:00-23:00")["lights"]
    assert (lamp["radius"], lamp["color"], lamp["hours"], lamp["w"]) == (10.0, "#3366CC", "18:00-23:00", 0.0)
    assert (window["w"], window["h"], window["color"]) == (6.0, 5.0, "#FFC36B")
    junk = lamp_world(radius="big", color="red")["lights"][0]
    assert (junk["radius"], junk["color"]) == (22.0, "#FFC36B")
    assert lamp_world(radius=9999)["lights"][0]["radius"] == 96.0


def test_lights_keep_hours_and_only_shine_in_the_dark():
    world = lamp_world(hours="18:00-23:00")
    grid = Grid(world)
    on = lambda hour, yday=355: len(A.visible_lights(world, look({"clock": "real"}, hour, yday), 0, 0, 32, 24, grid))  # noqa: E731
    assert (on(12.0), on(20.0), on(2.0)) == (0, 2, 1)  # day · evening · after the lamp's hours


def test_a_lamp_lights_its_surroundings_only():
    world = lamp_world(radius=8)
    amb = look({"clock": "real"}, 0.5)
    lights = A.visible_lights(world, amb, 0, 0, 64, 24, Grid(world))[:1]
    view = Image.new("RGBA", (64, 24), (200, 200, 200, 255))
    out = A.shade(view, lights, amb, 0.0)
    assert sum(out.getpixel((16, 12))[:3]) > sum(out.getpixel((60, 12))[:3]) + 150
    dark = out.getpixel((60, 12))
    assert out.getpixel((25, 12)) == dark and out.getpixel((22, 18)) == dark  # a round pool, with no square edge
    assert out.getpixel((0, 0))[3] == 255


def test_rain_is_drawn_and_moves():
    amb = look({"weather": "rain"}, 12.0)
    frames = []
    for t in (0.0, 0.1):
        view = Image.new("RGBA", (64, 64), (0, 0, 0, 255))
        A.draw_weather(view, amb, t)
        frames.append(view)
    assert frames[0].tobytes() != frames[1].tobytes()
    drops = [p for p in frames[0].getdata() if p[:3] != (0, 0, 0)]
    assert 20 < len(drops) < 200 and all(p[3] == 255 for p in drops)  # blended, not punched through


def test_lightning_is_rare_and_brief():
    bright = [A._flash(i / 50) > 0 for i in range(50 * 240)]  # four minutes
    starts = sum(b and not a for a, b in zip(bright, bright[1:]))
    assert 8 <= starts <= 10 and sum(bright) / 50 < 4
