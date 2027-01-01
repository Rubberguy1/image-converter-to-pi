"""Abstract matrix display interface.

Anything that can show a full-panel RGB frame implements this. Both the real
hardware driver and the emulator driver satisfy it, so the rest of the app never
imports a hardware-specific module.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from PIL import Image


class MatrixDisplay(ABC):
    width: int
    height: int
    backend: str  # "hardware" | "emulator" | "engine" — for status reporting
    unsupported: list[str] = []  # settings in use that the installed library is too old for

    plays_scenes: bool = False  # can `show` take a ScenePlan (scene/plan.py)?

    def show(self, frames, overlay: Image.Image | None) -> bool:
        """For a display that plays animations and lays the notification over them by
        itself: here's everything (no frames: blank; or a plan of a scene). False if it
        can't, then it gets the finished pictures one by one."""
        return False

    def picture(self) -> Image.Image | None:
        """What's on a display that plays scenes, if it can tell. May take a moment."""
        return None

    def watch(self) -> AsyncIterator[Image.Image] | None:
        """For a display that decides by itself when its picture changes: each new one, as
        soon as the last one is dealt with."""
        return None

    def scene_status(self) -> dict | None:
        """What's going on in the scene it plays."""
        return None

    def status(self) -> dict | None:
        """How the display is doing, if it can tell."""
        return None

    @abstractmethod
    def set_image(self, image: Image.Image) -> None:
        """Render a single RGB frame. Caller guarantees it is already sized
        width×height and in RGB mode."""

    @abstractmethod
    def set_brightness(self, brightness: int) -> None:
        """Set panel brightness, 0-100."""

    @abstractmethod
    def get_brightness(self) -> int: ...

    @abstractmethod
    def clear(self) -> None:
        """Blank the panel."""

    def show_identify(self) -> None:  # optional override
        """Display a per-panel identify pattern (numbers each physical panel).
        Default: blank, for drivers that can't render it."""
        self.clear()

    def close(self) -> None:  # optional override
        self.clear()
