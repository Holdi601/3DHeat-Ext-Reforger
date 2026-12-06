"""
Arma Reforger's vehicles as a local model pack (`models` command): each vehicle prefab of the catalogue built from
its own models, in the parts the 3DHeat viewer moves.

A vehicle is its prefab's model (`MeshObject`) plus what its slots hold: wheels, the turret, rotors, doors, roofs,
glass, seats, cockpit panels, cupolas, antennas and decals, each hung on its node (`PivotID`) with the slot's offset
and angles; a turret's weapons hang on its gun node, a mount's on the mount. Every model is read whole at one of its
own levels of detail (`build(prefab, level)`, a model with fewer levels at its last), interior and decals included:
only the water-culling helper surfaces (`WaterErase`) are left out. Slots left out (SKIP_SLOT): characters, items,
magazines and ammunition, the supply cargo (shown only while the vehicle carries supplies), shadow, sound, light
and virtual-arsenal helpers.

Parts: what follows a wheel or track node or sits in a wheel slot is `gear` (steering wheels, spare tyres, dials and
the wheels of sights are not running gear); the turret slot's model (or, without one, what follows the model's own
turret node) is `turret`, pivoting on its turret node; what follows a gun or barrel node under it, and the weapons,
are `gun`, pivoting on the gun node; a helicopter's main rotor is `rotor` and its tail rotor `rotor.2`, each
spinning about its shaft (`rotor_axes`). The rest is the `hull`.

Aerials: radio antennas, whips and masts would make a vehicle look far taller than it is, so they are told apart -
by name (a node or material called antenna, aerial or whip) or by shape (a thin, long, mostly upright piece, with the
small bits along it, that reaches above everything else). On the hull they are the part `aerial`; on a turret or
gun they stay with it (they turn with it). Either way they are left out of the vehicle's size.

Hit regions (`dm`): each hit zone of the prefabs (`ColliderNames`) as the surface of its colliders, and the
armour of the hull's triangle-mesh colliders split by game material, as `armour_<n>mm` plates with their
thickness.

Materials: each mesh keeps its UV set and its material (`materials.py`): the model's own, or the one its prefab
assigns in its place (`MaterialAssignClass`); materials the game never draws (light portals, helpers, decals with
no colour of their own) are left out. A part's triangles are `(vertices, faces, uv, face material ids)`.

The model's own frame is x right, y up, z forward (left-handed); the pack's is x forward, y up, z right, so the
triangles' order is turned to keep them facing out.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field

import numpy as np

from .enfusion import EnfusionError
from .materials import Materials
from .prefab import Chain, Slot
from .xob import Xob, colliders

#: Helper surfaces the game never draws as the vehicle (the volume that keeps water out of a hull).
SKIP_MATERIAL = re.compile(r"WaterErase", re.I)
#: Slot prefabs that are not the vehicle as it stands: crew, items, magazines and ammunition, the supply cargo (the
#: game hides it while the vehicle carries no supplies, as it starts), and helpers (shadow, sound, light, probes,
#: virtual-arsenal slots, a periscope's stand-in weapon).
SKIP_SLOT = re.compile(r"/Lights/|Character|/Items/|Magazine|AmmoStorage|/Ammo/|Grenade|Emissive|Probe|Supply|"
                       r"shadow|Sound|VirtualSlot|DummyWeapon", re.I)
GEAR_NODE = re.compile(r"wheel|tire|tyre|track|sprocket|idler|roadwheel", re.I)
#: Wheels that are not running gear: steering and control wheels, dials, spare tyres.
NOT_GEAR_NODE = re.compile(r"steer|dashboard|elevation|intensity|reticle|pressure|spare|hand_?wheel", re.I)
#: Radio antennas by node or material name.
AERIAL_NAME = re.compile(r"antenn|aerial|whip", re.I)
#: An aerial by its shape: a piece at most AERIAL_RADIUS m about its axis, AERIAL_LENGTH m long or longer, its axis
#: at least AERIAL_UPRIGHT (the cosine to the vertical) upright; with the bits up to AERIAL_BIT m across within
#: AERIAL_NEAR m of it (tips, joints), when it reaches higher than all the rest.
AERIAL_RADIUS = 0.05
AERIAL_LENGTH = 0.3
AERIAL_UPRIGHT = 0.5
AERIAL_BIT = 0.15
AERIAL_NEAR = 0.06
TURRET_NODE = re.compile(r"^v_turret(_0?1)?$|^v_turret_?base$|^turret$", re.I)
GUN_NODE = re.compile(r"^v_gun(_0?1)?$|^v_cannon|^v_barrel|^gun$|^v_weapon(_0?1)?$", re.I)
TAIL_NODE = re.compile(r"tail", re.I)
#: Turret slots that are not the vehicle's turret: a commander's cupola or periscope.
CUPOLA = re.compile(r"commander|cupola|periscope", re.I)
ROTOR_NODE = re.compile(r"^v_rotor$|^v_rotor_main|^v_main_?rotor|^v_mainrotor", re.I)
TAIL_ROTOR_NODE = re.compile(r"^v_tail_?rotor$|^v_rotor_tail$", re.I)
#: Hit zone classes by the game's class name.
ZONE_GROUP = (("Engine", "engine"), ("Fuel", "fuel"), ("Gearbox", "transmission"), ("Battery", "electrics"),
              ("Wheel", "wheel"), ("Rotor", "rotor"), ("Turret", "turret"), ("Ammo", "ammo"), ("Barrel", "gun"),
              ("Gun", "gun"), ("Crew", "crew"), ("Flammable", "hull"), ("Hull", "hull"))
#: Slots that hold no running gear though their name has a wheel: steering and hand wheels, spare tyres.
NOT_GEAR_SLOT = re.compile(r"steer|hand_?wheel|spare", re.I)
#: Models' meshes kept in memory between vehicles (variants share most of their models), in bytes.
MESH_CACHE_BYTES = 600_000_000


def angles(a) -> np.ndarray:
    """Enfusion `Angles x y z` (degrees, about x, y, z) as a rotation: yaw, then pitch, then roll."""
    x, y, z = (math.radians(v) for v in a)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return ry @ rx @ rz


def place(m: np.ndarray, p: np.ndarray) -> np.ndarray:
    return p @ m[:3, :3].T + m[:3, 3]


def frame(p: np.ndarray) -> np.ndarray:
    """Model frame (x right, y up, z forward) to the pack's (x forward, y up, z right)."""
    return np.asarray(p, np.float64)[..., [2, 1, 0]]


