"""The model reader, the prefab reader and the vehicle builder on small models and prefabs made up here."""

import struct

import lz4.block
import numpy as np
import pytest

from heat3d_ext_reforger.enfusion import EnfusionError
from heat3d_ext_reforger.prefab import Chain, parse, ref
from heat3d_ext_reforger.vehicles import Builder, angles, merged_parts, size_points
from heat3d_ext_reforger.xob import Xob, colliders


def _form(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = b"XOB9" + b"".join(t + struct.pack(">I", len(d)) + d for t, d in chunks)
    return b"FORM" + struct.pack(">I", len(body)) + body


def make_xob(nodes, faces, positions, node_of_vertex=None, box=None, more=(), uvs=None, material=None) -> bytes:
    """A model: `nodes` [(name, parent, (x, y, z))], one submesh (skinned when `node_of_vertex`) at its finest level
    and one plain submesh at each further level `more` [(faces, positions)]; `uvs` one or two UV sets of the first
    level ((n, 2) arrays, stored as the game does: i16 over each set's range); `material` its (name, .emat path)."""
    strings = list(material or ("paint", "{0000000000000001}paint.emat")) + [n for n, _p, _t in nodes]
    if box:
        strings += [box[0], "FireGeo", "armor_5mm.gamemat"]
    pool = b"".join(s.encode() + b"\0" for s in strings)
    levels = [(faces, positions, node_of_vertex)] + [(f, q, None) for f, q in more]
    sets = [np.asarray(u, np.float64) for u in (uvs or [])]
    head = bytearray(struct.pack("<I6f", 0, -10, -10, -10, 10, 10, 10))
    head += bytes(44 - len(head))
    head += struct.pack("<HHIII", 1, len(nodes), len(levels), 0, len(pool)) + pool
    head += struct.pack("<HH", 0, 1)
    children = {i: [k for k, (_n, p, _t) in enumerate(nodes) if p == i] for i in range(len(nodes))}
    for i, (_name, parent, t) in enumerate(nodes):
        sibs = children.get(parent, []) if parent >= 0 else [i]
        nxt = sibs[sibs.index(i) + 1] if sibs.index(i) + 1 < len(sibs) else -1
        first = children[i][0] if children[i] else -1
        head += struct.pack("<I3f4fhh", 2 + i, *t, 0, 0, 0, 1, nxt, first)
    blocks = []  # per level: (lod record without its data place, submesh record, packed data, unpacked size)
    for li, (faces, positions, nov) in enumerate(levels):
        faces = np.asarray(faces, np.uint16)
        pos = np.asarray(positions, np.float32)
        n, a = len(pos), len(faces)
        skinned = nov is not None
        bones = sorted(set(nov)) if skinned else []
        my_sets = sets if li == 0 and sets else []
        two = len(my_sets) == 2
        fmt = bytes([0, 0, 0, (0x1F if skinned else 0x0F) | (0x80 if two else 0)])
        lo, hi = pos.min(0), pos.max(0)
        data = faces.tobytes() * 2
        if skinned:
            data += np.concatenate([pos, np.arange(n, dtype=np.uint32).view(np.float32)[:, None]], 1).astype(np.float32).tobytes()
        else:
            data += pos.tobytes()
        data += bytes(4 * n)  # packed normals
        if my_sets:
            block = np.zeros((n, len(my_sets), 2), np.int16)
            ranges = []
            for j, u in enumerate(my_sets):
                lo_u, hi_u = u.min(0), u.max(0)
                span = np.where(hi_u > lo_u, hi_u - lo_u, 1)
                block[:, j] = np.round(((u - lo_u) / span * 2 - 1) * 32767).astype(np.int16)
                ranges.append((lo_u[0], lo_u[0] + span[0], lo_u[1], lo_u[1] + span[1]))
            data += block.tobytes()
        else:
            data += bytes(4 * n)
            ranges = [(0, 1, 0, 1)]
        data += bytes((20 if two else 12) * n)  # the seam-split records
        if skinned:
            for k in range(n):
                data += bytes([bones.index(nov[k]), 0, 0, 0]) + struct.pack("<3f", 1, 0, 0)
        packed = lz4.block.compress(data, store_size=False)
        assert len(data) <= 1 << 16
        lod = b"LZO4" + struct.pack("<IIfI", 1, 0, 0.5, 0)
        sub = fmt + struct.pack("<6f", *lo, *hi) + bytes(16)
        sub += struct.pack("<HHHHHhHBBBBH", a, n, n, n if skinned else 0, 0, -1, 0, len(ranges), len(bones), 0, 0, 0)
        sub += b"".join(struct.pack("<5f", *r, 1.0) for r in ranges) + bytes(bones)
        blocks.append((lod, sub, packed, len(data)))
    head_size = len(head) + sum(len(lod) + 12 + len(sub) for lod, sub, _p, _n in blocks)
    coll = b""
    if box:
        coll = struct.pack("<BBH9f3fIHHI3f", 3, 0, len(strings) - 2, 1, 0, 0, 0, 1, 0, 0, 0, 1, *box[1], 0,
                           len(strings) - 3, len(strings) - 1, 0, *box[2])
    at = 12 + 8 + head_size + (8 + len(coll) if coll else 0) + 8
    body = b""
    for lod, sub, packed, size in blocks:
        head += lod + struct.pack("<III", at, len(packed) + 4, size) + sub
        body += struct.pack("<I", len(packed) | 0x80000000) + packed
        at += len(packed) + 4
    chunks = [(b"HEAD", bytes(head))]
    if coll:
        chunks.append((b"COLL", coll))
    chunks.append((b"LODS", body))
    return _form(chunks)


CUBE = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]
TET = [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]


