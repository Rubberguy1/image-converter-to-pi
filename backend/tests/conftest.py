import pytest

import app.scene.runner as runner


@pytest.fixture(autouse=True)
def own_last_scene(tmp_path, monkeypatch):
    """Switching off a scene forgets it: not the one in backend/data, though."""
    monkeypatch.setattr(runner, "LAST_SCENE", tmp_path / "engine-scene.bin")
