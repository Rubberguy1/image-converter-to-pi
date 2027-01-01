"""What makes a world feel like it's outside your window: the time of day, the
light, and the weather.

The sun's real height over your location (the same latitude/longitude the
weather widget uses) sets the colour of the light. As it gets dark, lamps and
windows come on. Everything here is worked out from the clock: no state, and no
network (the runner already fetches the weather).

World widget options (config; missing = "off", so older scenes look the same):
    clock    off | real | fast | "HH:MM" (always that time)
    day_minutes   how long a whole day takes with clock = fast
    weather  off | real | clear | cloudy | fog | rain | storm | snow
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw

from .routine import parse_hm

WEATHERS = ("clear", "cloudy", "fog", "rain", "storm", "snow")

# Colour the scene is multiplied by, by the sun's height in degrees. Night stays
# bright enough to read on LEDs, which crush dark colours. Dusk is warmer than dawn.
_NIGHT = (66, 76, 138)
_DAWN = [(-14, _NIGHT), (-7, (92, 92, 158)), (-2, (168, 134, 168)), (4, (255, 206, 176)), (14, (255, 244, 226)), (24, (255, 255, 255))]
_DUSK = [(-14, _NIGHT), (-7, (88, 82, 150)), (-2, (178, 116, 140)), (4, (255, 184, 128)), (14, (255, 236, 208)), (24, (255, 255, 255))]
_DIM = {"cloudy": (212, 218, 226), "fog": (222, 226, 230), "rain": (172, 184, 204), "storm": (132, 142, 172), "snow": (226, 232, 244)}
_LIT_BELOW, _LIT_FULL = 5.0, -5.0   # sun height where lamps start to glow / are fully on


def _mul(a, b):
    return tuple(x * y // 255 for x, y in zip(a, b))


def _mix(a, b, k):
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


# --- the clock ---
def world_hour(cfg: dict, now: float | None = None, local: time.struct_time | None = None) -> float:
    """The time of day in this world, 0–24."""
    clock = str((cfg or {}).get("clock") or "off")
    fixed = parse_hm(clock)
    if fixed is not None:
        return fixed / 60
    if clock == "fast":
        minutes = max(0.5, float(cfg.get("day_minutes") or 4))
        return ((time.monotonic() if now is None else now) / (minutes * 60) * 24) % 24
    t = local or time.localtime()
    return t.tm_hour + t.tm_min / 60 + t.tm_sec / 3600


def sun_height(hour: float, yday: int, lat: float, lon: float, utc_offset_h: float) -> tuple[float, bool]:
    """(degrees above the horizon, is it still rising) at a local clock hour.
    Good to about a degree. With no location set (0, 0) it assumes a
    mid-latitude place in the middle of its time zone."""
    if not lat and not lon:
        lat, lon = 40.0, utc_offset_h * 15.0
    b = 2 * math.pi * (yday - 81) / 364
    eq_min = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    decl = math.radians(23.44) * math.sin(2 * math.pi * (284 + yday) / 365)
    solar = hour - utc_offset_h + lon / 15.0 + eq_min / 60.0
    angle = ((solar - 12.0 + 12.0) % 24.0 - 12.0) * 15.0  # hour angle, -180..180
    la = math.radians(lat)
    s = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(math.radians(angle))
    return math.degrees(math.asin(max(-1.0, min(1.0, s)))), angle < 0


# --- the weather ---
def weather_kind(code) -> str:
    """Open-Meteo's WMO weather code → one of WEATHERS."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return "clear"
    if c in (45, 48):
        return "fog"
    if 71 <= c <= 77 or c in (85, 86):
        return "snow"
    if c >= 95:
        return "storm"
    if 51 <= c <= 67 or 80 <= c <= 82:
        return "rain"
    return "cloudy" if c == 3 else "clear"


@dataclass(frozen=True)
class Ambience:
    hour: float
    phase: str                     # night | dawn | day | dusk
    weather: str                   # one of WEATHERS
    tint: tuple[int, int, int]
    dark: float                    # 0 = daylight, 1 = lamps fully on