@dataclass
class Built:
    parts: dict = field(default_factory=dict)
    #: Triangles drawn with a part but left out of the vehicle's size: aerials on a turret or gun.
    unsized: dict = field(default_factory=dict)
    pivots: dict = field(default_factory=dict)
    dm: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    models: list = field(default_factory=list)

    def add(self, part: str, v: np.ndarray, f: np.ndarray, uv: np.ndarray | None = None,
            fm: np.ndarray | None = None) -> None:
        if len(f):
            self.parts.setdefault(part, []).append(_item(v, f, uv, fm))

    def add_aerial(self, part: str, v: np.ndarray, f: np.ndarray, uv: np.ndarray | None = None,
                   fm: np.ndarray | None = None) -> None:
        """An aerial on `part`: the hull's become the part `aerial`, a turret's or gun's stay with it, unsized."""
        if not len(f):
            return
        if part in ("turret", "gun"):
            self.unsized.setdefault(part, []).append(_item(v, f, uv, fm))
        else:
            self.add("aerial", v, f, uv, fm)

    def add_dm(self, name: str, v: np.ndarray, f: np.ndarray, extras: dict) -> None:
        """A hit region; one of the same name (the hull's and the turret's armour of one thickness) joins it."""
        for k, (n, v0, f0, ex) in enumerate(self.dm):
            if n == name:
                self.dm[k] = (n, *_merge([v0, v], [f0, f]), ex)
                return
        self.dm.append((name, v, f, extras))


