"""
A world's trees and other vegetation as instanced kinds: each model once, in every level of detail it has, and every
placement of it as one instance (glTF `EXT_mesh_gpu_instancing`), so the 3DHeat viewer draws each tree in the shape
its distance asks for - the model's finest level close up ("Level detail: Full" draws it everywhere), its coarser
levels farther out.

A kind is a node `plants:<model>`: its mesh the finest level, `extras.lods` the coarser ones, `extras.lodDistances`
the distance (metres) up to which each level but the last is drawn. A model's level holds a switch value, the smallest
share of the screen's height at which that level is drawn (0.5, 0.15, 0.02, then 0 for the last); the distance is
where a model of the placements' typical size covers that share of a 1080-pixel-high view 60 degrees high
(`REF_FOCAL_PX`), the reference the viewer's distances are in. A level whose value is 0 or not under the one before
it gets twice the distance before it, so every level keeps its place in the chain.

Shapes are drawn in their materials as the placed models are (`levelobjects.py`): one primitive per material, with
COLOR_0 (the material's colour, sRGB) and, where the material has an image, TEXCOORD_0 and its base colour texture
(foliage cards cut out by their alpha: MASK); each material's image is written once, whichever kinds and placed models
draw it. A shape is (verts, faces, uvs, parts): the level's drawn submeshes one after the other, `parts` each
material's run of them, (material id, first vertex, end vertex, first face, end face). Frames: a model's points are the game's (Y up), placed by the
world's 3x3 (row vectors, size included) and position: the instance A = rot^T, t = at. A placement the world
mirrors (det < 0) cannot be an instance of that shape: it goes to a kind of its own whose shapes are mirrored along
x (G = diag(-1, 1, 1)), placed by A G. Each placement's exact rows are written as `_ROW0`.. `_ROW2` where a rotation
and a size along the model's axes do not say it exactly.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

import numpy as np

from .enfusion import EnfusionError
from .xob import Xob

G = np.array([-1.0, 1.0, 1.0])
#: The focal length (pixels) of a 1080-pixel-high view 60 degrees high: the viewer's `lodDistances` reference.
REF_FOCAL_PX = 540.0 / math.tan(math.radians(30.0))
REF_HEIGHT_PX = 1080.0


@dataclass
class Kind:
    """One model's placements of one handedness."""

    name: str
    shapes: list  # [(verts float32 (k, 3), faces uint32 (m, 3), uvs float32 (k, 2), parts)], finest first
    labels: list  # "lod0", "lod1", ...
    lod_distances: list | None  # the distance up to which each shape but the last is drawn, metres
    translation: np.ndarray  # (n, 3) float32
    rotation: np.ndarray  # (n, 4) float32 quaternions x y z w
    scale: np.ndarray  # (n, 3) float32
    rows: np.ndarray | None  # (n, 3, 4) float32 exact affine rows, or None when TRS says every placement exactly
    height: float  # the tallest placement's top above its foot

    @property
    def count(self) -> int:
        return len(self.translation)

    @property
    def triangles(self) -> list[int]:
        return [int(len(s[1])) for s in self.shapes]