def ambience(cfg: dict, hour: float, lat: float = 0.0, lon: float = 0.0, live_code=None,
             local: time.struct_time | None = None) -> Ambience | None:
    """The look of the world right now, or None when both clock and weather are off."""
    cfg = cfg or {}
    clock, wx = str(cfg.get("clock") or "off"), str(cfg.get("weather") or "off")
    if clock == "off" and wx == "off":
        return None
    weather = weather_kind(live_code) if wx == "real" else (wx if wx in WEATHERS else "clear")
    tint, dark, phase = (255, 255, 255), 0.0, "day"
    if clock != "off":
        t = local or time.localtime()
        height, rising = sun_height(hour, t.tm_yday, lat, lon, (t.tm_gmtoff or 0) / 3600)
        keys = _DAWN if rising else _DUSK
        tint = keys[0][1] if height <= keys[0][0] else keys[-1][1]
        for (h0, c0), (h1, c1) in zip(keys, keys[1:]):
            if h0 < height < h1 or height == h1:
                tint = _mix(c0, c1, (height - h0) / (h1 - h0))
                break
        dark = max(0.0, min(1.0, (_LIT_BELOW - height) / (_LIT_BELOW - _LIT_FULL)))
        phase = "night" if height < -7 else "day" if height > 10 else ("dawn" if rising else "dusk")
    if weather in _DIM:
        # Clouds matter by day; at night it's already dark, so barely dim further.
        tint = _mul(tint, _mix(_DIM[weather], (255, 255, 255), 0.75 * dark))
        if weather in ("rain", "storm"):
            dark = max(dark, 0.35 if weather == "rain" else 0.6)  # lamps come on in a downpour
    return Ambience(hour, phase, weather, tint, dark)


# --- drawing ---
def light_hours(spec: str) -> tuple[int, int] | None:
    """A light's own hours, "17:00-23:00", in minutes after midnight; "" = all night (None)."""
    a, _, b = (spec or "").partition("-")
    start, end = parse_hm(a.strip()), parse_hm(b.strip())
    return None if start is None or end is None else (start, end)


def _in_hours(spec: str, hour: float) -> bool:
    hours = light_hours(spec)
    if hours is None:
        return True
    (start, end), m = hours, hour * 60
    return start <= m < end if start <= end else (m >= start or m < end)  # may pass midnight


_glow_cache: dict[tuple, Image.Image] = {}


