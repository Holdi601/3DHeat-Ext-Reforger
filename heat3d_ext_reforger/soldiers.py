"""
Arma Reforger's soldiers and civilians for the model pack: every character prefab as the game dresses him.

A character prefab (`Prefabs/Characters/Factions/<side>/<faction>/...`) names his loadout slot by slot - headgear,
jacket, trousers, boots, vest, armoured vest, backpack - and his weapons. Each piece of clothing is a prefab of its
own with the model it is worn as (`WornModel`; a second one, `DeflatedModel`, where another piece is worn over or
under it), the parts of the body it hides (`OverrideMeshesToHide`) and slots of its own (a webbing's pouches, hung on a
bone). All worn models share the body's skeleton, so they are skinned to one pose.

The pose is the game's own: the raised-rifle idle for the kind of weapon he carries (`anims/anm/player/locomotion/`),
with the fingers and the hand on the fore-end from the weapon's `AnimationIKPose`. The weapon hangs on the right
hand's prop bone, its handguard, muzzle device, magazine and optics on the nodes their slots name.

The face is one of the game's heads, chosen by the prefab's name (the game draws lots).
"""

from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass, field

import numpy as np

from .anm import read_animation
from .enfusion import EnfusionError
from .prefab import Chain, _vec, ref
from .vehicles import Builder, _item, angles, frame, place
from .xob import Xob, _quat

BODY = "Prefabs/Characters/Basebody/CharacterBasebody.et"
#: How he stands by what he carries: the raised idle of that kind of weapon.
STANDS = {
    "rifle": "anims/anm/player/locomotion/rifles/IdleTurns/p_rfl_erc_idle_ras_breath.anm",
    "lmg": "anims/anm/player/locomotion/machineguns/IdleTurns/p_lmg_erc_idle_ras_breath.anm",
    "pistol": "anims/anm/player/locomotion/pistols/IdleTurns/p_pst_erc_idle_ras_breath.anm",
    "none": "anims/anm/player/locomotion/unarmed/p_erc_idle.anm",
}
WEAPON_KIND = {"machineguns": "lmg", "handguns": "pistol", "rifles": "rifle"}
#: Prefabs that are no soldier of their own: bases, tutorial copies, random picks and the scenario characters.
NOT_A_SOLDIER = re.compile(r"randomi[sz]ed|tutorial|_variant|_base$|baseloadout|campaign|_KS_", re.I)
#: Look-alikes (a suppressor on the rifle, a passenger of the rally): drawn as the soldier without the ending.
LOOK_ALIKE = re.compile(r"_(S|Rally)$")
#: Surfaces never drawn on a living man: wounds, and the wet layer over the eyes.
NOT_DRAWN = re.compile(r"wound|^eye_(water|occlusion|reflection)|eyelash", re.I)
SIDES = {"US": "us", "USSR": "ussr", "FIA": "fia", "CIV": "civ"}
#: What the game's role names (`#AR-Role_GreenBeret_RTO`) and prefab endings (`_KLMK`) are written out as.
WORDS = {
    "CC": "Vehicle Commander", "GL": "Grenadier", "RTO": "Radio Operator", "SL": "Squad Leader", "LMG": "Machine Gunner",
    "LightAT": "Light Anti-Tank", "AntiTank": "Anti-Tank", "AntiTankAssistant": "Assistant Anti-Tank", "AC": "Armed Civilian",
    "Crew": "Crewman", "KLMK": "(KLMK)", "NI": "(Naval Infantry)", "Guard": "(Guard)", "SF": "Special Forces",
    "Hemet": "Helmet",
}
#: Endings of a prefab's name that tell two soldiers of one role apart.
ENDINGS = re.compile(r"(?:^|_)(KLMK|NI|Guard|Tigerstripe|Elite|Partisan|Rebel|Officer|Driver)(?=_|$)")