def _item(v, f, uv=None, fm=None) -> tuple:
    """A triangle set: vertices, faces, per-vertex UV (zeros without) and per-face material id (-1 without)."""
    f = np.asarray(f, np.int64).reshape(-1, 3)
    uv = np.zeros((len(v), 2), np.float32) if uv is None else np.asarray(uv, np.float32)
    fm = np.full(len(f), -1, np.int64) if fm is None else np.asarray(fm, np.int64)
    return (v, f, uv, fm)


class Builder:
    """Builds vehicles from an install's file system, keeping models it has read; `mats` resolves their materials."""

    def __init__(self, fs, mats: Materials | None = None) -> None:
        from collections import OrderedDict

        self.fs = fs
        self.mats = mats if mats is not None else Materials(fs)
        self._xob: dict[str, Xob | None] = {}
        self._mesh: OrderedDict = OrderedDict()
        self._mesh_bytes = 0

    def xob(self, path: str) -> Xob | None:
        key = path.lower()
        if key not in self._xob:
            try:
                self._xob[key] = Xob(self.fs.read(path))
            except (FileNotFoundError, KeyError, EnfusionError):
                self._xob[key] = None
        return self._xob[key]

    def levels(self, path: str) -> int:
        x = self.xob(path)
        return len(x.lods) if x is not None else 0

    def level_triangles(self, path: str, level: int) -> int:
        """A model's triangles at a level (its last when it has fewer), from its header, helpers left out."""
        x = self.xob(path)
        if x is None or not x.lods:
            return 0
        lod = x.lods[min(level, len(x.lods) - 1)]
        mats = x.materials
        return sum(s.triangles for s in lod.submeshes
                   if not (s.material < len(mats) and SKIP_MATERIAL.search(mats[s.material][0])))

    def meshes(self, path: str, level: int = 0) -> list:
        """A model's meshes at one of its levels of detail (its last when it has fewer), whole but for SKIP_MATERIAL."""
        x = self.xob(path)
        if x is None or not x.lods:
            return []
        level = min(level, len(x.lods) - 1)
        key = (path.lower(), level)
        if key in self._mesh:
            self._mesh.move_to_end(key)
            return self._mesh[key]
        try:
            out = [m for m in x.mesh(level) if not SKIP_MATERIAL.search(m.material)]
        except EnfusionError:
            out = []
        size = sum(m.positions.nbytes + m.faces.nbytes + m.node.nbytes for m in out)
        self._mesh[key] = out
        self._mesh_bytes += size
        while self._mesh_bytes > MESH_CACHE_BYTES and len(self._mesh) > 1:
            _k, old = self._mesh.popitem(last=False)
            self._mesh_bytes -= sum(m.positions.nbytes + m.faces.nbytes + m.node.nbytes for m in old)
        return out

    # --- one vehicle -------------------------------------------------------------------------------------------

    def build(self, prefab: str, level: int = 0) -> Built:
        """The vehicle with every model at its own level of detail `level` (hit regions only at level 0)."""
        out = Built()
        chain = Chain(self.fs, prefab)
        model = chain.model()
        if not model:
            raise EnfusionError("the prefab names no model")
        x = self.xob(model)
        if x is None:
            raise EnfusionError(f"{model}: not readable")
        out.models.append(model)
        slots = [s for s in chain.slots() if not SKIP_SLOT.search(s.prefab)]
        # The turret: a turret slot that is no commander's cupola or periscope (those ride on the hull).
        turrets = [s for s in slots if re.search(r"turret", _leaf(s.prefab), re.I)]
        turret_slot = next((s for s in turrets if not CUPOLA.search(_leaf(s.prefab))), None)
        own_turret = turret_slot is None
        self._model(out, model, np.eye(4), "hull", own_turret=own_turret, main=True, level=level,
                    overrides=chain.materials())
        for s in slots:
            self._slot(out, x, np.eye(4), s, "turret" if s is turret_slot else _role(s.prefab, "hull"), level=level)
        if level == 0:
            self._zones(out, chain, model, np.eye(4))
        for w in chain.weapons():
            self._slot(out, x, np.eye(4), w, "hull", level=level)
        shape_aerials(out)
        return out

    def level_triangles_of(self, b: Built, level: int) -> int:
        """The triangles of a built vehicle's models at another level, from their headers."""
        return sum(self.level_triangles(m, level) for m in b.models)

    def level_count(self, b: Built) -> int:
        return max((self.levels(m) for m in b.models), default=0)

    def _pivot(self, x: Xob, at: np.ndarray, s: Slot) -> np.ndarray:
        i = x.node_index(s.pivot) if s.pivot else -1
        m = at @ (x.nodes[i].world if i >= 0 else np.eye(4))
        local = np.eye(4)
        local[:3, :3] = angles(s.angles)
        local[:3, 3] = s.offset
        return m @ local

    def _slot(self, out: Built, x: Xob, at: np.ndarray, s: Slot, role: str, depth: int = 0, level: int = 0) -> None:
        if depth > 3 or SKIP_SLOT.search(s.prefab):
            return
        chain = Chain(self.fs, s.prefab)
        model = chain.model()
        if not model or self.xob(model) is None:
            return
        m = self._pivot(x, at, s)
        out.models.append(model)
        self._model(out, model, m, role, own_turret=(role == "turret"), level=level, overrides=chain.materials())
        child = self.xob(model)
        for sub in chain.slots():
            inner = role if not role.startswith("rotor") else "hull"
            self._slot(out, child, m, sub, _role(sub.prefab, inner), depth + 1, level)
        # A turret's weapons hang on its gun node (and pitch with it); a mount's (a door gun's) on the mount.
        gun = out.pivots.get("_gun_node", "") if role == "turret" else ""
        for w in chain.weapons():
            if not w.pivot and gun:
                w.pivot = gun
            self._slot(out, child, m, w, "gun" if role == "turret" else role, depth + 1, level)
        if role == "turret" and level == 0:
            self._zones(out, chain, model, m)

    def _model(self, out: Built, model: str, m: np.ndarray, role: str, own_turret: bool, main: bool = False,
               level: int = 0, overrides: dict | None = None) -> None:
        x = self.xob(model)
        if x is None:
            return
        names = [n.name for n in x.nodes]
        cls = np.array([role] * len(names), dtype=object)
        if role in ("hull", "turret"):
            turret = next((i for i, n in enumerate(names) if TURRET_NODE.search(n)), -1) if own_turret else -1
            gun = -1
            if own_turret:
                gun = next((i for i, n in enumerate(names) if GUN_NODE.search(n) and self._under(x, i, turret)), -1)
            for i, n in enumerate(names):
                if self._under_where(x, i, _gear_node):
                    cls[i] = "gear"
                elif main and self._under_match(x, i, ROTOR_NODE) and not self._under_match(x, i, TAIL_NODE):
                    cls[i] = "rotor"
                elif gun >= 0 and self._under(x, i, gun):
                    cls[i] = "gun"
                elif turret >= 0 and self._under(x, i, turret):
                    cls[i] = "turret"
            if turret >= 0 and "turret" not in out.pivots:
                out.pivots["turret"] = frame(place(m, x.nodes[turret].world[:3, 3]))
            if gun >= 0 and "gun" not in out.pivots:
                out.pivots["gun"] = frame(place(m, x.nodes[gun].world[:3, 3]))
                out.pivots["_gun_node"] = names[gun]
            if main:
                for part, rx in (("rotor", ROTOR_NODE), ("rotor.2", TAIL_ROTOR_NODE)):
                    at = next((i for i, n in enumerate(names) if rx.search(n)), -1)
                    if at >= 0 and part not in out.pivots:
                        out.pivots[part] = frame(place(m, x.nodes[at].world[:3, 3]))
        elif role.startswith("rotor") and role not in out.pivots:
            # A rotor slot's model often stands where it belongs with the slot at the origin: its hub node then.
            rx = TAIL_ROTOR_NODE if role != "rotor" else ROTOR_NODE
            at = next((i for i, n in enumerate(names) if rx.search(n)), -1)
            out.pivots[role] = frame(place(m, x.nodes[at].world[:3, 3]) if at >= 0 else m[:3, 3])
        aerial = np.array([self._under_match(x, i, AERIAL_NAME) for i in range(len(names))], dtype=bool)
        for mesh in self.meshes(model, level):
            mid, uv = self.surface(x, mesh, overrides)
            if mid is None:
                continue
            p = frame(place(m, mesh.positions))
            f = mesh.faces[:, ::-1]  # the frame change mirrors: turn the triangles back outward
            fm = np.full(len(f), mid, np.int64)
            node = np.minimum(mesh.node, len(cls) - 1) if len(cls) else np.zeros(len(p), np.int64)
            vcls = cls[node] if len(cls) else np.array([role] * len(p), dtype=object)
            fcls = vcls[f[:, 0]]
            if AERIAL_NAME.search(mesh.material):
                fa = np.ones(len(f), dtype=bool)
            elif len(aerial):
                fa = aerial[node][f[:, 0]]
            else:
                fa = np.zeros(len(f), dtype=bool)
            fa &= (fcls != "gear") & ~np.char.startswith(fcls.astype(str), "rotor")
            for part in set(fcls.tolist()):
                sel = fcls == part
                out.add(part, p, f[sel & ~fa], uv, fm[sel & ~fa])
                out.add_aerial(part, p, f[sel & fa], uv, fm[sel & fa])

    def surface(self, x: Xob, mesh, overrides: dict | None = None) -> tuple[int | None, np.ndarray]:
        """A mesh's material id (None: a material the game never draws) and its UVs as that material lays its image
        (its UV set, tiled and offset)."""
        k = mesh.submesh.material
        name, path = x.materials[k] if k < len(x.materials) else (mesh.material, "")
        path = (overrides or {}).get(name.lower(), path)
        mid = self.mats.id(path, name)
        mat = self.mats.by_id(mid)
        if mat.kind == "skip":
            return None, np.zeros((0, 2), np.float32)
        if mesh.uvs:
            uv = mesh.uvs[min(mat.uv_set, len(mesh.uvs) - 1)]
            uv = uv * np.array(mat.uv_scale, np.float32) + np.array(mat.uv_offset, np.float32)
        else:
            uv = np.zeros((len(mesh.positions), 2), np.float32)
        return mid, uv.astype(np.float32)

    @staticmethod
    def _under(x: Xob, i: int, root: int) -> bool:
        if root < 0:
            return False
        while i >= 0:
            if i == root:
                return True
            i = x.nodes[i].parent
        return False

    @staticmethod
    def _under_match(x: Xob, i: int, rx: re.Pattern) -> bool:
        return Builder._under_where(x, i, rx.search)

    @staticmethod
    def _under_where(x: Xob, i: int, test) -> bool:
        """True when node `i` or one of its parents passes `test(name)`."""
        while i >= 0:
            if test(x.nodes[i].name):
                return True
            i = x.nodes[i].parent
        return False

    def _zones(self, out: Built, chain: Chain, model: str, m: np.ndarray) -> None:
        x = self.xob(model)
        if x is None:
            return
        try:
            cols = colliders(x)
        except (EnfusionError, ValueError, IndexError):
            return
        by = {c.name.lower(): c for c in cols}
        for zone, (kind, names) in chain.hit_zones().items():
            vs, fs = [], []
            for n in names:
                c = by.get(n.lower())
                if c is not None and len(c.faces):
                    vs.append(frame(place(m, c.positions)))
                    fs.append(c.faces)
            if not vs:
                continue
            v, f = _merge(vs, fs)
            group = next((g for k, g in ZONE_GROUP if k.lower() in kind.lower()), "module")
            out.add_dm(zone, v, f, {"part": zone, "group": group, "class": kind})
        # The armour: triangle-mesh colliders of the fire geometry, one plate set per game material.
        plates: dict[str, list] = {}
        for c in cols:
            if not re.match(r"UTM_", c.name) or "fire" not in c.layer.lower():
                continue
            for k, mat in enumerate(c.materials):
                sel = c.faces[c.face_material == k]
                if len(sel):
                    plates.setdefault(mat, []).append((frame(place(m, c.positions)), sel))
        for mat, items in plates.items():
            mm = re.search(r"(\d+(?:\.\d+)?)\s*mm", mat)
            label = re.sub(r"\.gamemat$", "", mat.split("/")[-1])
            v, f = _merge([a for a, _ in items], [b for _, b in items])
            ex = {"part": label, "group": "armour" if "armor" in mat.lower() else "structure", "material": label}
            if mm:
                ex["thickness"] = float(mm.group(1))
            out.add_dm(f"armour_{label}", v, f, ex)