def test_nodes_levels_and_mesh():
    data = make_xob([("Scene_Root", -1, (0, 0, 0)), ("v_body", 0, (0, 1, 0)), ("v_turret", 1, (0, 0.5, 2))], TET, CUBE)
    x = Xob(data)
    assert [n.name for n in x.nodes] == ["Scene_Root", "v_body", "v_turret"]
    assert [n.parent for n in x.nodes] == [-1, 0, 1]
    assert np.allclose(x.nodes[2].world[:3, 3], [0, 1.5, 2])
    assert x.materials == [("paint", "{0000000000000001}paint.emat")]
    (m,) = x.mesh(0)
    assert m.material == "paint"
    assert np.allclose(m.positions, CUBE)
    assert m.faces.tolist() == TET


def test_skinned_vertices_follow_their_bone():
    data = make_xob([("Scene_Root", -1, (0, 0, 0)), ("v_body", 0, (0, 0, 0)), ("v_turret", 1, (0, 1, 0))], TET, CUBE,
                    node_of_vertex=[1, 1, 2, 2])
    (m,) = Xob(data).mesh(0)
    assert m.node.tolist() == [1, 1, 2, 2]


def test_not_a_model():
    with pytest.raises(EnfusionError):
        Xob(b"FORM\0\0\0\4TERR")


def test_box_collider():
    data = make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE, box=("UBX_FG_Engine", (0, 1, 2), (0.5, 0.25, 1)))
    (c,) = colliders(Xob(data))
    assert c.name == "UBX_FG_Engine" and c.layer == "FireGeo"
    assert np.allclose(c.positions.min(0), [-0.5, 0.75, 1]) and np.allclose(c.positions.max(0), [0.5, 1.25, 3])
    assert len(c.faces) == 12


PREFAB_BASE = """Vehicle : "{0000000000000002}Prefabs/Core.et" {
 components {
  MeshObject "{01}" {
   Object "{0000000000000003}Assets/Body.xob"
  }
  SlotManagerComponent "{02}" {
   Slots {
    RegisteringComponentSlotInfo Turret {
     PivotID "v_socket"
     Prefab "{0000000000000004}Prefabs/VehParts/Turret/Turret.et"
    }
    EntitySlotInfo Wheel_L01 {
     PivotID "v_wheel"
     Angles 0 180 0
     Prefab "{0000000000000005}Prefabs/VehParts/Wheels/Wheel.et"
    }
   }
  }
  SCR_VehicleDamageManagerComponent "{03}" {
   additionalHitZones {
    SCR_EngineHitZone Engine_01 {
     ColliderNames {
      "UBX_FG_Engine"
     }
    }
   }
  }
 }
}
"""
PREFAB = """Vehicle : "{0000000000000006}Prefabs/Base.et" {
 ID "1"
}
"""
TURRET = """Turret {
 components {
  MeshObject "{01}" {
   Object "{0000000000000007}Assets/Turret.xob"
  }
 }
}
"""
WHEEL = """Wheel {
 components {
  MeshObject "{01}" {
   Object "{0000000000000008}Assets/Wheel.xob"
  }
 }
}
"""