#: Parts of the body long trousers cover: hidden where the trousers reach below them (their prefabs do not say so).
UNDER_TROUSERS = ("groin", "leg_l", "leg_r", "calf_l", "calf_r", "calflower_l", "calflower_r")
#: The nodes a bipod's two legs hang on.
BIPOD_LEG = re.compile(r"bipod.*(_left|_right|_l|_r)$", re.I)
#: A close-up level over this many triangles is left out while the next one still has `FULL_MIN`.
FULL_MAX, FULL_MIN = 80_000, 40_000


#: The viewer's joints -> the skeleton's bones.
RIG_BONES = {"pelvis": "Hips", "spine": "Spine2", "neck": "Neck1", "head": "Head",
             "hip_l": "LeftLeg", "knee_l": "LeftKnee", "ankle_l": "LeftFoot",
             "hip_r": "RightLeg", "knee_r": "RightKnee", "ankle_r": "RightFoot",
             "shoulder_l": "LeftArm", "elbow_l": "LeftForeArm", "wrist_l": "LeftHand",
             "shoulder_r": "RightArm", "elbow_r": "RightForeArm", "wrist_r": "RightHand"}


@dataclass
class Worn:
    """One slot of a loadout or of a piece of clothing."""

    name: str
    prefab: str = ""
    pivot: str = ""
    offset: tuple = (0.0, 0.0, 0.0)
    angles: tuple = (0.0, 0.0, 0.0)
    #: The offset and angles while the piece it hangs on is worn as its second model.
    other: tuple | None = None


def loadout(chain: Chain, kind: str = "LoadoutSlotInfo") -> list[Worn]:
    """The slots of a character or a piece of clothing, parents first, children overriding; empty ones left out."""
    found: dict[str, Worn] = {}
    for f in reversed(chain.files):
        for b in f.walk():
            if not b.kind.endswith(kind) or not b.name:
                continue
            s = found.setdefault(b.name, Worn(b.name))
            if b.get("Prefab"):
                s.prefab = ref(b.get("Prefab"))
            if b.get("PivotID"):
                s.pivot = b.get("PivotID").strip('"')
            s.offset = _vec(b, "Offset") or s.offset
            s.angles = _vec(b, "Angles") or s.angles
            o, a = _vec(b, "DeflatedOffset"), _vec(b, "DeflatedAngles")
            if o or a:
                old = s.other or (s.offset, s.angles)
                s.other = (o or old[0], a or old[1])
    return [s for s in found.values() if s.prefab]


@dataclass
class Attached:
    name: str
    prefab: str = ""
    pivot: str = ""
    child: str = ""
    offset: tuple = (0.0, 0.0, 0.0)
    angles: tuple = (0.0, 0.0, 0.0)


def attachments(chain: Chain) -> list[Attached]:
    """What a weapon carries: its attachment slots and its magazine, each with the node it hangs on (`pivot`) and the
    node of its own that goes there (`child`)."""
    found: dict[str, Attached] = {}
    for f in reversed(chain.files):
        for b in f.walk():
            if b.kind != "AttachmentSlot":
                continue
            s = found.setdefault(b.label, Attached(b.label))
            if b.get("Prefab"):
                s.prefab = ref(b.get("Prefab"))
            if b.get("PivotID"):
                s.pivot = b.get("PivotID").strip('"')
            if b.get("ChildPivotID"):
                s.child = b.get("ChildPivotID").strip('"')
            s.offset = _vec(b, "Offset") or s.offset
            s.angles = _vec(b, "Angles") or s.angles
    magazine = chain.first("MuzzleComponent", "MagazineTemplate")
    if magazine:
        found["magazine"] = Attached("magazine", ref(magazine), "slot_magazine", "snap_weapon")
    return [s for s in found.values() if s.prefab]


