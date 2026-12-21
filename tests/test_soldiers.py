"""Soldiers: animations, what a character wears and carries, his arms and his weapon, on data made up here."""

import struct

import numpy as np
import pytest

from heat3d_ext_reforger import soldiers as sol
from heat3d_ext_reforger.anm import read_animation
from heat3d_ext_reforger.enfusion import EnfusionError
from heat3d_ext_reforger.materials import Materials
from heat3d_ext_reforger.prefab import Chain, parse
from heat3d_ext_reforger.xob import Node, Xob

from .test_materials import make_edds, solid
from .test_models import CUBE, FS, TET, make_xob


def make_anm(frames: int, bones: dict) -> bytes:
    """{bone: (offset keys, rotation keys)}, each a list of values or of (frame, value)."""
    names = b"".join(n.encode() + b"\0" for n in bones)
    head = struct.pack("<4H", frames, 30, len(bones), len(names)) + names
    data = b""
    for offsets, turns in bones.values():
        head += struct.pack("<4H6f", len(offsets), len(turns), 0, 0, -1.0, 2 / 65535, -1.0, 2 / 65535, 0, 0)
        for keys in (offsets, turns):
            timed = len(keys) != frames
            if timed:
                data += struct.pack(f"<{len(keys)}H", *[t for t, _v in keys])
            for k in keys:
                data += struct.pack(f"<{len(k[1] if timed else k)}H", *[round((x + 1) / 2 * 65535) for x in (k[1] if timed else k)])
    body = b"".join(t + struct.pack(">I", len(d)) + d for t, d in ((b"HEAD", head), (b"DATA", data)))
    return b"FORM" + struct.pack(">I", 12 + len(body)) + b"ANIM" + b"SET7" + struct.pack(">I", len(body)) + body


def test_an_animations_keys_with_and_without_times():
    a = read_animation(make_anm(2, {
        "Hips": ([(0, (0, 0.5, 0))], [(0, 0, 0, 1), (0, 1, 0, 0)]),  # one timed offset, a turn on every frame
        "Head": ([], [(1, (1, 0, 0, 0))]),
    }))
    assert (a.frames, a.rate) == (2, 30) and a.bones["Head"].turn_times.tolist() == [1]
    first = a.first()
    np.testing.assert_allclose(first["Hips"][0], [0, 0.5, 0], atol=1e-4)
    np.testing.assert_allclose(first["Hips"][1], [0, 0, 0, 1], atol=1e-4)
    assert first["Head"][0] is None


def test_a_broken_animation_is_refused():
    data = make_anm(1, {"Hips": ([(0, 0, 0)], [(0, 0, 0, 1)])})
    with pytest.raises(EnfusionError):
        read_animation(b"FORM" + bytes(40))
    short = data[:-4]
    with pytest.raises(EnfusionError):
        read_animation(short[: data.index(b"DATA") + 8 + 4])


BASE = """SCR_ChimeraCharacter {
 components {
  BaseLoadoutManagerComponent "{1}" {
   Slots {
    LoadoutSlotInfo Helmet {
     Prefab "{0000000000000001}Prefabs/Helmet.et"
     Offset 0 0.1 0
    }
    LoadoutSlotInfo Boots {
     Prefab "{0000000000000002}Prefabs/Boots.et"
    }
    LoadoutSlotInfo Vest {
    }
   }
  }
  CharacterWeaponSlotComponent "{2}" {
   WeaponSlotIndex 1
   WeaponTemplate "{0000000000000003}Prefabs/Weapons/Handguns/M9/Handgun_M9.et"
  }
  CharacterWeaponSlotComponent "{3}" {
   WeaponSlotIndex 0
   WeaponTemplate "{0000000000000004}Prefabs/Weapons/Rifles/M16/Rifle_M16.et"
  }
 }
}"""
CHILD = """SCR_ChimeraCharacter : "{0000000000000005}Base.et" {
 components {
  BaseLoadoutManagerComponent "{1}" {
   Slots {
    LoadoutSlotInfo Helmet {
     Prefab "{0000000000000006}Prefabs/Beret.et"
    }
   }
  }
  SCR_CharacterControllerComponent "{9}" {
   m_UIInfo SCR_UIInfo "{8}" {
    Name "#AR-Role_AntiTank"
   }
  }
 }
}"""


