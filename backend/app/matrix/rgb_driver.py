"""Driver backed by the rgbmatrix API.

This works for BOTH the real Pi library (`rgbmatrix`, from hzeller's
rpi-rgb-led-matrix) and the `RGBMatrixEmulator` package, because the emulator is a
deliberate drop-in replacement exposing the same `RGBMatrix` / `RGBMatrixOptions`
classes. We pick which module to import based on configuration / availability.
"""
from __future__ import annotations

import importlib
import logging
import os
import threading

from PIL import Image

from ..config import settings
from .base import MatrixDisplay
from .layout import identify_frame, remap

log = logging.getLogger(__name__)


def _load_module(prefer: str):
    """Return (module, backend_name).

    prefer: "hardware" | "emulator" | "auto"
    """
    if prefer in ("auto", "hardware"):
        try:
            mod = importlib.import_module("rgbmatrix")
            return mod, "hardware"
        except ImportError:
            if prefer == "hardware":
                raise RuntimeError(
                    "MATRIX_BACKEND=hardware but the 'rgbmatrix' module is not "
                    "installed. Build rpi-rgb-led-matrix on the Pi (see "
                    "docs/PI_SETUP.md) or use MATRIX_BACKEND=emulator."
                )
    # auto-fallback or explicit emulator
    mod = importlib.import_module("RGBMatrixEmulator")
    return mod, "emulator"


class RGBMatrixDriver(MatrixDisplay):
    def __init__(self) -> None:
        mod, backend = _load_module(settings.matrix_backend)
        self.backend = backend
        self.unsupported = []

        options = mod.RGBMatrixOptions()
        options.rows = settings.matrix_panel_rows       # per-panel height
        options.cols = settings.matrix_panel_cols       # per-panel width
        # Physical wiring: chain length × parallel outputs (not the logical wall).
        chain, par = settings.chain_length, settings.parallel_chains
        # The Adafruit HAT/Bonnet only wires ONE chain; requesting parallel>1
        # makes the library abort() and crash-loops the service. Clamp to a valid
        # config so a mis-set panel count can't brick the app — the web UI stays
        # up so it can be corrected.
        if backend == "hardware" and par > 1 and "adafruit-hat" in settings.matrix_hardware_mapping:
            log.warning(
                "GPIO mapping '%s' supports only 1 parallel chain — forcing "
                "parallel=1, chain=%d. Wire the panels as one daisy chain, or set "
                "a parallel-capable mapping.", settings.matrix_hardware_mapping, settings.total_panels,
            )
            par, chain = 1, settings.total_panels
        self._chain, self._parallel = chain, par
        options.chain_length = chain
        options.parallel = par
        options.brightness = settings.matrix_brightness

        # Hardware-only tuning. The emulator ignores unknown attributes, but we
        # guard anyway so a typo can't crash dev.
        if backend == "hardware":
            options.hardware_mapping = settings.matrix_hardware_mapping
            options.gpio_slowdown = settings.matrix_gpio_slowdown
            options.pwm_bits = settings.matrix_pwm_bits
            options.pwm_lsb_nanoseconds = settings.matrix_pwm_lsb_nanoseconds
            options.limit_refresh_rate_hz = settings.matrix_limit_refresh_rate_hz
            for name, value, default in (
                ("pwm_dither_bits", settings.matrix_pwm_dither_bits, 0),
                ("slowdown_data", settings.matrix_slowdown_data, -1),
                ("slowdown_clock", settings.matrix_slowdown_clock, -1),
            ):
                if value == default:
                    continue
                try:
                    setattr(options, name, value)
                except AttributeError:  # a matrix library from before this setting
                    self.unsupported.append(f"matrix_{name}")
                    log.warning("the installed rpi-rgb-led-matrix has no %s; update it to use this setting", name)
            # Diagnostic: MATRIX_SHOW_REFRESH=1 makes the library print the live
            # refresh rate (Hz) to the log so you can see the real panel timing.
            if os.environ.get("MATRIX_SHOW_REFRESH", "").lower() in ("1", "true", "yes"):
                options.show_refresh_rate = True
            # Panel-specific quirks (FM6126A chips, multiplexing, row addressing).
            if settings.matrix_panel_type:
                options.panel_type = settings.matrix_panel_type
            if settings.matrix_multiplexing:
                options.multiplexing = settings.matrix_multiplexing
            if settings.matrix_row_address_type:
                options.row_address_type = settings.matrix_row_address_type
            # IMPORTANT: rgbmatrix drops root to the 'daemon' user after init by
            # default. This app must keep writing data/ (library, uploads) and
            # needs GPIO, so we keep privileges unless explicitly told otherwise.
            try:
                options.drop_privileges = bool(settings.matrix_drop_privileges)
            except AttributeError:
                pass

        self._matrix = mod.RGBMatrix(options=options)
        # The app renders at the LOGICAL wall size; set_image() rearranges it to
        # the physical framebuffer via the panel map.
        self.width, self.height = settings.content_size
        self._orientation = settings.matrix_orientation % 360
        self._brightness = settings.matrix_brightness
        self._lock = threading.Lock()
        # Double-buffered canvas avoids tearing on hardware.
        self._canvas = self._matrix.CreateFrameCanvas()

    def _to_physical(self, image: Image.Image) -> Image.Image:
        """Turn a logical-wall frame into the physical framebuffer to display."""
        if image.mode != "RGB":
            image = image.convert("RGB")
        if settings.total_panels <= 1:
            # Single panel: just apply its rotation (handles non-square cleanly).
            return image.rotate(self._orientation, expand=True) if self._orientation else image
        return remap(
            image,
            settings.matrix_panel_cols,
            settings.matrix_panel_rows,
            max(1, settings.matrix_panels_wide),
            max(1, settings.matrix_panels_tall),
            self._chain,
            self._parallel,
            settings.matrix_panel_map,
        )

    def _push(self, physical: Image.Image) -> None:
        with self._lock:
            self._canvas.SetImage(physical)
            self._canvas = self._matrix.SwapOnVSync(self._canvas)

    def set_image(self, image: Image.Image) -> None:
        self._push(self._to_physical(image))

    def show_identify(self) -> None:
        """Display the panel-identify pattern (numbers each physical panel)."""
        self._push(identify_frame(
            settings.matrix_panel_cols, settings.matrix_panel_rows,
            self._chain, self._parallel,
        ))

    def set_brightness(self, brightness: int) -> None:
        brightness = max(0, min(100, int(brightness)))
        with self._lock:
            self._matrix.brightness = brightness
            self._brightness = brightness

    def get_brightness(self) -> int:
        return self._brightness

    def clear(self) -> None:
        with self._lock:
            self._matrix.Clear()
            self._canvas.Clear()