def _gear_node(name: str) -> bool:
    return bool(GEAR_NODE.search(name)) and not NOT_GEAR_NODE.search(name)


def _pieces(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    """The connected pieces of a triangle set: a piece number per triangle (vertices at one place join)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    q = np.round(np.asarray(v, np.float64) / 1e-4).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    ff = inv[np.asarray(f, np.int64)]
    n = int(inv.max()) + 1
    g = coo_matrix((np.ones(ff.size, np.int8), (ff.reshape(-1), np.roll(ff, 1, 1).reshape(-1))), shape=(n, n))
    _k, label = connected_components(g, directed=False)
    return label[ff[:, 0]]


def _to_segment(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Each point's distance to the segment a-b."""
    d = b - a
    t = np.clip((p - a) @ d / max(float(d @ d), 1e-12), 0, 1)
    return np.linalg.norm(p - (a + t[:, None] * d), axis=1)


def shape_aerials(out: Built) -> None:
    """Moves the whip aerials found by their shape (see AERIAL_*) out of the hull, turret and gun."""
    pieces = []  # (part, item, triangles, points, low corner, high corner, axis segment or None)
    for part in ("hull", "turret", "gun"):
        for k, (v, f, *_rest) in enumerate(out.parts.get(part, [])):
            label = _pieces(v, f)
            order = np.argsort(label, kind="stable")
            for idx in np.split(order, np.flatnonzero(np.diff(label[order])) + 1):
                p = v[np.unique(f[idx])]
                lo, hi = p.min(0), p.max(0)
                seg = None
                if np.linalg.norm(hi - lo) >= AERIAL_LENGTH and len(p) >= 3:
                    c = p.mean(0)
                    q = p - c
                    axis = np.linalg.eigh(q.T @ q)[1][:, -1]
                    t = q @ axis
                    r = float(np.linalg.norm(q - np.outer(t, axis), axis=1).max())
                    if t.max() - t.min() >= AERIAL_LENGTH and r <= AERIAL_RADIUS and abs(axis[1]) >= AERIAL_UPRIGHT:
                        seg = (c + t.min() * axis, c + t.max() * axis)
                pieces.append((part, k, idx, p, lo, hi, seg))
    groups = []
    for w, whip in enumerate(pieces):
        if whip[6] is None:
            continue
        group = {w}
        for i, pc in enumerate(pieces):
            if pc[6] is None and np.linalg.norm(pc[5] - pc[4]) <= AERIAL_BIT \
                    and _to_segment(pc[3], *whip[6]).max() <= AERIAL_NEAR:
                group.add(i)
        groups.append(group)
    if not groups:
        return
    grouped = set().union(*groups)
    tops = [float(pc[5][1]) for i, pc in enumerate(pieces) if i not in grouped]
    tops += [float(v[np.unique(f)][:, 1].max()) for part in ("gear", "rotor") for v, f, *_r in out.parts.get(part, [])]
    top = max(tops) if tops else -np.inf
    moved: dict = {}
    for group in groups:
        if max(float(pieces[i][5][1]) for i in group) > top + 0.02:
            for i in group:
                moved.setdefault(pieces[i][:2], set()).update(pieces[i][2].tolist())
    for part in ("hull", "turret", "gun"):
        keep = []
        for k, (v, f, uv, fm) in enumerate(out.parts.get(part, [])):
            sel = np.zeros(len(f), dtype=bool)
            sel[list(moved.get((part, k), ()))] = True
            if (~sel).any():
                keep.append((v, f[~sel], uv, fm[~sel]))
            out.add_aerial(part, v, f[sel], uv, fm[sel])
        if keep:
            out.parts[part] = keep
        else:
            out.parts.pop(part, None)


def _leaf(prefab: str) -> str:
    """A prefab's folder and file name (`Wheels/BTR70_wheel_left_01.et`): what its role is read from."""
    return "/".join(prefab.split("/")[-2:])


def _role(prefab: str, default: str) -> str:
    leaf = _leaf(prefab)
    if re.search(r"wheel|track", leaf, re.I) and not NOT_GEAR_SLOT.search(leaf):
        return "gear"
    if re.search(r"rotor_?main|main_?rotor", leaf, re.I):
        return "rotor"
    if re.search(r"rotor_?tail|tail_?rotor", leaf, re.I):
        return "rotor.2"
    if default == "hull" and AERIAL_NAME.search(leaf):
        return "aerial"  # an antenna slot on the hull (one on a turret turns with it)
    return default


def rotor_axes(b: Built) -> dict:
    """Each rotor's shaft in the pack frame: the direction its triangles spread least along (a main rotor's points
    up, a tail rotor's sideways), unit length."""
    out = {}
    for name, items in b.parts.items():
        if not name.startswith("rotor") or name not in b.pivots:
            continue
        p = np.concatenate([v[np.unique(f)] for v, f, *_r in items if len(f)])
        if len(p) < 3:
            continue
        q = p - p.mean(0)
        axis = np.linalg.eigh(q.T @ q)[1][:, 0]
        k = int(np.argmax(np.abs(axis)))
        axis = axis * np.sign(axis[k])
        out[name] = [round(float(x), 4) for x in axis]
    return out


def _merge(vs: list, fs: list) -> tuple[np.ndarray, np.ndarray]:
    at, ff = 0, []
    for v, f in zip(vs, fs):
        ff.append(np.asarray(f, np.int64) + at)
        at += len(v)
    return np.concatenate(vs), np.concatenate(ff)


def merged_parts(b: Built) -> dict:
    """Each part as one triangle set `(vertices, faces, uv, face material ids)`, its unsized aerials included."""
    out = {}
    for k in sorted(set(b.parts) | set(b.unsized)):
        items = b.parts.get(k, []) + b.unsized.get(k, [])
        v, f = _merge([it[0] for it in items], [it[1] for it in items])
        out[k] = (v, f, np.concatenate([it[2] for it in items]), np.concatenate([it[3] for it in items]))
    return out


def size_points(b: Built) -> np.ndarray:
    """The points the vehicle's size is measured over: every part's but the aerials'."""
    pts = [v[np.unique(f)] for k, items in b.parts.items() if k != "aerial" for v, f, *_r in items if len(f)]
    return np.concatenate(pts) if pts else np.zeros((0, 3))


def fingerprint(fs, b: Built, prefab_texts: list[str]) -> str:
    """What a vehicle is built from: its models' sizes and the prefab texts that place them."""
    h = hashlib.sha256()
    for model in sorted(set(b.models)):
        h.update(model.lower().encode())
        try:
            h.update(str(len(fs.read(model))).encode())
        except (FileNotFoundError, KeyError, EnfusionError):
            pass
    for t in prefab_texts:
        h.update(t.encode())
    return h.hexdigest()[:20]


def geometry_key(b: Built) -> str:
    """Two prefabs with the same models in the same places and the same materials share one file."""
    h = hashlib.sha256()
    for k in sorted(set(b.parts) | set(b.unsized)):
        for v, f, _uv, fm in b.parts.get(k, []) + b.unsized.get(k, []):
            h.update(k.encode())
            h.update(np.round(np.asarray(v, np.float64).sum(0), 3).tobytes())
            h.update(str(len(f)).encode())
            h.update(np.unique(fm).tobytes())  # material ids: a prefab that paints the same models otherwise differs
    for name, v, f, _ex in b.dm:
        h.update(name.encode())
        h.update(str(len(f)).encode())
    return h.hexdigest()[:20]
