"""The music view's background: the same picture as the plain formula, but fast."""
import math

import pytest
from PIL import Image

from test_village import town  # noqa: F401  (a fixture)


def by_the_formula(size, t, levels, c1, c2):
    cw, ch = size
    energy = sum(levels) / len(levels) if levels else 0.4
    w, h = max(2, min(32, cw)), max(2, min(32, ch))
    im = Image.new("RGB", (w, h))
    for y in range(h):
        for x in range(w):
            m = 1.0 - abs(2.0 * (((x / w) * 0.7 + (y / h) * 0.5 + t * 0.12) % 1.0) - 1.0)
            band = levels[int(x / w * len(levels))] if levels else 0.0
            bright = (0.45 + 0.4 * energy + 0.25 * band) * (0.85 + 0.15 * math.sin(t * 2.0 + y * 0.3))
            im.putpixel((x, y), tuple(max(0, min(255, int((a * (1 - m) + b * m) * bright))) for a, b in zip(c1, c2)))
    return im.resize(size, Image.BILINEAR)


@pytest.mark.parametrize("size", [(64, 64), (128, 64), (20, 9)])
@pytest.mark.parametrize("levels", [None, [], [0.0] * 8, [0.1, 0.9, 0.4, 0.7, 0.2], [1.0] * 16])
def test_looks_like_the_formula(town, size, levels):
    colours = ((255, 182, 46), (12, 60, 230))
    town.runner._art_palette = lambda art, key: colours
    for t in (0.0, 1.3, 7.77, 1234.5):
        got = town.runner._visualizer({}, *size, t, levels, None, "k")
        want = by_the_formula(size, t, levels or [], *colours)
        diffs = [abs(a - b) for a, b in zip(got.tobytes(), want.tobytes())]
        assert max(diffs) <= 6 and sum(diffs) / len(diffs) < 2