def _glow(radius: int, color: tuple[int, int, int], level: int) -> Image.Image:
    """A round pool of light, `level` 0–16; cached (a map only has a few kinds)."""
    key = (radius, color, level)
    im = _glow_cache.get(key)
    if im is None:
        size = radius * 2
        fall = ImageChops.invert(Image.radial_gradient("L")).resize((size, size), Image.BILINEAR)
        # Pillow's gradient only reaches the end of its range in the corners (it's
        # still 75 at the middle of each side), so cut it off at the circle.
        fall = fall.point([round(255 * (max(0, v - 75) / 180) ** 1.2 * level / 16) for v in range(256)])
        im = Image.merge("RGB", [fall.point([v * c // 255 for v in range(256)]) for c in color])
        if len(_glow_cache) > 64:
            _glow_cache.pop(next(iter(_glow_cache)))
        _glow_cache[key] = im
    return im


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def visible_lights(world: dict, amb: Ambience, cx: int, cy: int, vw: int, vh: int, grid) -> list[dict]:
    """The lights that are on and touch the view, with their view position."""
    if amb.dark <= 0:
        return []
    out = []
    for li in world.get("lights") or []:
        if not _in_hours(li["hours"], amb.hour):
            continue
        r, w, h = li["radius"], li["w"], li["h"]
        x, y = li["x"] - cx, li["y"] - cy
        if grid.wrap_x:
            x = (x + r + w) % grid.w_px - r - w
        if grid.wrap_y:
            y = (y + r + h) % grid.h_px - r - h
        if x + w + r < 0 or y + h + r < 0 or x - r > vw or y - r > vh:
            continue
        out.append({"x": x, "y": y, "w": w, "h": h, "radius": round(r), "rgb": _rgb(li["color"])})
    return out


def draw_panes(view: Image.Image, lights: list[dict], amb: Ambience) -> None:
    """Colour lit windows. Done before characters are drawn, so they pass in front."""
    for li in lights:
        if li["w"] >= 1 and li["h"] >= 1:
            w, h = round(li["w"]), round(li["h"])
            pane = Image.new("RGBA", (w, h), (*_mix(li["rgb"], (255, 255, 255), 0.25), 255))
            view.paste(pane, (round(li["x"]), round(li["y"])), Image.new("L", (w, h), round(235 * amb.dark)))


def shade(view: Image.Image, lights: list[dict], amb: Ambience, t: float) -> Image.Image:
    """Multiply the finished view by the light falling on it: the sky's colour,
    plus a pool of light around every lamp and window."""
    tint = amb.tint
    if amb.weather == "storm":
        tint = _mix(tint, (225, 230, 255), _flash(t))
    if tint == (255, 255, 255) and not lights:
        return view
    lit = Image.new("RGB", view.size, tint)
    level = max(1, round(amb.dark * 16))
    for li in lights:
        r = li["radius"]
        glow = _glow(r, li["rgb"], level)
        x, y = round(li["x"] + li["w"] / 2) - r, round(li["y"] + li["h"] / 2) - r
        area = (max(0, x), max(0, y), min(lit.width, x + 2 * r), min(lit.height, y + 2 * r))
        if area[2] > area[0] and area[3] > area[1]:
            part = glow.crop((area[0] - x, area[1] - y, area[2] - x, area[3] - y))
            lit.paste(ImageChops.add(lit.crop(area), part), area[:2])
    for li in lights:  # the window itself is a light source: full brightness
        if li["w"] >= 1 and li["h"] >= 1:
            box = [round(li["x"]), round(li["y"]), round(li["x"] + li["w"]) - 1, round(li["y"] + li["h"]) - 1]
            ImageDraw.Draw(lit).rectangle(box, fill=_mix(tint, (255, 255, 255), amb.dark))
    out = ImageChops.multiply(view.convert("RGB"), lit).convert("RGBA")
    out.putalpha(view.getchannel("A"))
    return out


def _flash(t: float) -> float:
    """Lightning: one soft flash about every 24 s, never a strobe."""
    slot = int(t // 24)
    at = random.Random(slot).uniform(2, 22)
    since = t - slot * 24 - at
    return 0.7 * (1 - since / 0.35) if 0 <= since < 0.35 else 0.0


def draw_weather(view: Image.Image, amb: Ambience, t: float, cx: int = 0, cy: int = 0) -> None:
    """Rain, snow or fog over the view. Drops are a pure function of time and of
    the camera, so they fall past the world instead of sticking to the glass."""
    w, h = view.size
    if amb.weather == "fog":
        view.alpha_composite(Image.new("RGBA", (w, h), (206, 214, 222, 96)))
        return
    if amb.weather not in ("rain", "storm", "snow"):
        return
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))  # drawn apart: ImageDraw doesn't blend on RGBA
    d = ImageDraw.Draw(layer)
    rng = random.Random(11)
    if amb.weather == "snow":
        for _ in range(round(w * h / 110)):
            x0, y0, speed, sway = rng.random() * w, rng.random() * h, rng.uniform(6, 13), rng.random() * 6.28
            y = (y0 + t * speed - cy) % h
            x = (x0 + math.sin(t * 0.9 + sway) * 2.5 - cx) % w
            d.point([(x, y)], fill=(255, 255, 255, 235))
    else:
        for _ in range(round(w * h / (150 if amb.weather == "rain" else 90))):
            x0, y0, speed = rng.random() * w, rng.random() * h, rng.uniform(70, 110)
            y = (y0 + t * speed - cy) % (h + 6) - 3
            x = (x0 - t * 12 - cx) % w
            d.line([(x, y), (x, y + 2)], fill=(196, 220, 255, 170))
    view.alpha_composite(layer)


def weather_frame_ms(amb: Ambience | None) -> float | None:
    """How often falling weather needs a new frame (None = it doesn't move)."""
    return {"rain": 50.0, "storm": 50.0, "snow": 80.0}.get(amb.weather) if amb else None
