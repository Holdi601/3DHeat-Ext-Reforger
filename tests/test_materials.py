"""Materials, textures, UVs and the textured writers, on small models, maps and materials made up here."""

import json
import struct

import numpy as np
import pytest

from heat3d_ext_reforger.enfusion import read_edds
from heat3d_ext_reforger.levelobjects import ObjectModels, write_level
from heat3d_ext_reforger.materials import Materials
from heat3d_ext_reforger.modelpack import IMAGE_BUDGET, Pack, write_unit_glb
from heat3d_ext_reforger.vehicles import Builder, merged_parts
from heat3d_ext_reforger.xob import Xob

from .test_models import CUBE, TET, FS, make_xob


def make_edds(levels: list[np.ndarray]) -> bytes:
    """An .edds of plain RGBA8 levels (DXGI 28), given largest first, stored smallest first as the game does."""
    h, w = levels[0].shape[:2]
    head = bytearray(b"DDS " + bytes(144))
    struct.pack_into("<II", head, 12, h, w)
    struct.pack_into("<I", head, 28, len(levels))
    head[84:88] = b"DX10"
    struct.pack_into("<I", head, 128, 28)
    data = [np.ascontiguousarray(lv, np.uint8).tobytes() for lv in reversed(levels)]
    head += b"".join(struct.pack("<4sI", b"COPY", len(d)) for d in data)
    return bytes(head) + b"".join(data)


def solid(h, w, rgba):
    return np.tile(np.array(rgba, np.uint8), (h, w, 1))


def test_edds_levels():
    big, small = solid(8, 8, (10, 20, 30, 255)), solid(4, 4, (1, 2, 3, 255))
    data = make_edds([big, small])
    assert read_edds(data).shape == (8, 8, 4) and read_edds(data)[0, 0, 0] == 10
    assert read_edds(data, 4).shape == (4, 4, 4) and read_edds(data, 4)[0, 0, 0] == 1
    assert read_edds(data, 6).shape == (8, 8, 4)  # the smallest level at least 6 px across


def test_uv_sets_read_over_their_ranges():
    uv0 = np.array([[0, 0], [2, 0], [0, 1], [2, 1]], float)
    uv1 = np.array([[0.1, 0.2], [0.3, 0.2], [0.1, 0.9], [0.3, 0.9]], float)
    x = Xob(make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE, uvs=[uv0, uv1]))
    (m,) = x.mesh(0)
    assert len(m.uvs) == 2
    assert np.allclose(m.uvs[0], uv0, atol=1e-4) and np.allclose(m.uvs[1], uv1, atol=1e-4)
    (one,) = Xob(make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE, uvs=[uv1])).mesh(0)
    assert len(one.uvs) == 1 and np.allclose(one.uvs[0], uv1, atol=1e-4)


BASIC = """MatPBRBasic : "{0000000000000010}base.emat" {
 BCRMap "{0000000000000011}bcr.edds"
 GlobalMapsUVTransform MatUVTransform "{01}" {
  TilingU 4
  TilingV 2
 }
}"""
BASE = """MatPBRBasic {
 Color 0.5 0.5 0.5 1
 Cull none
}"""
NET = """MatPBRBasic {
 BCRMap "{0000000000000011}bcr.edds"
 OpacityMap "{0000000000000012}a.edds"
 AlphaTest 0.4
}"""
GLASS = """MatPBRBasicGlass {
 Color 0.8 0.9 0.8 1
 AlphaMul 0.3
}"""
PORTAL = "MatLightPortal {\n}"
TERRAIN = "MatTerrainObject {\n}"
RIVETS = """MatPBRDecal {
 BCRMap "{0000000000000013}Assets/_SharedData/plain.edds"
 OpacityMap "{0000000000000012}a.edds"
}"""
MULTI = """MatPBRMulti {
 UVSrcGlobalMaps "UV set 2"
 MaskMap "{0000000000000014}mask.edds"
 Color_1 0.05 0.05 0.05 1
 Enabled_4 1
 Color_4 1 0 0 1
}"""