def test_a_character_wears_his_parents_clothes_but_his_own_hat():
    c = Chain(FS({"Child.et": CHILD.encode(), "Base.et": BASE.encode()}), "Child.et")
    worn = {s.name: s for s in sol.loadout(c)}
    assert set(worn) == {"Helmet", "Boots"}  # an empty slot is no piece
    assert worn["Helmet"].prefab == "Prefabs/Beret.et" and worn["Helmet"].offset == (0.0, 0.1, 0.0)
    assert [w.rsplit("/", 1)[-1] for w in sol.weapons(c)] == ["Rifle_M16.et", "Handgun_M9.et"]


def test_the_rifle_is_in_his_hands_not_the_pistol():
    d = object.__new__(sol.Dresser)
    c = Chain(FS({"Base.et": BASE.encode()}), "Base.et")
    assert d.carried(c) == ("Prefabs/Weapons/Rifles/M16/Rifle_M16.et", "rifle")


def test_what_a_piece_of_clothing_hides_and_where_it_is_worn():
    text = """GenericEntity {
 components {
  BaseLoadoutClothComponent "{1}" {
   AreaType LoadoutVestArea "{2}" {
   }
   WornModel "{0000000000000001}Assets/Vest.xob"
   DeflatedModel "{0000000000000002}Assets/Vest_flat.xob"
   OverrideMeshesToHide {
    "Torso"
    "ArmUpper_L"
   }
   AreaTypeWhenModelChange {
    LoadoutBackpackArea "{3}" {
    }
   }
  }
 }
}"""
    c = Chain(FS({"Vest.et": text.encode()}), "Vest.et")
    assert sol.area(c) == "LoadoutVestArea" and sol.changes_with(c) == {"LoadoutBackpackArea"}
    assert sol.hidden(c) == {"torso", "armupper_l"}
    assert sol.worn_model(c) == "Assets/Vest.xob" and sol.worn_model(c, "DeflatedModel") == "Assets/Vest_flat.xob"


def test_a_weapons_slots_go_by_the_name_before_the_brace():
    text = """GenericEntity {
 components {
  AttachmentSlotComponent "{1}" {
   AttachmentSlot InventoryStorageSlot Handguard {
    PivotID "slot_handguard"
    ChildPivotID "snap_hand_guard"
    Prefab "{0000000000000001}Prefabs/Handguard.et"
   }
   AttachmentSlot InventoryStorageSlot Optic {
    PivotID "slot_optics"
   }
  }
  MuzzleComponent "{2}" {
   MagazineTemplate "{0000000000000002}Prefabs/Mag.et"
  }
 }
}"""
    assert parse(text).blocks[0].blocks[0].blocks[0].blocks[0].label == "Handguard"
    got = {s.name: s for s in sol.attachments(Chain(FS({"Rifle.et": text.encode()}), "Rifle.et"))}
    assert set(got) == {"Handguard", "magazine"}
    assert (got["Handguard"].pivot, got["Handguard"].child) == ("slot_handguard", "snap_hand_guard")
    assert got["magazine"].prefab == "Prefabs/Mag.et"


def test_an_arm_reaches_its_target_with_bones_of_the_same_length():
    s, e, h = np.array([0, 1.4, 0]), np.array([0.05, 1.1, -0.05]), np.array([0, 0.85, 0.1])
    goal = np.array([0.1, 1.3, 0.4])
    r1, r2 = sol.reach(s, e, h, goal)
    e2 = s + r1 @ (e - s)
    h2 = e2 + r2 @ (r1 @ (h - e))
    np.testing.assert_allclose(h2, goal, atol=1e-6)
    far = np.array([0, 1.4, 5.0])
    r1, r2 = sol.reach(s, e, h, far)
    h2 = s + r1 @ (e - s) + r2 @ (r1 @ (h - e))
    assert abs(h2[0]) < 0.05 and h2[2] > 0.5  # out of reach: stretched towards it


