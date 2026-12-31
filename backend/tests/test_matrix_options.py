"""Panel settings reach the matrix library, also when it's an older one."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import app.matrix.rgb_driver as driver
from app.api.routes import SettingsUpdate


def library(*missing):
    class Options:
        def __setattr__(self, name, value):
            if name in missing:  # a compiled class refuses names it doesn't know
                raise AttributeError(name)
            object.__setattr__(self, name, value)

    class Matrix:
        def __init__(self, options):
            self.options = options

        def CreateFrameCanvas(self):
            return None

    return SimpleNamespace(RGBMatrixOptions=Options, RGBMatrix=Matrix)


def start(monkeypatch, mod, **settings):
    monkeypatch.setattr(driver, "_load_module", lambda prefer: (mod, "hardware"))
    for key, value in settings.items():
        monkeypatch.setattr(driver.settings, key, value)
    return driver.RGBMatrixDriver()


def test_newer_settings_are_passed_on(monkeypatch):
    d = start(monkeypatch, library(), matrix_pwm_dither_bits=1, matrix_slowdown_data=0, matrix_slowdown_clock=2)
    o = d._matrix.options
    assert (o.pwm_dither_bits, o.slowdown_data, o.slowdown_clock) == (1, 0, 2)
    assert d.unsupported == []


def test_an_older_library_still_starts(monkeypatch):
    old = library("slowdown_data", "slowdown_clock")
    assert start(monkeypatch, old).unsupported == []  # nothing asked for, nothing missing
    assert start(monkeypatch, old, matrix_slowdown_data=1).unsupported == ["matrix_slowdown_data"]


@pytest.mark.parametrize("bad", [
    {"matrix_pwm_dither_bits": 3}, {"matrix_slowdown_data": -2}, {"matrix_slowdown_clock": 61},
])
def test_values_that_would_abort_the_library_are_refused(bad):
    with pytest.raises(ValidationError):
        SettingsUpdate(**bad)