class FS(dict):
    def read(self, path):
        return self[path]


def test_prefab_blocks_and_chain():
    root = parse(PREFAB_BASE)
    assert root.blocks[0].kind == "Vehicle" and root.blocks[0].parent == "Prefabs/Core.et"
    assert ref('"{0000000000000003}Assets/Body.xob"') == "Assets/Body.xob"
    fs = FS({"Prefabs/Vehicle.et": PREFAB.encode(), "Prefabs/Base.et": PREFAB_BASE.encode()})
    chain = Chain(fs, "Prefabs/Vehicle.et")
    assert chain.model() == "Assets/Body.xob"
    slots = {s.name: s for s in chain.slots()}
    assert slots["Turret"].pivot == "v_socket" and slots["Wheel_L01"].angles == (0.0, 180.0, 0.0)
    assert chain.hit_zones() == {"Engine_01": ("SCR_EngineHitZone", ["UBX_FG_Engine"])}


def test_angles_turn_about_y_first():
    assert np.allclose(angles((0, 90, 0)) @ [0, 0, 1], [1, 0, 0])
    assert np.allclose(angles((90, 0, 0)) @ [0, 1, 0], [0, 0, 1])


def test_vehicle_parts_pivots_and_hit_zones():
    body = make_xob([("Scene_Root", -1, (0, 0, 0)), ("v_socket", 0, (0, 2, 1)), ("v_wheel", 0, (1, 0.5, 0))],
                    TET, [[-1, 0, -2], [1, 0, -2], [0, 2, 0], [0, 0, 2]], box=("UBX_FG_Engine", (0, 1, -1), (0.5, 0.5, 0.5)))
    turret = make_xob([("Scene_Root", -1, (0, 0, 0)), ("v_turret_01", 0, (0, 0.2, 0)), ("v_gun_01", 1, (0, 0.3, 0.5))],
                      TET, [[0, 0, 0], [0.5, 0, 0], [0, 0.4, 0], [0, 0.4, 1.5]], node_of_vertex=[1, 1, 2, 2])
    wheel = make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE)
    fs = FS({"Prefabs/Vehicle.et": PREFAB.encode(), "Prefabs/Base.et": PREFAB_BASE.encode(),
             "Prefabs/VehParts/Turret/Turret.et": TURRET.encode(), "Prefabs/VehParts/Wheels/Wheel.et": WHEEL.encode(),
             "Assets/Body.xob": body, "Assets/Turret.xob": turret, "Assets/Wheel.xob": wheel})
    b = Builder(fs).build("Prefabs/Vehicle.et")
    parts = merged_parts(b)
    assert set(parts) == {"hull", "turret", "gun", "gear"}
    # Pack frame: x forward (model z), y up, z right (model x).
    assert np.allclose(b.pivots["turret"], [1, 2.2, 0]) and np.allclose(b.pivots["gun"], [1.5, 2.5, 0])
    gear = parts["gear"][0]
    assert np.allclose(gear.min(0), [-1, 0.5, 0]) and np.allclose(gear.max(0), [0, 1.5, 1])  # turned 180 about y
    (zone,) = [d for d in b.dm if d[0] == "Engine_01"]
    assert zone[3]["group"] == "engine" and np.allclose(zone[1].mean(0), [-1, 1, 0])
    # The frame change mirrors; the triangles are turned so they keep facing the way they did.
    def volume(v, f):
        t = np.asarray(v, float)[np.asarray(f)]
        return np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()

    v, f, *_ = parts["hull"]
    assert np.sign(volume(v, f)) == np.sign(volume([[-1, 0, -2], [1, 0, -2], [0, 2, 0], [0, 0, 2]], TET))