def test_opposite_directions_turn_by_a_half_circle():
    a = np.array([0, 0, 1.0])
    np.testing.assert_allclose(sol.turn_between(a, -a) @ a, -a, atol=1e-9)


def node(name: str, parent: int, at) -> Node:
    m = np.eye(4)
    m[:3, 3] = at
    return Node(name, parent, m, m)


def test_a_standing_bipod_is_folded_along_the_barrel():
    nodes = [node("Scene_Root", -1, (0, 0, 0)), node("bipod", 0, (0, 0, 0.5)), node("bipod_leg_left", 1, (0, 0, 0.5)),
             node("bipod_leg_right", 1, (0, 0, 0.5))]
    leg = np.array([[0.02, -0.1, 0.5], [0.05, -0.3, 0.5]])
    v, b = np.concatenate([leg, leg * [-1, 1, 1], [[0, 0, 0.3]]]), np.array([2, 2, 3, 3, 0])
    turned = sol.fold_bipod(nodes, [(v, b)])
    for i in (2, 3):
        p = (turned[i] @ np.append(v[b == i].mean(0), 1))[:3]
        assert abs(p[1]) < 0.03 and p[2] < 0.35  # back along the barrel
    np.testing.assert_allclose(turned[0], np.eye(4))
    lying = np.array([[0.02, 0, 0.3], [0.02, 0, 0.1]])
    assert sol.fold_bipod(nodes, [(lying, np.array([2, 2]))]) is None


def test_the_nodes_of_a_face_move_whole_with_the_head():
    """Every head has its own places for them: following the body's by name creased the faces."""
    d = object.__new__(sol.Dresser)
    d.at = {"head": 0, "eyelid_l": 1}
    world = np.tile(np.eye(4), (2, 1, 1))
    world[0][:3, 3], world[1][:3, 3] = [0, 2, 0], [9, 9, 9]
    x = object.__new__(Xob)
    x.nodes = [node("Scene_Root", -1, (0, 0, 0)), node("Head", 0, (0, 1.5, 0)), node("Eyelid_L", 1, (0, 1.6, 0.1))]
    moves = d._moves(x, world)
    np.testing.assert_allclose(moves[1][:3, 3], [0, 0.5, 0])
    np.testing.assert_allclose(moves[2], moves[1])


def test_a_skinned_submesh_gives_every_bone_with_its_weight():
    (m,) = Xob(make_xob([("Scene_Root", -1, (0, 0, 0)), ("Hips", 0, (0, 0, 0)), ("Head", 1, (0, 1, 0))], TET, CUBE,
                        node_of_vertex=[1, 1, 2, 2])).mesh(0)
    assert m.bones.shape == m.weights.shape == (4, 4)
    assert m.bones[np.arange(4), m.weights.argmax(1)].tolist() == [1, 1, 2, 2]
    np.testing.assert_allclose(m.weights.sum(1), 1)
    (plain,) = Xob(make_xob([("Scene_Root", -1, (0, 0, 0))], TET, CUBE)).mesh(0)
    assert plain.bones is None and plain.weights is None


def test_a_uniform_of_one_layer_keeps_its_camouflage():
    """A layered material without a mask came out as one flat colour."""
    camo = np.zeros((4, 4, 4), np.uint8)
    camo[:, :2], camo[:, 2:] = (90, 100, 60, 255), (40, 50, 30, 255)
    fs = FS({"bdu.emat": b'MatPBRMulti {\n BCR_1 "{0000000000000001}camo.edds"\n Color_1 1 1 1 1\n}',
             "camo.edds": make_edds([camo]), "x.edds": make_edds([solid(4, 4, (1, 1, 1, 255))])})
    m = Materials(fs).get("bdu.emat")
    assert m.image[0, 0, :3].tolist() == [90, 100, 60] and m.image[0, 3, :3].tolist() == [40, 50, 30]


