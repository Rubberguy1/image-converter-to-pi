import pytest

from app.world import WorldImportError, WorldStore, sample_zip


def test_add_list_get(tmp_path):
    store = WorldStore(tmp_path)
    w = store.add(sample_zip(), None)
    assert [x.id for x in store.list()] == [w.id]
    assert store.get(w.id).data["cols"] == 32
    assert w.name == "sample_topdown"
    assert (tmp_path / "worlds" / w.id / "world.json").exists()
    assert store.tileset_path(w, "ts0.png").exists()
    assert w.w_px == 256 and w.h_px == 128


def test_to_json(tmp_path):
    w = WorldStore(tmp_path).add(sample_zip(), "Town")
    j = w.to_json()
    assert j["name"] == "Town" and j["view"] == "topdown" and j["wrap_x"] is True
    assert j["w"] == 256 and j["h"] == 128
    assert "town_square" in j["spots"] and sorted(j["spawns"]) == ["a", "b"]
    assert j["overview_url"] == f"/api/worlds/{w.id}/overview?v={w.version}"


def test_reload(tmp_path):
    w = WorldStore(tmp_path).add(sample_zip(), "Town")
    again = WorldStore(tmp_path).get(w.id)
    assert again is not None and again.name == "Town" and again.data["cols"] == 32


def test_delete(tmp_path):
    store = WorldStore(tmp_path)
    w = store.add(sample_zip(), None)
    assert store.delete(w.id) is True
    assert store.get(w.id) is None
    assert not (tmp_path / "worlds" / w.id).exists()
    assert WorldStore(tmp_path).list() == []
    assert store.delete(w.id) is False


def test_bad_zip_leaves_nothing(tmp_path):
    store = WorldStore(tmp_path)
    with pytest.raises(WorldImportError):
        store.add(b"junk", None)
    assert store.list() == []
    assert not (tmp_path / "worlds").exists() or not any((tmp_path / "worlds").iterdir())


def test_get_none(tmp_path):
    assert WorldStore(tmp_path).get(None) is None