CAR = """Vehicle {
 components {
  MeshObject "{01}" {
   Object "{0000000000000009}Assets/Car.xob"
  }
 }
}
"""


def _tets(*tets):
    """Several tetrahedra as one mesh: their faces and corners."""
    faces = [[a + 4 * k for a in tri] for k in range(len(tets)) for tri in TET]
    return faces, [p for t in tets for p in t]


def _car(nodes, tets, node_of_vertex=None):
    faces, pos = _tets(*tets)
    fs = FS({"Prefabs/Car.et": CAR.encode(), "Assets/Car.xob": make_xob(nodes, faces, pos, node_of_vertex)})
    return Builder(fs).build("Prefabs/Car.et")


BODY = [[-1, 0, -2], [1, 0, -2], [0, 1, 0], [0, 0, 2]]


def test_whip_aerial_by_shape_left_out_of_the_size():
    whip = [[0.5, 1, 0], [0.52, 1, 0], [0.5, 1, 0.02], [0.51, 2.5, 0.01]]
    tip = [[0.505, 2.51, 0.005], [0.52, 2.51, 0.005], [0.505, 2.51, 0.02], [0.51, 2.53, 0.01]]
    handle = [[-0.8, 0.1, 1], [-0.78, 0.1, 1], [-0.8, 0.1, 1.02], [-0.79, 0.8, 1.01]]  # thin, upright, not on top
    b = _car([("Scene_Root", -1, (0, 0, 0))], [BODY, whip, tip, handle])
    parts = merged_parts(b)
    assert set(parts) == {"hull", "aerial"}
    assert len(parts["aerial"][1]) == 8 and len(parts["hull"][1]) == 8
    assert np.isclose(parts["aerial"][0][np.unique(parts["aerial"][1])][:, 1].max(), 2.53)
    assert np.isclose(size_points(b)[:, 1].max(), 1.0)


def test_named_aerial_stays_on_its_turret_and_control_wheels_are_not_gear():
    nodes = [("Scene_Root", -1, (0, 0, 0)), ("v_turret", 0, (0, 1, 0)), ("v_antenna_01", 1, (0, 0, 0)),
             ("v_elevation_wheel", 0, (0, 0, 0)), ("v_steering_wheel", 0, (0, 0, 0)), ("v_wheel_L01", 0, (0, 0, 0))]
    turret = [[-0.5, 1, -0.5], [0.5, 1, -0.5], [0, 1.5, 0], [0, 1, 0.5]]
    antenna = [[0.3, 1.2, 0], [0.4, 1.2, 0], [0.3, 1.2, 0.1], [0.35, 3, 0.05]]
    sight = [[0, 0.8, 1], [0.1, 0.8, 1], [0, 0.9, 1], [0, 0.8, 1.1]]
    steering = [[0.3, 0.6, 1], [0.5, 0.6, 1], [0.3, 0.8, 1], [0.3, 0.6, 1.2]]
    wheel = [[1, 0, 1], [1.1, 0, 1], [1, 0.4, 1], [1, 0, 1.4]]
    b = _car(nodes, [BODY, turret, antenna, sight, steering, wheel], [n for n in (0, 1, 2, 3, 4, 5) for _ in range(4)])
    parts = merged_parts(b)
    assert set(parts) == {"hull", "turret", "gear"}
    assert len(parts["gear"][1]) == 4 and len(parts["hull"][1]) == 12
    assert len(parts["turret"][1]) == 8 and len(b.unsized["turret"][0][1]) == 4
    assert np.isclose(size_points(b)[:, 1].max(), 1.5)