def man(stem: str, side: str, faction: str) -> dict:
    return {"id": stem, "kind": "man", "side": side, "faction": faction, "prefab": f"{stem}.et"}


def test_the_names_a_soldier_goes_by():
    items = [man("Character_US_Medic", "blufor", "US_Army"), man("Character_USSR_AR_KLMK", "opfor", "USSR_Army"),
             man("Character_USSR_Rifleman_S", "opfor", "USSR_Army"), man("Character_USSR_Rifleman", "opfor", "USSR_Army"),
             man("Character_CIV_Farmer_1", "civ", "CIV"), man("Character_US_Randomized", "blufor", "US_Army"),
             man("Character_US_Scout_Medic", "blufor", "US_Army"),
             {"id": "Rifle_M16", "kind": "weapon"}]
    fs = FS({"Character_US_Medic.et": CHILD.replace("AntiTank", "Medic").encode(), "Base.et": BASE.encode(),
             "Character_US_Scout_Medic.et": CHILD.replace("AntiTank", "Medic").encode()})
    got = {d["id"]: d for d in sol.soldiers(items, fs)}
    assert set(got) == {"Character_US_Medic", "Character_USSR_AR_KLMK", "Character_USSR_Rifleman", "Character_CIV_Farmer_1",
                        "Character_US_Scout_Medic"}
    assert got["Character_US_Medic"]["names"] == ["arma-reforger-soldier:us:medic", "US Medic"]
    assert got["Character_US_Scout_Medic"]["name"] == "US Medic 2"  # the same role: told apart
    assert got["Character_USSR_Rifleman"]["aliases"] == ["Character_USSR_Rifleman_S"]
    assert got["Character_USSR_AR_KLMK"]["name"].endswith("(KLMK)")
    assert got["Character_CIV_Farmer_1"]["side"] == "civ" and got["Character_CIV_Farmer_1"]["name"].startswith("Civilian")


def test_the_figures_rig_has_every_joint():
    at = {b.lower(): k for k, b in enumerate(sol.RIG_BONES.values())}
    where = {"pelvis": (0, 1, 0), "spine": (0, 1.2, 0), "neck": (0, 1.5, 0), "head": (0, 1.6, 0)}
    for s, x in (("l", -0.15), ("r", 0.15)):
        where |= {f"hip_{s}": (x, 0.95, 0), f"knee_{s}": (x, 0.5, 0.03), f"ankle_{s}": (x, 0.1, 0),
                  f"shoulder_{s}": (x, 1.4, 0), f"elbow_{s}": (x * 2, 1.15, 0), f"wrist_{s}": (x * 2, 1.1, 0.25)}
    world = np.tile(np.eye(4), (len(at), 1, 1))
    for joint, bone in sol.RIG_BONES.items():
        world[at[bone.lower()]][:3, 3] = where[joint]
    r = sol.rig_of(world, at, "raised", True)
    assert r["format"] == 1 and r["armed"] is True and set(r["points"]) == set(sol.RIG_BONES)
    assert r["points"]["hip_l"][2] < 0 < r["points"]["hip_r"][2]  # his left is -z


def test_a_persons_names_stay_as_given(tmp_path):
    from heat3d_ext_reforger.modelpack import Pack

    v = np.array([[0, 0, 0], [0.4, 0, 0], [0, 1.8, 0], [0, 0, 0.5]], np.float32)
    pack = Pack(tmp_path, "arma-reforger", "b", "test")
    pack.add("Character_US_Medic", {"hull": (v, np.array(TET))}, "person", "soldier", extra={
        "name": "US Medic", "names": ["arma-reforger-soldier:us:medic", "US Medic"], "type": "soldier medic"})
    e = pack.index["units"]["Character_US_Medic"]
    assert e["domain"] == "person" and e["type"] == "soldier medic"
    assert "arma-reforger-soldier:us:medic" in [e["name"], *e["names"]]