@pytest.fixture
def fs():
    mask = np.zeros((4, 4, 4), np.uint8)
    mask[:, 2:, 2] = 255  # blue on the right half: layer 4 there
    return FS({
        "base.emat": BASE.encode(), "basic.emat": BASIC.encode(), "net.emat": NET.encode(), "glass.emat": GLASS.encode(),
        "portal.emat": PORTAL.encode(), "terrain.emat": TERRAIN.encode(), "rivets.emat": RIVETS.encode(),
        "multi.emat": MULTI.encode(),
        "bcr.edds": make_edds([solid(4, 4, (255, 255, 255, 128))]),
        "a.edds": make_edds([np.repeat(np.array([0, 255], np.uint8), 8).reshape(4, 4, 1).repeat(4, 2)]),
        "Assets/_SharedData/plain.edds": make_edds([solid(4, 4, (200, 200, 200, 255))]),
        "mask.edds": make_edds([mask]),
    })


def test_basic_inherits_tints_and_tiles(fs):
    m = Materials(fs).get("{0000000000000099}basic.emat")
    assert m.kind == "opaque" and m.double_sided and m.uv_scale == (4.0, 2.0)
    # white x a linear 0.5 tint: sRGB about 188, the alpha (roughness) not taken
    assert abs(int(m.image[0, 0, 0]) - 188) <= 1 and m.image[0, 0, 3] == 255
    assert abs(m.colour[0] - 188 / 255) < 0.01


def test_cut_out_glass_skip_and_terrain(fs):
    mats = Materials(fs)
    net = mats.get("net.emat")
    assert net.kind == "mask" and net.cutoff == pytest.approx(0.4) and set(np.unique(net.image[..., 3])) == {0, 255}
    glass = mats.get("glass.emat")
    assert glass.kind == "blend" and glass.extra == "glass" and 0.15 <= glass.alpha <= 0.6
    assert mats.get("portal.emat").kind == "skip"
    assert mats.get("rivets.emat").kind == "skip"
    assert mats.get("terrain.emat").extra == "terrain"
    missing = mats.get("nowhere.emat")
    assert missing.kind == "opaque" and missing.image is None and min(missing.colour[:3]) > 0.2  # never black


def test_layered_paint_baked_by_its_mask(fs):
    m = Materials(fs).get("multi.emat")
    assert m.extra == "paint" and m.uv_set == 1
    left, right = m.image[0, 0], m.image[0, 3]
    assert left[0] == left[1] < 80  # layer 1: dark grey
    assert right[0] == 255 and right[1] == 0  # layer 4 (blue in the mask): red


def _vehicle_fs(fs):
    prefab = 'Vehicle {\n components {\n  MeshObject "{01}" {\n   Object "{0000000000000003}Assets/Body.xob"\n  }\n }\n}'
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], float)
    fs["Prefabs/Vehicle.et"] = prefab.encode()
    fs["Assets/Body.xob"] = make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE, uvs=[uv],
                                     material=("net", "{0000000000000020}net.emat"))
    return fs


def test_unit_file_has_textured_primitives(fs, tmp_path):
    b = Builder(_vehicle_fs(fs))
    parts = merged_parts(b.build("Prefabs/Vehicle.et"))
    v, f, uv, fm = parts["hull"]
    assert len(uv) == len(v) and (fm >= 0).all()
    pack = Pack(tmp_path, "arma-reforger", "1", "test")
    pack.add("V", parts, "ground", "car", mats=b.mats)
    raw = (tmp_path / "v.glb").read_bytes()
    js = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    assert js["asset"]["extras"]["version"] == 2
    prims = [p for m in js["meshes"] for p in m["primitives"]]
    assert all({"POSITION", "COLOR_0", "TEXCOORD_0"} <= set(p["attributes"]) for p in prims)
    mat = js["materials"][prims[0]["material"]]
    assert mat["alphaMode"] == "MASK" and "baseColorTexture" in mat["pbrMetallicRoughness"]
    assert js["images"][0]["mimeType"] == "image/png"  # alpha used
    # the same image for every level
    assert len(js["images"]) == 1