def test_pack_writes_the_aerial_and_sizes_without_it(tmp_path):
    import json

    from heat3d_ext_reforger.modelpack import Pack

    pack = Pack(tmp_path, "test-game", "1", "test")
    faces = np.array(TET)
    hull = (np.array(BODY, float), faces)
    aerial = (np.array([[0, 1, 0], [0.02, 1, 0], [0, 1, 0.02], [0.01, 3, 0.01]], float), faces)
    e = pack.add("car", {"hull": hull, "aerial": aerial}, "ground", "car")
    assert e["parts"] == ["aerial", "hull"] and e["height"] == 1.0 and e["box"][4] == 1.0
    data = (tmp_path / e["file"]).read_bytes()
    size = int.from_bytes(data[12:16], "little")
    gltf = json.loads(data[20:20 + size])
    names = [n["name"] for n in gltf["nodes"]]
    assert names.count("aerial") == 3 and "extras" not in gltf["nodes"][names.index("aerial")]
    assert gltf["nodes"][0]["extras"]["height"] == 1.0


# --- the game's own levels of detail ------------------------------------------------------------------------------


def test_pick_levels_full_coarse_and_a_light_far_level():
    from heat3d_ext_reforger.modelpack import FAR_MAX, FAR_MIN, pick_levels

    assert (FAR_MIN, FAR_MAX) == (600, 8000)
    # The far level: the coarsest game level with 600 to 8,000 triangles.
    assert pick_levels([90000, 30000, 8000, 900, 40]) == [0, 1, 3]
    assert pick_levels([90000, 30000, 500, 700, 40]) == [0, 1, 3]
    # None within: the lightest one over 8,000 (simplified from it later); none of those either: none.
    assert pick_levels([300000, 160000, 62000, 14000, 300]) == [0, 1, 3]
    assert pick_levels([90000, 30000, 500, 200]) == [0, 1]
    # Levels that are not coarser than the finest are no coarse level; one level only: the rest is simplified.
    assert pick_levels([5000, 5000, 1200]) == [0, 2]
    assert pick_levels([5000]) == [0]
    assert pick_levels([]) == []
    # With the body's own counts: a level where the body is a token shape (or past its last level) is no far level.
    t = [261000, 106000, 37000, 11000, 2500, 2400]
    assert pick_levels(t) == [0, 1, 5]
    assert pick_levels(t, [118000, 40000, 11000, 900, 60]) == [0, 1, 3]  # 11,000: simplified to about 8,000
    assert pick_levels([66900, 24600, 7600, 1000], [40700, 15200, 5700, 570]) == [0, 1, 2]


