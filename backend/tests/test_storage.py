import threading

import pytest

from app import storage


def test_replaces_the_file_and_leaves_nothing_behind(tmp_path):
    path = tmp_path / "scene.json"
    storage.save(path, "old")
    storage.save(path, "né")
    assert path.read_text(encoding="utf-8") == "né"
    storage.save(tmp_path / "pic.png", b"\x89PNG")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pic.png", "scene.json"]


def test_a_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "scene.json"
    storage.save(path, "old")

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(storage.os, "replace", full)
    with pytest.raises(OSError):
        storage.save(path, "new")
    assert [(p.name, p.read_text()) for p in tmp_path.iterdir()] == [("scene.json", "old")]


def test_the_disk_is_told_to_keep_it_without_making_the_panel_wait(tmp_path, monkeypatch):
    storage._disk.submit(lambda: None).result(5)  # let earlier saves finish
    flushed, go = [], threading.Event()

    def slow_disk(fd):
        go.wait(5)
        flushed.append(fd)

    monkeypatch.setattr(storage.os, "fsync", slow_disk)
    storage.save(tmp_path / "a.json", "1")  # returns while the disk is still busy
    assert flushed == [] and (tmp_path / "a.json").read_text() == "1"
    go.set()
    storage._disk.submit(lambda: None).result(5)
    assert flushed