def quaternions(r: np.ndarray) -> np.ndarray:
    """Rotation matrices (n, 3, 3), column vectors, as unit quaternions x y z w (Shepperd's method)."""
    r = np.asarray(r, np.float64)
    q = np.zeros((len(r), 4))
    tr = r[:, 0, 0] + r[:, 1, 1] + r[:, 2, 2]
    case = np.stack([tr, r[:, 0, 0], r[:, 1, 1], r[:, 2, 2]], 1).argmax(1)
    for c in range(4):
        s = case == c
        if not s.any():
            continue
        x = r[s]
        if c == 0:
            k = np.sqrt(np.maximum(tr[s] + 1.0, 1e-12)) * 2
            q[s] = np.stack([(x[:, 2, 1] - x[:, 1, 2]) / k, (x[:, 0, 2] - x[:, 2, 0]) / k,
                             (x[:, 1, 0] - x[:, 0, 1]) / k, 0.25 * k], 1)
        elif c == 1:
            k = np.sqrt(np.maximum(1.0 + x[:, 0, 0] - x[:, 1, 1] - x[:, 2, 2], 1e-12)) * 2
            q[s] = np.stack([0.25 * k, (x[:, 0, 1] + x[:, 1, 0]) / k, (x[:, 0, 2] + x[:, 2, 0]) / k,
                             (x[:, 2, 1] - x[:, 1, 2]) / k], 1)
        elif c == 2:
            k = np.sqrt(np.maximum(1.0 + x[:, 1, 1] - x[:, 0, 0] - x[:, 2, 2], 1e-12)) * 2
            q[s] = np.stack([(x[:, 0, 1] + x[:, 1, 0]) / k, 0.25 * k, (x[:, 1, 2] + x[:, 2, 1]) / k,
                             (x[:, 0, 2] - x[:, 2, 0]) / k], 1)
        else:
            k = np.sqrt(np.maximum(1.0 + x[:, 2, 2] - x[:, 0, 0] - x[:, 1, 1], 1e-12)) * 2
            q[s] = np.stack([(x[:, 0, 2] + x[:, 2, 0]) / k, (x[:, 1, 2] + x[:, 2, 1]) / k, 0.25 * k,
                             (x[:, 1, 0] - x[:, 0, 1]) / k], 1)
    return q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)