def weapons(chain: Chain) -> list[str]:
    """The prefabs of the weapons a character carries, by slot number."""
    slots: dict[str, list] = {}
    for f in reversed(chain.files):
        for b in f.walk():
            if b.kind != "CharacterWeaponSlotComponent":
                continue
            s = slots.setdefault(b.name, [99, ""])
            if b.get("WeaponSlotIndex"):
                s[0] = int(float(b.get("WeaponSlotIndex")))
            if "WeaponTemplate" in b.props:
                s[1] = ref(b.get("WeaponTemplate"))
    return [p for _i, p in sorted(slots.values(), key=lambda x: x[0]) if p]


def hidden(chain: Chain) -> set[str]:
    """The parts of the body a piece of clothing hides (`Torso`, `ArmUpper_L`), lower case."""
    out: set[str] = set()
    for f in chain.files:
        for b in f.walk():
            if b.kind == "OverrideMeshesToHide":
                out |= {v.lower() for v in b.values()}
    return out


def area(chain: Chain) -> str:
    """Where on the body a piece is worn (`LoadoutVestArea`)."""
    for f in chain.files:
        for b in f.walk():
            if b.kind == "BaseLoadoutClothComponent":
                for c in b.blocks:
                    if c.kind == "AreaType":
                        return c.name
    return ""


def changes_with(chain: Chain) -> set[str]:
    """The areas that make a piece change to its second model when something is worn there."""
    for f in chain.files:
        for b in f.walk():
            if b.kind == "AreaTypeWhenModelChange":
                return {c.kind for c in b.blocks}
    return set()


def worn_model(chain: Chain, key: str = "WornModel") -> str:
    return ref(chain.first("BaseLoadoutClothComponent", key) or '""')


def matrix(offset, turn) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = angles(turn)
    m[:3, 3] = offset
    return m


