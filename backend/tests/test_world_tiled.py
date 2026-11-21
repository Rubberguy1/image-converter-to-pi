import io
import json
import zipfile

import pytest
from PIL import Image

from app.world.sample import sample_zip
from app.world.tiled import WorldImportError, import_tiled_zip


def png(w=16, h=8, color=(0, 200, 0, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def tileset(image="tiles.png", firstgid=1, solid_ids=(), w=16, h=8):
    ts = {"firstgid": firstgid, "name": "t", "image": image, "imagewidth": w, "imageheight": h,
          "tilewidth": 8, "tileheight": 8, "columns": w // 8, "tilecount": (w // 8) * (h // 8),
          "margin": 0, "spacing": 0}
    if solid_ids:
        ts["tiles"] = [{"id": i, "objectgroup": {"objects": [{"x": 0, "y": 0, "width": 8, "height": 8}]}}
                       for i in solid_ids]
    return ts


def tmap(layers, tilesets=None, cols=4, rows=3, **extra):
    m = {"type": "map", "orientation": "orthogonal", "infinite": False, "width": cols, "height": rows,
         "tilewidth": 8, "tileheight": 8, "layers": layers, "tilesets": tilesets or [tileset()]}
    m.update(extra)
    return m


def tile_layer(name, data, **props):
    layer = {"type": "tilelayer", "name": name, "data": data, "width": 4, "height": 3}
    if props:
        layer["properties"] = [{"name": k, "type": "bool", "value": v} for k, v in props.items()]
    return layer


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, bytes) else json.dumps(data))
    return buf.getvalue()


def simple_zip(m, **files):
    return make_zip({"map.tmj": m, "tiles.png": png(), **files})


def test_sample_imports():
    w, imgs = import_tiled_zip(sample_zip())
    assert w["cols"] == 32
    assert w["view"] == "topdown"
    assert w["wrap_x"] is True
    assert "ts0.png" in imgs
    assert "town_square" in w["spots"]
    assert set(w["spawns"]) == {"a", "b"}
    assert "square" in w["shots"]
    assert any(layer["above"] for layer in w["layers"])
    assert w["solid"][0] == 1


def test_side_sample_imports():
    w, _ = import_tiled_zip(sample_zip(view="side"))
    assert w["view"] == "side"
    assert any(w["solid"])


def test_collision_layer_not_drawn():
    m = tmap([tile_layer("ground", [1] * 12), tile_layer("collision", [0, 2] + [0] * 10)])
    w, _ = import_tiled_zip(simple_zip(m))
    assert [layer["name"] for layer in w["layers"]] == ["ground"]
    assert w["solid"][1] == 1 and w["solid"][0] == 0


def test_flipped_gid_is_solid():
    m = tmap([tile_layer("ground", [2 | 0x80000000] + [1] * 11)], [tileset(solid_ids=[1])])
    w, _ = import_tiled_zip(simple_zip(m))
    assert w["solid"][0] == 1 and w["solid"][1] == 0


def test_second_tileset_gid():
    m = tmap([tile_layer("ground", [5] + [1] * 11)],
             [tileset(), tileset(image="b.png", firstgid=5, solid_ids=[0])])
    w, imgs = import_tiled_zip(simple_zip(m, **{"b.png": png()}))
    assert w["solid"][0] == 1
    assert len(imgs) == 2


def test_external_tileset_relative_paths():
    ext = tileset(image="../img/a.png")
    ext.pop("firstgid")
    m = tmap([tile_layer("ground", [1] * 12)], [{"firstgid": 1, "source": "tilesets/a.tsj"}])
    data = make_zip({"map.tmj": m, "tilesets/a.tsj": ext, "img/a.png": png()})
    w, imgs = import_tiled_zip(data)
    assert w["tilesets"][0]["file"] in imgs


def test_rejects_path_escape():
    m = tmap([tile_layer("ground", [1] * 12)], [tileset(image="../../evil.png")])
    with pytest.raises(WorldImportError):
        import_tiled_zip(simple_zip(m))


