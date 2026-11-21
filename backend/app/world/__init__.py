"""Worlds: tilemaps imported from Tiled that sprites can live on as NPCs.
See docs/WORLDS.md."""
from .sample import sample_zip
from .store import World, WorldStore
from .tiled import WorldImportError, import_tiled_zip

__all__ = ["World", "WorldImportError", "WorldStore", "import_tiled_zip", "sample_zip"]