def reach(shoulder: np.ndarray, elbow: np.ndarray, hand: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two-bone reach: the rotations (3x3, about the shoulder, then about the moved elbow) that bring the hand to the
    target, the elbow staying on its side; a target out of reach is reached for."""
    a, b = float(np.linalg.norm(elbow - shoulder)), float(np.linalg.norm(hand - elbow))
    to = target - shoulder
    far = float(np.linalg.norm(to))
    axis = to / max(far, 1e-9)
    c = min(max(far, abs(a - b) + 1e-4), a + b - 1e-4)
    along = (a * a - b * b + c * c) / (2 * c)
    out = np.sqrt(max(a * a - along * along, 0.0))
    side = (elbow - shoulder) - axis * float((elbow - shoulder) @ axis)
    n = float(np.linalg.norm(side))
    side = side / n if n > 1e-6 else np.array([0.0, -1.0, 0.0])
    elbow2 = shoulder + axis * along + side * out
    r1 = turn_between(elbow - shoulder, elbow2 - shoulder)
    r2 = turn_between(r1 @ (hand - elbow), shoulder + axis * c - elbow2)
    return r1, r2


def turn_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The shortest rotation taking direction `a` to `b`."""
    a, b = a / max(np.linalg.norm(a), 1e-12), b / max(np.linalg.norm(b), 1e-12)
    v, c = np.cross(a, b), float(a @ b)
    if c < -0.999999:
        other = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
        ax = np.cross(a, other)
        ax /= np.linalg.norm(ax)
        return 2 * np.outer(ax, ax) - np.eye(3)
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k / (1 + c)


def fold_bipod(nodes: list, parts: list[tuple]) -> np.ndarray | None:
    """A weapon's nodes with the bipod's legs turned about their hinges to lie back along the barrel (z forward);
    `parts`: (vertices, the node each hangs on). None when no leg stands out."""
    out, any_leg = np.tile(np.eye(4), (max(1, len(nodes)), 1, 1)), False
    for i, n in enumerate(nodes):
        if n.parent >= 0:
            out[i] = out[n.parent]
        if not BIPOD_LEG.search(n.name) or (n.parent >= 0 and BIPOD_LEG.search(nodes[n.parent].name)):
            continue
        under = np.zeros(len(nodes), bool)
        for k, m in enumerate(nodes):
            under[k] = k == i or (m.parent >= 0 and under[m.parent])
        pts = [p[under[np.broadcast_to(np.minimum(b, len(nodes) - 1), len(p))]] for p, b in parts]
        pts = np.concatenate(pts) if pts else np.empty((0, 3))
        if not len(pts):
            continue
        hinge = n.world[:3, 3]
        to = pts.mean(0) - hinge
        far = float(np.linalg.norm(to))
        if far < 0.05 or abs(to[2]) > 0.7 * far:
            continue
        turn = turn_between(to, np.array([0.0, 0.0, -1.0]))
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = turn, hinge - turn @ hinge
        out[i], any_leg = m, True
    return out if any_leg else None


@dataclass
class Figure:
    items: list = field(default_factory=list)
    models: list = field(default_factory=list)
    notes: list = field(default_factory=list)


class Dresser(Builder):
    """Builds characters from an install's file system."""

    def __init__(self, fs, mats=None) -> None:
        super().__init__(fs, mats)
        self._anims: dict[str, dict] = {}
        self._heads: list[str] | None = None
        self._bipods: dict[str, np.ndarray | None] = {}
        body = self.xob(Chain(fs, BODY).model())
        if body is None:
            raise EnfusionError("the game's body model does not read")
        self.nodes = body.nodes
        self.at = {n.name.lower(): i for i, n in enumerate(self.nodes)}

    def keys(self, path: str) -> dict:
        if path not in self._anims:
            try:
                self._anims[path] = read_animation(self.fs.read(path)).first()
            except (FileNotFoundError, KeyError, EnfusionError):
                self._anims[path] = {}
        return self._anims[path]

    def pose(self, stand: str, grip: str = "") -> np.ndarray:
        """Each bone's matrix in the model frame: standing as `stand` with the hands of `grip` (a weapon's hand pose)."""
        keys = {**self.keys(stand), **(self.keys(grip) if grip else {})}
        if "Hips" not in keys:
            raise EnfusionError(f"{stand}: no pose")
        world: list[np.ndarray] = []
        for n in self.nodes:
            m = n.local
            k = keys.get(n.name) if n.name != "Scene_Root" else None
            if k is not None:
                m = m.copy()
                if k[1] is not None:
                    m[:3, :3] = _quat(k[1])
                if k[0] is not None:
                    m[:3, 3] = k[0]
            world.append(world[n.parent] @ m if n.parent >= 0 else m)
        out = np.array(world)
        target = keys.get("LeftHandIKTarget")
        if target is not None and target[0] is not None and target[1] is not None:
            local = np.eye(4)
            local[:3, :3], local[:3, 3] = _quat(target[1]), target[0]
            self._left_hand(out, out[self.at["righthandprop"]] @ local)
        return out

    def _under_bone(self, root: str) -> np.ndarray:
        i0 = self.at[root]
        sel = np.zeros(len(self.nodes), bool)
        for i, n in enumerate(self.nodes):
            sel[i] = i == i0 or (n.parent >= 0 and sel[n.parent])
        return sel

    def _left_hand(self, world: np.ndarray, target: np.ndarray) -> None:
        """Moves the left arm so its hand is at `target`, turned as it is."""
        s, e, h = (self.at[b] for b in ("leftarm", "leftforearm", "lefthand"))
        r1, r2 = reach(world[s][:3, 3].copy(), world[e][:3, 3].copy(), world[h][:3, 3].copy(), target[:3, 3])
        for bone, turn in (("leftarm", r1), ("leftforearm", r2)):
            sel, c = self._under_bone(bone), world[self.at[bone]][:3, 3].copy()
            world[sel, :3, :3] = turn @ world[sel, :3, :3]
            world[sel, :3, 3] = (world[sel, :3, 3] - c) @ turn.T + c
        turn = target[:3, :3] @ world[h][:3, :3].T
        sel, c = self._under_bone("lefthand"), world[h][:3, 3].copy()
        world[sel, :3, :3] = turn @ world[sel, :3, :3]
        world[sel, :3, 3] = (world[sel, :3, 3] - c) @ turn.T + c

    # --- pieces ------------------------------------------------------------------------------------------------

    def _moves(self, x: Xob, world: np.ndarray) -> np.ndarray:
        """Each node of a worn model: the matrix from its rest place to the pose, by its name in the body's skeleton
        (a node the body lacks moves with its parent; so do the face's: every head has its own places for them)."""
        out = np.tile(np.eye(4), (max(1, len(x.nodes)), 1, 1))
        face = np.zeros(len(x.nodes) + 1, bool)
        for i, n in enumerate(x.nodes):
            face[i] = n.parent >= 0 and (face[n.parent] or x.nodes[n.parent].name.lower() == "head")
            k = self.at.get(n.name.lower())
            if k is not None and not face[i]:
                out[i] = world[k] @ np.linalg.inv(n.world)
            elif n.parent >= 0:
                out[i] = out[n.parent]
        return out

    def _folded(self, model: str, x: Xob) -> np.ndarray | None:
        """Each node of a weapon with its bipod's legs folded back along the barrel; None: it has none standing."""
        if model not in self._bipods:
            self._bipods[model] = fold_bipod(x.nodes, [
                (m.positions, m.bones[np.arange(len(m.bones)), m.weights.argmax(1)] if m.bones is not None else m.node)
                for m in self.meshes(model, 0)])
        return self._bipods[model]

    def _wear(self, fig: Figure, model: str, world, level: int, overrides=None, at: np.ndarray | None = None,
              hide: set[str] = frozenset()) -> None:
        """A model on the figure: skinned to the pose, or whole at `at`."""
        x = self.xob(model)
        if x is None:
            fig.notes.append(f"{model.rsplit('/', 1)[-1]}: not read")
            return
        fig.models.append(model)
        moves = self._moves(x, world) if at is None else self._folded(model, x)
        gone = self._hidden_boxes(x, hide) if hide else []
        for mesh in self.meshes(model, level):
            if NOT_DRAWN.search(mesh.material) or any(_same_place(mesh.submesh.bounds, b) for b in gone):
                continue
            mid, uv = self.surface(x, mesh, overrides)
            if mid is None:
                continue
            p = mesh.positions
            if moves is None:
                pass
            elif mesh.bones is not None:
                m = np.einsum("vk,vkij->vij", mesh.weights, moves[np.minimum(mesh.bones, len(moves) - 1)][..., :3, :])
                p = np.einsum("vij,vj->vi", m[..., :3], p) + m[..., 3]
            else:
                m = moves[np.minimum(mesh.node, len(moves) - 1)]
                p = np.einsum("vij,vj->vi", m[:, :3, :3], p) + m[:, :3, 3]
            if at is not None:
                p = place(at, p)
            f = mesh.faces[:, ::-1]  # the frame change mirrors: turn the triangles back outward
            fig.items.append(_item(frame(p), f, uv, np.full(len(f), mid, np.int64)))

    @staticmethod
    def _hidden_boxes(x: Xob, hide: set[str]) -> list[tuple]:
        """The bounds of the body's submeshes named in `hide` (`Basebody_Torso` for `torso`), on its finest level."""
        out = []
        for name, s in zip(x.object_names(), x.lods[0].submeshes):
            if name.lower().split("_", 1)[-1] in hide or name.lower() in hide:
                out.append(s.bounds)
        return out

    def _under_trousers(self, model: str) -> set[str]:
        x = self.xob(model) if model else None
        if x is None or not x.lods or not x.lods[0].submeshes:
            return set()
        hem = min(s.bounds[1] for s in x.lods[0].submeshes)
        body = self.xob(Chain(self.fs, BODY).model())
        return {n.lower().split("_", 1)[-1] for n, s in zip(body.object_names(), body.lods[0].submeshes)
                if n.lower().split("_", 1)[-1] in UNDER_TROUSERS and s.bounds[1] > hem - 0.02}

    def heads(self) -> list[str]:
        if self._heads is None:
            self._heads = sorted(p for p in self.fs.find("Prefabs/Characters/Heads/", ".et")
                                 if not re.search(r"camo|basebody|_old|_base", p.rsplit("/", 1)[-1], re.I))
        return self._heads

    def face(self, stem: str, side: str) -> tuple[str, str]:
        """(head, body) prefabs: one of the game's heads by the soldier's name, with a body of its skin."""
        pick = {"us": r"White|Black", "ussr": r"White|Asian"}.get(side, r"White")
        heads = [h for h in self.heads() if re.search(pick, h)] or self.heads()
        head = heads[zlib.crc32(stem.encode()) % len(heads)] if heads else ""
        m = re.search(r"Head_(Black|Asian)_(\d+)", head)
        return head, f"Prefabs/Characters/Basebody/CharacterBasebody_{m.group(1)}_{m.group(2)}.et" if m else BODY

    def weapon(self, fig: Figure, prefab: str, world: np.ndarray, at: np.ndarray, level: int, depth: int = 0) -> None:
        chain = Chain(self.fs, prefab)
        model = chain.model()
        x = self.xob(model) if model else None
        if x is None:
            fig.notes.append(f"{prefab.rsplit('/', 1)[-1]}: no model")
            return
        self._wear(fig, model, world, level, chain.materials(), at=at)
        for s in attachments(chain):
            sub = Chain(self.fs, s.prefab)
            child = sub.model()
            cx = self.xob(child) if child else None
            if cx is None or depth > 2:
                continue
            i, k = x.node_index(s.pivot) if s.pivot else -1, cx.node_index(s.child) if s.child else -1
            m = at @ (x.nodes[i].world if i >= 0 else np.eye(4)) @ matrix(s.offset, s.angles)
            if k >= 0:
                m = m @ np.linalg.inv(cx.nodes[k].world)
            self.weapon(fig, s.prefab, world, m, level, depth + 1)

    # --- one soldier -------------------------------------------------------------------------------------------

    def carried(self, chain: Chain) -> tuple[str, str]:
        """(the weapon in his hands, how he stands): his first rifle or machine gun, else a pistol."""
        best = ("", "none")
        for p in weapons(chain):
            kind = WEAPON_KIND.get(p.split("/")[2].lower() if p.count("/") > 2 else "")
            if kind in ("rifle", "lmg"):
                return p, kind
            if kind == "pistol" and not best[0]:
                best = (p, kind)
        return best

    def dress(self, prefab: str, side: str, level: int = 0) -> tuple[Figure, np.ndarray, str]:
        """(the figure, the bones' matrices, the weapon's prefab) of a character at one level of detail."""
        fig = Figure()
        chain = Chain(self.fs, prefab)
        gun, kind = self.carried(chain)
        grip = ""
        if gun:
            grip = ref(Chain(self.fs, gun).first("ItemAnimationAttributes", "AnimationIKPose") or '""')
        world = self.pose(STANDS[kind], grip)
        worn = [(s, Chain(self.fs, s.prefab)) for s in loadout(chain)]
        areas = {area(c) for _s, c in worn} - {""}
        hide: set[str] = set()
        for s, c in worn:
            hide |= hidden(c)
            if area(c) == "LoadoutPantsArea":
                hide |= self._under_trousers(worn_model(c) or c.model())
            self._piece(fig, s, c, world, areas, level)
        head, body = self.face(prefab.rsplit("/", 1)[-1], side)
        for p, gone in ((body, hide), (head, hide)):
            c = Chain(self.fs, p)
            if c.model():
                self._wear(fig, c.model(), world, level, c.materials(), hide=gone)
        if gun:
            self.weapon(fig, gun, world, world[self.at["righthandprop"]], level)
        return fig, world, gun

    def _piece(self, fig: Figure, s: Worn, chain: Chain, world, areas: set[str], level: int, second: bool = False,
               depth: int = 0) -> None:
        model, other = worn_model(chain), worn_model(chain, "DeflatedModel")
        changed = bool(other) and bool(changes_with(chain) & areas)
        model = (other if changed else model) or chain.model()
        x = self.xob(model) if model and not model.lower().endswith("common/models/default.xob") else None
        if x is not None:
            bone = self.at.get(s.pivot.lower()) if s.pivot else None
            body_model = any(n.name.lower() == "hips" for n in x.nodes)
            if body_model or bone is None:
                if body_model:
                    self._wear(fig, model, world, level, chain.materials())
            else:
                offset, turn = s.other if second and s.other else (s.offset, s.angles)
                self._wear(fig, model, world, level, chain.materials(), at=world[bone] @ matrix(offset, turn))
        if depth < 3:
            for sub in loadout(chain):
                self._piece(fig, sub, Chain(self.fs, sub.prefab), world, areas, level, changed or second, depth + 1)


def _same_place(a: tuple, b: tuple) -> bool:
    """Whether two submeshes' bounds are one part at two levels of detail (corners within 3 cm)."""
    return bool(np.abs(np.asarray(a) - np.asarray(b)).max() < 0.03)


def merged(fig: Figure) -> dict:
    vs, fs, at = [], [], 0
    for v, f, _uv, _m in fig.items:
        vs.append(v)
        fs.append(f + at)
        at += len(v)
    if not vs:
        raise EnfusionError("nothing to draw")
    return {"hull": (np.concatenate(vs), np.concatenate(fs), np.concatenate([i[2] for i in fig.items]),
                     np.concatenate([i[3] for i in fig.items]))}


def rig_of(world: np.ndarray, at: dict[str, int], pose: str, armed: bool) -> dict | None:
    from . import rig

    pts = {j: frame(world[at[b.lower()]][:3, 3]).tolist() for j, b in RIG_BONES.items() if b.lower() in at}
    return rig.rig_block(pts, RIG_BONES, pose=pose, armed=armed)


def written_out(words: str) -> str:
    """`GreenBeret_RTO` -> `Green Beret Radio Operator`."""
    out = [WORDS.get(w) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", w) for w in words.split("_") if w]
    return " ".join(out)


def role_key(chain: Chain) -> str:
    """The game's own name of a character's role (`#AR-Role_Medic` -> `Medic`), child first."""
    for f in chain.files:
        for b in f.walk():
            if b.kind == "m_UIInfo" and "Role_" in b.get("Name"):
                return b.get("Name").strip('"').split("Role_", 1)[1]
    return ""


def describe(item: dict, role: str = "") -> dict:
    """A catalogue soldier (`gear.equipment`, kind `man`) as the pack names him; `role`: the game's role name."""
    faction = {"US_Army": "US", "USSR_Army": "USSR"}.get(item["faction"], item["faction"])
    side = "civ" if item.get("side") == "civ" else SIDES.get(faction, faction.lower())
    word = re.sub(r"^Character_(USSR|US|FIA|CIV)(_|$)", "", item["id"])
    nation = {"us": "US", "ussr": "USSR", "fia": "FIA", "civ": "Civilian"}.get(side, faction)
    if side == "civ":
        label = written_out(word)
    else:
        label = written_out(role) or written_out(word)
        for m in ENDINGS.findall(word):
            if m.lower() not in label.lower():
                label += " " + written_out(m)
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    name = f"{nation} {label}".strip()
    return {"id": item["id"], "name": name, "side": side, "role": slug, "faction": nation, "prefab": item["prefab"],
            "names": [f"arma-reforger-soldier:{side}:{slug}", name]}


def soldiers(items: list[dict], fs=None) -> list[dict]:
    """The characters to write, each with its look-alikes as `aliases`."""
    men = {i["id"]: i for i in items if i["kind"] == "man" and not NOT_A_SOLDIER.search(i["id"])}
    out: dict[str, dict] = {}
    for k, i in men.items():
        if LOOK_ALIKE.sub("", k) in men and LOOK_ALIKE.search(k):
            continue
        out[k] = {**describe(i, role_key(Chain(fs, i["prefab"])) if fs is not None else ""), "aliases": []}
    for k in men:
        own = LOOK_ALIKE.sub("", k)
        if own != k and own in out:
            out[own]["aliases"].append(k)
    taken: dict[str, int] = {}
    for d in out.values():  # two soldiers of one role (the scout of the Scouts and the line's): the later one keeps its id
        taken[d["name"]] = taken.get(d["name"], 0) + 1
        if taken[d["name"]] > 1:
            d["name"] = f"{d['name']} {taken[d['name']]}"
            d["names"] = [d["names"][0] + f"-{taken[d['names'][1]]}", d["name"]]
    return list(out.values())


def write(fs, pack, items: list[dict], mats=None, only=None, force: bool = False) -> tuple[int, int, int]:
    """The soldiers of the catalogue into a pack: (written, unchanged, failed)."""
    from .modelpack import pick_levels, tris

    found = [d for d in soldiers(items, fs)
             if not only or any(o.lower() in f"{d['id']} {d['name']}".lower() for o in only)]
    print(f"arma-reforger: {len(found)} soldiers and civilians", flush=True)
    if not found:
        return 0, 0, 0
    dresser = Dresser(fs, mats)
    done = same = failed = 0
    for d in found:
        chain = Chain(fs, d["prefab"])
        texts = list(chain.texts)
        for s in loadout(chain):
            texts += Chain(fs, s.prefab).texts
        fp = hashlib.sha256("\n".join(texts + [d["name"]]).encode()).hexdigest()[:20]
        if not force and pack.fresh(d["id"], fp):
            same += 1
            continue
        try:
            fig, world, gun = dresser.dress(d["prefab"], d["side"])
            count = max(dresser.levels(m) for m in fig.models)
            built = [merged(fig)] + [merged(dresser.dress(d["prefab"], d["side"], k)[0]) for k in range(1, count)]
            first = int(len(built) > 1 and tris(built[0]) > FULL_MAX and tris(built[1]) >= FULL_MIN)
            built = built[first:]
            chosen = pick_levels([tris(b) for b in built])
            block = rig_of(world, dresser.at, "raised" if gun else "idle", bool(gun))
            extra = {"name": d["name"], "names": d["names"], "side": d["side"], "role": d["role"],
                     "faction": d["faction"], "nation": d["faction"], "prefab": d["prefab"], "notes": fig.notes[:4],
                     "type": ("civilian " if d["side"] == "civ" else "soldier ") + d["role"],
                     "weapon": gun.rsplit("/", 1)[-1][:-3] if gun else ""}
            if block:
                extra.update(rig=block, pose=block["pose"])
            e = pack.add(d["id"], built[0], "person", "civilian" if d["side"] == "civ" else "soldier",
                         fingerprint=fp, levels=[built[k] for k in chosen[1:]], sources=[k + first for k in chosen], mats=dresser.mats,
                         extra=extra, aliases=d["aliases"])
            done += 1
            print(f"  {d['id']}: {d['name']}, {e['tris']} tris, {e['height']} m{'' if block else ', NO RIG'}"
                  f"{'; ' + '; '.join(fig.notes[:2]) if fig.notes else ''}", flush=True)
        except Exception as exc:  # noqa: BLE001 - one soldier never stops the rest
            failed += 1
            print(f"  {d['id']}: FAILED {exc}", flush=True)
        if done and done % 20 == 0:
            pack.save()
    return done, same, failed