@pytest.mark.parametrize("extra", [{"infinite": True}, {"orientation": "isometric"}])
def test_rejects_unsupported_maps(extra):
    m = tmap([tile_layer("ground", [1] * 12)], **extra)
    with pytest.raises(WorldImportError):
        import_tiled_zip(simple_zip(m))


def test_rejects_oversize():
    m = tmap([tile_layer("ground", [1] * 12)], cols=300)
    with pytest.raises(WorldImportError):
        import_tiled_zip(simple_zip(m))


def test_rejects_missing_image():
    m = tmap([tile_layer("ground", [1] * 12)])
    with pytest.raises(WorldImportError):
        import_tiled_zip(make_zip({"map.tmj": m}))


def test_rejects_no_map():
    with pytest.raises(WorldImportError):
        import_tiled_zip(make_zip({"tiles.png": png()}))


def test_rejects_not_zip():
    with pytest.raises(WorldImportError):
        import_tiled_zip(b"not a zip at all")


def test_paths_offset():
    objs = {"type": "objectgroup", "name": "objects", "objects": [
        {"name": "route", "x": 16, "y": 8, "polyline": [{"x": 0, "y": 0}, {"x": 8, "y": 0}]},
        {"name": "loop", "x": 0, "y": 0, "polygon": [{"x": 0, "y": 0}, {"x": 8, "y": 0}, {"x": 8, "y": 8}]},
        {"name": "home", "x": 4, "y": 4, "point": True},
        {"name": "start", "class": "spawn", "x": 8, "y": 8, "point": True},
        {"name": "cam", "type": "shot", "x": 0, "y": 0, "width": 16, "height": 8},
    ]}
    w, _ = import_tiled_zip(simple_zip(tmap([tile_layer("ground", [1] * 12), objs])))
    assert w["paths"]["route"] == {"points": [[16, 8], [24, 8]], "closed": False}
    assert w["paths"]["loop"]["closed"] is True
    assert w["spots"]["home"] == [4, 4]
    assert w["spawns"]["start"] == [8, 8]
    assert w["shots"]["cam"] == [8, 4]


def test_map_properties():
    m = tmap([tile_layer("ground", [1] * 12)], properties=[
        {"name": "view", "type": "string", "value": "side"},
        {"name": "wrap_y", "type": "bool", "value": True}])
    w, _ = import_tiled_zip(simple_zip(m))
    assert w["view"] == "side" and w["wrap_y"] is True and w["wrap_x"] is False


def test_rejects_too_many_tilesets():
    many = [tileset(firstgid=1 + i * 2) for i in range(17)]
    with pytest.raises(WorldImportError, match="tilesets"):
        import_tiled_zip(simple_zip(tmap([tile_layer("ground", [1] * 12)], many)))


def test_rejects_too_many_tileset_pixels():
    big = [tileset(image=f"b{i}.png", firstgid=1 + i * 4096, w=4096, h=4096) for i in range(2)]
    files = {f"b{i}.png": png(4096, 4096) for i in range(2)}
    with pytest.raises(WorldImportError, match="tileset images"):
        import_tiled_zip(simple_zip(tmap([tile_layer("ground", [1] * 12)], big), **files))


def test_rejects_too_many_cells():
    m = tmap([tile_layer("ground", [1] * 12)], cols=300, rows=300, tilewidth=1, tileheight=1)
    with pytest.raises(WorldImportError, match="tiles"):
        import_tiled_zip(simple_zip(m))


def test_rejects_too_many_layers():
    with pytest.raises(WorldImportError, match="layers"):
        import_tiled_zip(simple_zip(tmap([tile_layer(f"l{i}", [1] * 12) for i in range(17)])))


@pytest.mark.parametrize("breaker", [
    lambda m: m["layers"][0]["data"].__setitem__(0, "x"),
    lambda m: m.__setitem__("tilesets", ["not-a-dict"]),
    lambda m: m["layers"].append({"type": "objectgroup", "objects": [{"name": "p", "polyline": [{"y": 1}]}]}),
])
def test_malformed_map_is_import_error(breaker):
    m = tmap([tile_layer("ground", [1] * 12)])
    breaker(m)
    with pytest.raises(WorldImportError, match="malformed"):
        import_tiled_zip(simple_zip(m))
