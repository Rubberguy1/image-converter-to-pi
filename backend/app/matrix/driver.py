"""Matrix driver factory."""
from __future__ import annotations

import logging

from ..config import settings
from .base import MatrixDisplay

log = logging.getLogger(__name__)


def create_matrix() -> MatrixDisplay:
    if settings.matrix_backend == "engine":
        from .engine import EngineDriver as Driver
    else:
        from .rgb_driver import RGBMatrixDriver as Driver

    driver = Driver()
    log.info("Matrix initialised: backend=%s size=%dx%d",
             driver.backend, driver.width, driver.height)
    return driver
