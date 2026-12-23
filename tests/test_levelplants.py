"""Trees as instanced kinds: every level of detail of the model, every tree an instance where the world stands it."""

import json
import math
import struct

import numpy as np
import pytest

from heat3d_ext_reforger.enfusionworld import export_world, rotation
from heat3d_ext_reforger.levelobjects import ObjectModels, write_level
from heat3d_ext_reforger.levelplants import REF_FOCAL_PX, make_kinds, plant_kinds, switch_distances
from heat3d_ext_reforger.materials import Materials

from .test_enfusion import glb_json, install
from .test_materials import make_edds
from .test_models import CUBE, FS, TET, make_xob

FINE = [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2], [1, 2, 3]]
FINE_POS = [[0, 0, 0], [1, 0, 0], [0, 4, 0], [0, 0, 1]]


class _Placed:
    def __init__(self, model, rot, at, size=4.0):
        self.model, self.rot, self.at, self.size, self.plant = model, np.asarray(rot, float), np.asarray(at, float), size, True


def tree_fs():
    fs = FS({"bark.emat": b'MatPBRBasic {\n Color 0.4 0.3 0.2 1\n}'})
    fs["Assets/Vegetation/Oak.xob"] = make_xob([("Scene_Root", -1, (0, 0, 0))], FINE, FINE_POS,
                                               more=[(TET, CUBE)], material=("bark", "{0000000000000030}bark.emat"))
    return fs