def test_image_budget_halves_the_largest(fs, tmp_path):
    rng = np.random.default_rng(1)
    noise = rng.integers(0, 255, (1024, 1024, 4), dtype=np.uint8)
    noise[..., 3] = 255
    fs["noise.edds"] = make_edds([noise])
    fs["noisy.emat"] = b'MatPBRBasic {\n BCRMap "{0000000000000030}noise.edds"\n}'
    mats = Materials(fs)
    ids = [mats.id("noisy.emat")]
    v = np.array(CUBE, float)
    item = (v, np.array(TET), np.zeros((4, 2), np.float32), np.array(ids * 4))
    write_unit_glb(tmp_path / "u.glb", [{"hull": item}], {}, {}, {}, mats=mats)
    raw = (tmp_path / "u.glb").read_bytes()
    js = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    assert js["nodes"][0]["extras"]["imageBytes"] <= IMAGE_BUDGET


class _Placed:
    def __init__(self, model, at, size=3.0):
        self.model, self.rot, self.at, self.size = model, np.eye(3), np.array(at, float), size


def test_level_places_one_mesh_many_times(fs, tmp_path):
    fs = _vehicle_fs(fs)
    models = ObjectModels(fs, Materials(fs, 512))
    placed = [_Placed("Assets/Body.xob", (10, 0, 5)), _Placed("Assets/Body.xob", (20, 1, 5))]
    assert models.plan(placed) == placed and models.scale == 1.0
    gv = np.array([[0, 0, 0], [30, 0, 0], [0, 0, 30], [30, 0, 30]], np.float32)
    gf = np.array([[0, 2, 1], [1, 2, 3]])
    guv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], np.float32)
    stats = write_level(tmp_path / "l.glb", "Test", (gv, gf, guv, solid(8, 8, (90, 120, 60, 255))[..., :3]), None,
                        placed, models, None)
    assert stats["objects"] == 2 and stats["models"] == 1
    raw = (tmp_path / "l.glb").read_bytes()
    js = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    nodes = [n for n in js["nodes"] if n["name"].startswith("structure:")]
    assert len(nodes) == 2 and nodes[0]["mesh"] == nodes[1]["mesh"]
    assert nodes[1]["matrix"][12:15] == [20, 1, 5]
    ground = js["meshes"][js["nodes"][0]["mesh"]]["primitives"][0]
    assert {"POSITION", "NORMAL", "TEXCOORD_0", "COLOR_0"} <= set(ground["attributes"])


def test_level_budget_leaves_small_models_out(fs):
    fs = _vehicle_fs(fs)
    models = ObjectModels(fs, Materials(fs, 512))
    placed = [_Placed("Assets/Body.xob", (i, 0, 0), size=1 + i) for i in range(10)]
    kept = models.plan(placed, total=12)  # four triangles each: three fit
    assert len(kept) == 3 and min(p.size for p in kept) == 8


def test_materials_with_the_same_image_share_it(fs, tmp_path):
    fs["twin.emat"] = b'MatPBRBasic {\n BCRMap "{0000000000000011}bcr.edds"\n Cull none\n}'
    fs["basic2.emat"] = b'MatPBRBasic {\n BCRMap "{0000000000000011}bcr.edds"\n}'
    mats = Materials(fs)
    ids = [mats.id("twin.emat"), mats.id("basic2.emat")]
    v = np.array(CUBE, float)
    item = (v, np.array(TET), np.zeros((4, 2), np.float32), np.array([ids[0], ids[0], ids[1], ids[1]]))
    write_unit_glb(tmp_path / "u.glb", [{"hull": item}, {"hull": item}], {}, {}, {}, mats=mats)
    raw = (tmp_path / "u.glb").read_bytes()
    js = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    assert len(js["materials"]) == 2 and len(js["images"]) == 1  # two materials (one double-sided), one image
    texs = {m["pbrMetallicRoughness"]["baseColorTexture"]["index"] for m in js["materials"]}
    assert texs == {0}