def nearest_trs(a: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each A (n, 3, 3, det > 0): the nearest rotation (quaternion, its polar factor), the size along the model's
    axes, and whether rotation times size gives A exactly (to 1e-4 of its size)."""
    u, _s, vt = np.linalg.svd(a)
    r = u @ vt
    bad = np.linalg.det(r) < 0
    if bad.any():
        u[bad, :, -1] *= -1
        r = u @ vt
    s = np.einsum("nji,nji->ni", r, a)  # diag(R^T A)
    s = np.where(np.abs(s) > 1e-9, s, 1e-9)
    err = np.abs(r * s[:, None, :] - a).max((1, 2))
    exact = err <= 1e-4 * np.maximum(np.abs(a).max((1, 2)), 1e-9)
    return quaternions(r), s, exact


def make_kinds(name: str, a: np.ndarray, t: np.ndarray, shapes: list, labels: list,
               lod_distances: list | None) -> tuple[list[Kind], int]:
    """The kinds of one model: `a` (n, 3, 3) each placement's matrix (column vectors, size included), `t` (n, 3)
    where it stands, `shapes` [(verts, faces, uvs, parts)] in the model's frame, finest first. Returns the kinds
    (one per handedness) and how many placements were left out (not finite, flat)."""
    a = np.asarray(a, np.float64).reshape(-1, 3, 3)
    t = np.asarray(t, np.float64).reshape(-1, 3)
    with np.errstate(invalid="ignore", over="ignore"):
        det = np.linalg.det(a) if len(a) else np.zeros(0)
        ok = np.isfinite(a).all((1, 2)) & np.isfinite(t).all(1) & np.isfinite(det)
        if len(a):
            ok &= np.abs(det) > 1e-12 * np.maximum(np.abs(a).max((1, 2)) ** 3, 1e-30)
    mirrored = det < 0
    out: list[Kind] = []
    for flip in (False, True):
        sel = ok & (mirrored == flip)
        if not sel.any():
            continue
        aa = a[sel] * G[None, None, :] if flip else a[sel]
        q, s, exact = nearest_trs(aa)
        ks = []
        for v, f, uv, parts in shapes:
            sv = np.asarray(v, np.float64)
            sf = np.asarray(f, np.int64)
            if flip:
                sv, sf = sv * G, sf[:, [0, 2, 1]]
            ks.append((sv.astype(np.float32), sf.astype(np.uint32), np.asarray(uv, np.float32), list(parts)))
        tt = t[sel]
        rows = None if exact.all() else np.concatenate([aa, tt[:, :, None]], 2).astype(np.float32)
        top = float(np.max(ks[0][0].astype(np.float64) @ aa[:, 1, :].T)) if len(ks[0][0]) else 0.0
        out.append(Kind(name + (" mirrored" if flip else ""), ks, list(labels),
                        list(lod_distances) if lod_distances else None, tt.astype(np.float32),
                        q.astype(np.float32), s.astype(np.float32), rows, max(top, 0.0)))
    return out, int((~ok).sum())


def switch_distances(shares: list, size: float) -> list[float]:
    """The distance up to which each level but the last is drawn, from the levels' screen shares (finest first)
    and the model's size (metres): where `size` covers that share of the reference view's height. A share of 0, or
    one not under the one before, gets twice the distance before it."""
    out: list[float] = []
    for c in shares[:-1]:
        prev = out[-1] if out else 0.0
        d = size * REF_FOCAL_PX / (float(c) * REF_HEIGHT_PX) if c and c > 0 and math.isfinite(c) else 0.0
        if not math.isfinite(d) or d <= prev:
            d = prev * 2 if prev > 0 else max(size, 1.0) * 50.0
        out.append(round(d, 3))
    return out


def model_levels(x: Xob, mats) -> tuple[list, list, list]:
    """A model's levels as shapes in their materials: each level's drawn submeshes in one mesh, grouped by material,
    each with the UVs its material's image is laid on (`levelobjects.ObjectModels` lays them the same way). Returns
    the shapes (verts, faces, uvs, parts), their labels and their screen shares, finest first; levels with nothing
    drawn are left out."""
    mids = [mats.id(p, n) for n, p in x.materials]
    drawn = [mats.by_id(i).kind != "skip" for i in mids]
    shapes, labels, shares = [], [], []
    for level, lod in enumerate(x.lods):
        groups: dict[int, list] = {}
        for mesh in x.mesh(level):
            k = mesh.submesh.material
            if k >= len(mids) or not drawn[k] or not len(mesh.faces):
                continue
            m = mats.by_id(mids[k])
            if mesh.uvs:
                uv = mesh.uvs[min(m.uv_set, len(mesh.uvs) - 1)]
                uv = uv * np.array(m.uv_scale, np.float32) + np.array(m.uv_offset, np.float32)
            else:
                uv = np.zeros((len(mesh.positions), 2), np.float32)
            groups.setdefault(mids[k], []).append((mesh.positions, mesh.faces, uv))
        if not groups:
            continue
        vs, fs, uvs, parts, at, nf = [], [], [], [], 0, 0
        for mid, items in groups.items():
            v0, f0 = at, nf
            for v, f, uv in items:
                vs.append(np.asarray(v, np.float32))
                fs.append(np.asarray(f, np.int64).reshape(-1, 3) + at)
                uvs.append(np.asarray(uv, np.float32).reshape(-1, 2))
                at += len(v)
                nf += len(fs[-1])
            parts.append((mid, v0, at, f0, nf))
        shapes.append((np.concatenate(vs), np.concatenate(fs), np.concatenate(uvs), parts))
        labels.append(f"lod{level}")
        shares.append(float(lod.distance))
    return shapes, labels, shares


def plant_kinds(fs, mats, plants: list, report: dict | None = None) -> list[Kind]:
    """The kinds of the placed vegetation (`enfusionworld.Placed` items with `model`, `rot`, `at`, `size`), one model
    after another; a model that does not read is counted in `report` and left out."""
    report = report if report is not None else {}
    by_model: dict[str, list] = {}
    for p in plants:
        by_model.setdefault(p.model.lower(), []).append(p)
    out: list[Kind] = []
    for key in sorted(by_model):
        group = by_model[key]
        model = group[0].model
        try:
            shapes, labels, shares = model_levels(Xob(fs.read(model)), mats)
        except (FileNotFoundError, KeyError, EnfusionError, ValueError, IndexError, struct.error) as exc:
            report[f"tree model not read ({type(exc).__name__})"] = report.get(
                f"tree model not read ({type(exc).__name__})", 0) + len(group)
            continue
        if not shapes:
            report["tree model with nothing drawn"] = report.get("tree model with nothing drawn", 0) + len(group)
            continue
        a = np.array([np.asarray(p.rot, np.float64).T for p in group])
        t = np.array([np.asarray(p.at, np.float64) for p in group])
        size = float(np.median([p.size for p in group]))
        name = model.replace("\\", "/").removeprefix("assets/").removeprefix("Assets/").rsplit(".", 1)[0]
        kinds, left = make_kinds(name, a, t, shapes, labels, switch_distances(shares, size) if len(shapes) > 1 else None)
        if left:
            report["tree placement flat or not finite"] = report.get("tree placement flat or not finite", 0) + left
        out += kinds
    return out