def quat_matrix(q):
    x, y, z, w = (float(c) for c in q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def drawn(kind, i, shape=0):
    v = kind.shapes[shape][0].astype(np.float64)
    if kind.rows is not None:
        r = kind.rows[i].astype(np.float64)
        return v @ r[:, :3].T + r[:, 3]
    return (v * kind.scale[i]) @ quat_matrix(kind.rotation[i]).T + kind.translation[i]


def test_every_tree_lands_where_the_world_stands_it():
    placed = [
        _Placed("Assets/Vegetation/Oak.xob", rotation((0.0, 90.0, 0.0)) * 1.5, (10, 2, 5)),
        _Placed("Assets/Vegetation/Oak.xob", rotation((4.0, 33.0, -2.0)) * 0.8, (-3, 1, 7)),
        _Placed("Assets/Vegetation/Oak.xob", np.diag([-1.0, 1.0, 1.0]), (0, 0, 0)),
    ]
    fs = tree_fs()
    report = {}
    kinds = plant_kinds(fs, Materials(fs, 64), placed, report)
    assert not report
    plain, mirrored = kinds
    assert plain.name == "Vegetation/Oak" and mirrored.name == "Vegetation/Oak mirrored"
    assert (plain.count, mirrored.count) == (2, 1)
    assert plain.labels == ["lod0", "lod1"] and plain.triangles == [5, 4]
    for i, p in enumerate(placed[:2]):
        for s in range(2):
            want = plain.shapes[s][0].astype(np.float64) @ np.eye(3)  # model frame
            assert np.allclose(drawn(plain, i, s), (want if s else np.asarray(FINE_POS, float)) @ p.rot + p.at, atol=1e-4)
    assert np.allclose(drawn(mirrored, 0), np.asarray(FINE_POS, float) @ placed[2].rot, atol=1e-5)
    # One material run per level, every vertex and face in it; the mirrored kind keeps the runs and the UVs.
    for kind in kinds:
        for v, f, uv, parts in kind.shapes:
            assert len(uv) == len(v) and [p[1:] for p in parts] == [(0, len(v), 0, len(f))]
    assert plain.shapes[0][3][0][0] == mirrored.shapes[0][3][0][0]


def test_distances_follow_the_share_of_the_screen():
    d = switch_distances([0.5, 0.15, 0.02, 0.0, 0.0], 20.0)
    assert d[0] == pytest.approx(20 * REF_FOCAL_PX / 540, rel=1e-3)  # half the screen's height
    assert d[1] == pytest.approx(20 * REF_FOCAL_PX / (0.15 * 1080), rel=1e-3)
    assert d[2] == pytest.approx(20 * REF_FOCAL_PX / (0.02 * 1080), rel=1e-3)
    assert d[3] == pytest.approx(2 * d[2])  # a share of 0: twice the one before, the chain kept
    assert len(d) == 4 and all(b > a for a, b in zip(d, d[1:]))
    assert math.isclose(REF_FOCAL_PX, 935.307, rel_tol=1e-4)


def test_a_sheared_placement_carries_exact_rows():
    shear = np.array([[[1.0, 0.5, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]])
    (kind,), left = make_kinds("t", shear, [(1.0, 2.0, 3.0)],
                               [(np.array(FINE_POS, float), np.array(FINE), np.zeros((4, 2)), [(0, 0, 4, 0, 5)])],
                               ["lod0"], None)
    assert left == 0 and kind.rows is not None
    assert np.allclose(drawn(kind, 0), np.asarray(FINE_POS, float) @ shear[0].T + (1, 2, 3), atol=1e-5)


def test_the_level_writes_kinds_the_viewer_draws_as_plants(tmp_path):
    fs = tree_fs()
    mats = Materials(fs, 64)
    placed = [_Placed("Assets/Vegetation/Oak.xob", np.eye(3), (5, 0, 5)), _Placed("Assets/Vegetation/Oak.xob", np.eye(3), (9, 0, 2))]
    kinds = plant_kinds(fs, mats, placed)
    gv = np.array([[0, 0, 0], [30, 0, 0], [0, 0, 30], [30, 0, 30]], np.float32)
    gf = np.array([[0, 2, 1], [1, 2, 3]])
    guv = np.zeros((4, 2), np.float32)
    stats = write_level(tmp_path / "l.glb", "Test", (gv, gf, guv, None), None, [], ObjectModels(fs, mats), None,
                        kinds=kinds)
    assert stats["plants"] == 2 and stats["plantKinds"] == 1 and stats["plantTriangles"] == 5
    raw = (tmp_path / "l.glb").read_bytes()
    js = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    (node,) = [n for n in js["nodes"] if n["name"].startswith("plants:")]
    assert node["name"] == "plants:Vegetation/Oak"
    inst = node["extensions"]["EXT_mesh_gpu_instancing"]["attributes"]
    assert js["accessors"][inst["TRANSLATION"]]["count"] == 2 and "_ROW0" not in inst
    assert len(node["extras"]["lods"]) == 1 and len(node["extras"]["lodDistances"]) == 1
    assert js["extensionsUsed"] == ["EXT_mesh_gpu_instancing"]
    for mesh in [node["mesh"], *node["extras"]["lods"]]:
        (prim,) = js["meshes"][mesh]["primitives"]
        assert {"POSITION", "NORMAL", "COLOR_0"} == set(prim["attributes"])
        assert "baseColorTexture" not in js["materials"][prim["material"]]["pbrMetallicRoughness"]


def test_a_world_places_its_trees_as_plants_by_default(tmp_path):
    root = install(tmp_path)
    report = export_world(root, "Isle", tmp_path / "a.glb", ground_spacing=1.0, texture=64, log=lambda *_: None)
    # The fixture's tree model has no levels of detail to draw: counted, not drawn, and not among the structures.
    assert report.plants == 2 and report.structures == 1
    assert report.skipped.get("tree model with nothing drawn") == 2
    old = export_world(root, "Isle", tmp_path / "b.glb", ground_spacing=1.0, texture=64, log=lambda *_: None,
                       trees=False)
    assert old.plants == 0 and old.skipped.get("tree (--no-trees left them out)") == 2
    as_models = export_world(root, "Isle", tmp_path / "c.glb", ground_spacing=1.0, texture=64, log=lambda *_: None,
                             trees_as="models")
    assert as_models.plants == 0 and as_models.structures == 3
    names = [n["name"] for n in glb_json(tmp_path / "c.glb")["nodes"]]
    assert not any(n.startswith("plants:") for n in names)


LEAVES = """MatPBRBasic {
 BCRMap "{0000000000000041}leaves.edds"
 OpacityMap "{0000000000000042}cut.edds"
 AlphaTest 0.4
 GlobalMapsUVTransform MatUVTransform "{02}" {
  TilingU 2
  TilingV 1
 }
}"""


def test_trees_are_drawn_in_their_textures_with_the_placed_models_images(tmp_path):
    # A leaf card cut out by its alpha: the kinds carry its image and UVs, MASK at its cutoff; a placed model in
    # another material with the same image shares that one image.
    leaves = np.zeros((8, 8, 4), np.uint8)
    leaves[..., 1] = 160
    leaves[..., 3] = 255
    cut = np.repeat(np.array([0, 255], np.uint8), 32).reshape(8, 8, 1).repeat(4, 2)
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], float)
    fs = FS({"leaves.emat": LEAVES.encode(), "hedge.emat": LEAVES.encode(), "leaves.edds": make_edds([leaves]),
             "cut.edds": make_edds([cut])})
    mat = ("leaves", "{0000000000000040}leaves.emat")
    fs["Assets/Vegetation/Bush.xob"] = make_xob([("Scene_Root", -1, (0, 0, 0))], FINE, FINE_POS, uvs=[uv],
                                                more=[(TET, CUBE)], material=mat)
    fs["Assets/Props/Hedge.xob"] = make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE, uvs=[uv],
                                            material=("hedge", "{0000000000000043}hedge.emat"))
    mats = Materials(fs, 64)
    placed = [_Placed("Assets/Vegetation/Bush.xob", np.eye(3), (5, 0, 5)),
              _Placed("Assets/Vegetation/Bush.xob", np.diag([-1.0, 1.0, 1.0]), (9, 0, 2))]
    kinds = plant_kinds(fs, mats, placed)
    assert len(kinds) == 2
    assert np.allclose(kinds[0].shapes[0][2], uv * [2, 1], atol=1e-3)  # the material's tiling laid on
    models = ObjectModels(fs, mats)
    hedge = _Placed("Assets/Props/Hedge.xob", np.eye(3), (1, 0, 1), size=2.0)
    gv = np.array([[0, 0, 0], [30, 0, 0], [0, 0, 30], [30, 0, 30]], np.float32)
    stats = write_level(tmp_path / "l.glb", "Test", (gv, np.array([[0, 2, 1], [1, 2, 3]]), np.zeros((4, 2), np.float32),
                        None), None, [hedge], models, None, kinds=kinds)
    # two materials, one base colour image (and one surface map) for the hedge and both kinds
    assert stats["plantKinds"] == 2 and stats["materials"] == 2 and stats["images"] <= 2
    js = glb_json(tmp_path / "l.glb")
    assert len({json.dumps(m["pbrMetallicRoughness"].get("baseColorTexture")) for m in js["materials"][1:]}) == 1
    plants = [n for n in js["nodes"] if n["name"].startswith("plants:")]
    assert len(plants) == 2
    for node in plants:
        for mesh in [node["mesh"], *node["extras"]["lods"]]:
            (prim,) = js["meshes"][mesh]["primitives"]
            assert {"POSITION", "NORMAL", "COLOR_0", "TEXCOORD_0"} == set(prim["attributes"])
            assert js["accessors"][prim["attributes"]["TEXCOORD_0"]]["count"] == js["accessors"][prim["attributes"]["POSITION"]]["count"]
            m = js["materials"][prim["material"]]
            assert m["alphaMode"] == "MASK" and m["alphaCutoff"] == pytest.approx(0.4) and m["doubleSided"]
            assert m["pbrMetallicRoughness"]["baseColorTexture"]["index"] == 0
            assert js["images"][js["textures"][0]["source"]]["mimeType"] == "image/png"