def _grid(n: int, x0: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """A flat n x n grid of vertices: 2 (n-1)^2 triangles."""
    i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    v = np.stack([i.ravel() * 0.01 + x0, np.zeros(n * n), j.ravel() * 0.01], 1)
    k = (i[:-1, :-1] * n + j[:-1, :-1]).ravel()
    f = np.concatenate([np.stack([k, k + 1, k + n], 1), np.stack([k + 1, k + n + 1, k + n], 1)])
    return v, f


def test_split_parts_keeps_every_triangle_under_the_vertex_cap():
    from heat3d_ext_reforger.modelpack import VERT_CAP, split_parts

    v, f = _grid(300)  # 90,000 vertices, 178,802 triangles
    small = _grid(3, x0=5.0)
    parts, chunk_of = split_parts({"hull": (v, f), "hull.2": small, "turret": (v, f)})
    hulls = [k for k in parts if k.startswith("hull")]
    assert np.array_equal(parts["hull.2"][0], small[0])  # a number taken stays the part's
    assert sorted(chunk_of) == sorted(k for k in parts if k not in ("hull", "hull.2", "turret"))
    assert {chunk_of[k] for k in chunk_of} == {"hull", "turret"}
    for k, (cv, cf) in parts.items():
        assert len(cv) <= VERT_CAP and cf.max() < len(cv)
    # Nothing lost or changed: the triangles' corners are the same, in the same order.
    for name in ("hull", "turret"):
        mine = [name] + [k for k, o in chunk_of.items() if o == name]
        got = np.concatenate([parts[k][0][parts[k][1]] for k in mine])
        assert np.array_equal(got, v[f])
    assert len(hulls) >= 3


def test_pack_writes_the_game_levels_whole_and_split_chunks_keep_their_joint(tmp_path):
    import json

    from heat3d_ext_reforger.modelpack import Pack

    pack = Pack(tmp_path, "test-game", "1", "test")
    big = _grid(300)
    coarse = _grid(100)
    far = _grid(30)
    turret = _grid(260, x0=10.0)  # 67,600 vertices: over the cap, split in two that both turn
    rotor = (np.array([[-5, 3, 0], [5, 3, 0.1], [0, 3, 5], [0, 3.1, -5]], float), np.array(TET))
    e = pack.add("tank", {"hull": big, "turret": turret, "rotor": rotor}, "ground", "tank",
                 pivots={"turret": [10.5, 0, 1], "rotor": [0, 3, 0]}, axes={"rotor": [0, 1, 0]},
                 levels=[{"hull": coarse, "turret": _grid(50, 10.0)}, {"hull": far, "turret": _grid(10, 10.0)}],
                 sources=[0, 1, 3])
    full = 2 * 299 * 299 + 2 * 259 * 259 + 4
    assert e["tris"] == [full, 2 * 99 * 99 + 2 * 49 * 49, 2 * 29 * 29 + 2 * 9 * 9]
    assert e["levels"] == [0, 1, 3] and e["simplified"] == []
    data = (tmp_path / e["file"]).read_bytes()
    size = int.from_bytes(data[12:16], "little")
    gltf = json.loads(data[20:20 + size])
    nodes = gltf["nodes"]
    lod0 = next(n for n in nodes if n["name"] == "lod0")
    kids = {nodes[i]["name"]: nodes[i] for i in lod0["children"]}
    assert {"hull", "hull.2", "turret", "turret.2", "rotor"} <= set(kids)
    assert kids["turret.2"]["extras"] == {"joint": "yaw", "pivot": [10.5, 0, 1]}
    assert kids["rotor"]["extras"] == {"joint": "spin", "pivot": [0, 3, 0], "axis": [0, 1, 0]}
    counts = [gltf["accessors"][gltf["meshes"][n["mesh"]]["primitives"][0]["attributes"]["POSITION"]]["count"]
              for n in kids.values()]
    assert max(counts) <= 65000
    assert sum(gltf["accessors"][gltf["meshes"][n["mesh"]]["primitives"][0]["indices"]]["count"]
               for n in kids.values()) == 3 * full


def test_far_level_is_light_and_keeps_its_parts():
    from heat3d_ext_reforger.modelpack import FAR_MAX, FAR_MIN, far_target, game_lods, tris

    assert far_target(62000) == FAR_MAX and far_target(3000) == 1000 and far_target(900) == FAR_MIN
    full, coarse = {"hull": _grid(200)}, {"hull": _grid(120)}
    heavy = {"hull": _grid(60), "turret": _grid(30, 5.0), "gun": _grid(12, 9.0)}  # 7,442 + 1,682 + 242 tris
    lods, simplified = game_lods([full, coarse, heavy], "ground")
    assert lods[0] is full and lods[1] is coarse and simplified == [False, False, True]
    assert set(lods[2]) == {"hull", "turret", "gun"}  # every part (and so its joint) kept
    assert FAR_MIN <= tris(lods[2]) <= 1.1 * FAR_MAX
    light = {"hull": _grid(40)}  # 3,042 tris: a game level within the range stays whole
    lods, simplified = game_lods([full, coarse, light], "ground")
    assert lods[2] is light and simplified == [False, False, False]
    # No far level in the game: one simplified from the coarse one, never under FAR_MIN.
    lods, simplified = game_lods([full, {"hull": _grid(30)}], "ground")
    assert simplified == [False, False, True] and FAR_MIN * 0.9 <= tris(lods[2]) < 2 * 29 * 29


def test_pack_simplifies_only_the_levels_the_game_lacks(tmp_path):
    from heat3d_ext_reforger.modelpack import Pack

    pack = Pack(tmp_path, "test-game", "1", "test")
    e = pack.add("box", {"hull": _grid(60)}, "ground", "car")
    assert e["tris"][0] == 2 * 59 * 59 and e["simplified"] == [1, 2]
    assert e["tris"][2] < e["tris"][1] < e["tris"][0]


def test_vehicle_at_each_level_of_its_models_and_every_visible_slot():
    """The body has three levels, the wheel one: level 1 is the body's second level with the wheel's only one. Glass,
    seats, a commander's cupola, a decal, a steering wheel and an antenna are drawn; the supply cargo and the crew
    are not."""
    body = make_xob([("Scene_Root", -1, (0, 0, 0)), ("v_socket", 0, (0, 2, 1)), ("v_wheel", 0, (1, 0.5, 0)),
                     ("v_cupola", 0, (0, 2, -1))],
                    _tets(BODY, [[p[0], p[1] + 0.1, p[2]] for p in BODY])[0],
                    _tets(BODY, [[p[0], p[1] + 0.1, p[2]] for p in BODY])[1],
                    more=[(TET, BODY), (TET[:2], BODY)])
    part = make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE)
    slots = "".join(
        f"""    EntitySlotInfo S{k} {{
     PivotID "{pivot}"
     Prefab "{{00000000000000{10 + k:02d}}}{prefab}"
    }}
""" for k, (pivot, prefab) in enumerate([
            ("v_wheel", "Prefabs/VehParts/Wheels/Wheel.et"), ("v_socket", "Prefabs/Dst/Glass.et"),
            ("v_socket", "Prefabs/VehParts/Seats/Seats.et"), ("v_cupola", "Prefabs/VehParts/Turret/Turret_commander.et"),
            ("v_socket", "Prefabs/VehParts/CoatOfArms_decal.et"), ("v_socket", "Prefabs/Props/SupplyCrate_Vehicle.et"),
            ("v_socket", "Prefabs/Characters/Character.et"), ("v_socket", "Prefabs/VehParts/Antenna_rear.et"),
            ("v_socket", "Prefabs/Generic/SteeringWheelRally_01.et")]))
    car = f"""Vehicle {{
 components {{
  MeshObject "{{01}}" {{
   Object "{{0000000000000009}}Assets/Car.xob"
  }}
  SlotManagerComponent "{{02}}" {{
   Slots {{
{slots}   }}
  }}
 }}
}}
"""
    one = """X {
 components {
  MeshObject "{01}" {
   Object "{0000000000000008}Assets/Part.xob"
  }
 }
}
"""
    files = {"Prefabs/Car.et": car.encode(), "Assets/Car.xob": body, "Assets/Part.xob": part}
    for prefab in ("Prefabs/VehParts/Wheels/Wheel.et", "Prefabs/Dst/Glass.et", "Prefabs/VehParts/Seats/Seats.et",
                   "Prefabs/VehParts/Turret/Turret_commander.et", "Prefabs/VehParts/CoatOfArms_decal.et",
                   "Prefabs/Props/SupplyCrate_Vehicle.et", "Prefabs/Characters/Character.et",
                   "Prefabs/VehParts/Antenna_rear.et", "Prefabs/Generic/SteeringWheelRally_01.et"):
        files[prefab] = one.encode()
    builder = Builder(FS(files))
    b0 = builder.build("Prefabs/Car.et")
    parts = merged_parts(b0)
    # Body, glass, seats, cupola, decal and steering wheel; the antenna slot is an aerial.
    assert len(parts["gear"][1]) == 4 and len(parts["hull"][1]) == 8 + 5 * 4 and len(parts["aerial"][1]) == 4
    assert "turret" not in parts and "turret" not in b0.pivots  # a commander's cupola rides on the hull
    assert builder.level_count(b0) == 3
    assert [builder.level_triangles_of(b0, k) for k in range(3)] == [8 + 28, 4 + 28, 2 + 28]
    b1 = merged_parts(builder.build("Prefabs/Car.et", 1))
    assert len(b1["hull"][1]) == 4 + 20 and len(b1["gear"][1]) == 4
    b9 = merged_parts(builder.build("Prefabs/Car.et", 9))  # past its last level: each model at its last
    assert len(b9["hull"][1]) == 2 + 20
