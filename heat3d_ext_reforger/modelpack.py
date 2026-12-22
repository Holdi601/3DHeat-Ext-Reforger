"""
A local model pack and catalogue in 3DHeat's formats, shared by the `models` and `catalog` commands.

Model pack: a folder with `model-pack.json` (`{format: "3dheat-model-pack", version: 1, game, gameBuild, source,
units: {<unit id>: {file, name, names, displayName, kind, type, domain, key, aliases, parts, box, pivots, length,
width, height, tris, levels}}}`; `name` is the real vehicle's name, the same in every game's pack) and one
`.glb` per unit. A unit's file has a root node `unit` (extras: the index entry) with children `lod0`, `lod1`,
`lod2` (full, coarse, far), each holding one mesh node per part: `hull`, `gear` (wheels and tracks), `turret`
(extras {joint: "yaw", pivot}), `gun` (extras {joint: "pitch", pivot, parent}), `rotor` (extras {joint: "spin",
pivot, axis}; a tail rotor is `rotor.2`) and `aerial` (radio antennas on the hull, drawn like it); and an optional
child `dm` with one node per hit region, `dm:<name>`, extras {part, group}. Positions are float32 metres in the
viewer's figure frame (x forward, y up, z right) about the unit's own origin. `box`, `length`, `width` and `height`
leave the aerials out.

The levels are the game's own: full = the models' finest level whole (never simplified), coarse = their next level,
far = the coarsest level after that with FAR_MIN to FAR_MAX triangles (`pick_levels`). A far level the game lacks is
simplified part by part to about FAR_MAX (never under FAR_MIN) from the lightest game level above it, a coarse level
the game lacks from the full one (`BUDGET`). A part over VERT_CAP vertices is split in chunks
(`hull`, `hull.2`, ...; a turret's chunks keep its joint), as the viewer packs a part's positions in 16 bits.

Materials (unit format 2): a part's triangles carry UVs and a material each (`materials.py`); its mesh has one
primitive per material, largest first: POSITION, TEXCOORD_0 (when the material has an image), COLOR_0 (the
material's colour, sRGB bytes: the image's mean times its tint, what a far or untextured draw shows) and the glTF
material (its `baseColorFactor` white but for glass's alpha: glTF multiplies it with COLOR_0): `baseColorTexture` (JPEG, or PNG when it is cut out by its alpha), `alphaMode` MASK with `alphaCutoff` for
nets, grilles and decals, BLEND for glass, `doubleSided` where the game draws both sides, `extras.kind` (paint,
glass, decal, light). The images are shared by the three levels; their longest side is at most 1024 px and a unit's
images stay within IMAGE_BUDGET bytes (the largest are halved until they do). Simplified levels keep each face's
material and take each new vertex's UV from the nearest source vertex of the same material.
Unit format 3 adds, on lod0's materials only, the material's normal map (`normalTexture`) and metal/roughness
image (`metallicRoughnessTexture`, red the occlusion where the game has it: then also `occlusionTexture`) on the
base colour's UVs, at most 512 px, MAP_BUDGET bytes in all (JPEG q 90); lod1 and lod2 reference none.

Catalogue: `catalog.json` (`{format: "3dheat-catalog", version: 1, game, gameBuild, source, items: [{id, kind,
name, class, nation, key, model, numbers}]}`). `key` is the real-world name of the vehicle or weapon (like
"T-72B3"), which lets one game's unit be drawn with another game's model of the same real vehicle.

Everything written here stays on this machine: the files are made from the user's own installation.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

import numpy as np

PACK_FORMAT = "3dheat-model-pack"
CATALOG_FORMAT = "3dheat-catalog"
PARTS = ("hull", "gear", "turret", "gun", "rotor", "aerial")
#: Triangles of a simplified coarse and far level, by domain: only for a unit whose models have no such level.
BUDGET = {"person": (2000, 500), "ground": (12000, 1500), "air": (12000, 1500), "heli": (12000, 1500),
          "sea": (30000, 4000), "item": (800, 200)}
#: The far level is light: at most about this many triangles over the whole unit (the viewer draws it below ~40 px).
FAR_MAX = 8000
#: The most vertices a part holds: the viewer packs a part's positions in 16 bits (it throws over 65,535).
VERT_CAP = 65000
#: The far level has at least this many triangles (a coarser game level is passed over, a simplified one stops here).
FAR_MIN = 600
#: A unit file's images in all, encoded, at most about this many bytes.
IMAGE_BUDGET = 3_000_000
#: The normal and metal/roughness images (lod0 only) in all, encoded, at most about this many bytes.
MAP_BUDGET = 2_000_000
#: The unit file's format (asset extras `version`): 2 adds materials and textures, 3 normal and metal/roughness maps.
UNIT_FORMAT = 3


def norm_key(s: str) -> str:
    """A real-vehicle key as compared across games: lower case, letters and digits only ("T-72B3" -> "t72b3")."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def weld(v: np.ndarray, f: np.ndarray, step: float = 1e-4) -> tuple[np.ndarray, np.ndarray]:
    """Joins vertices closer than `step`, drops degenerate triangles and unused vertices."""
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    if not len(f):
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64)
    q = np.round(v / step).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    f2 = inv.reshape(-1)[f]
    ok = (f2[:, 0] != f2[:, 1]) & (f2[:, 1] != f2[:, 2]) & (f2[:, 0] != f2[:, 2])
    f2 = f2[ok]
    used, inv2 = np.unique(f2, return_inverse=True)
    return v[first][used].astype(np.float32), inv2.reshape(-1, 3)


def full(t) -> tuple:
    """A triangle set as `(vertices, faces, uv, face material ids)`; a plain `(vertices, faces)` gets zero UVs and
    no material (-1)."""
    v, f = t[0], np.asarray(t[1], np.int64).reshape(-1, 3)
    uv = np.asarray(t[2], np.float32) if len(t) > 2 and t[2] is not None else np.zeros((len(v), 2), np.float32)
    fm = np.asarray(t[3], np.int64) if len(t) > 3 and t[3] is not None else np.full(len(f), -1, np.int64)
    return v, f, uv, fm


def weld_item(t, step: float = 1e-4) -> tuple:
    """`weld` for a triangle set with UVs and materials: vertices join only where their UVs agree too."""
    v, f, uv, fm = full(t)
    v = np.asarray(v, np.float64)
    if not len(f):
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64), np.zeros((0, 2), np.float32), np.zeros(0, np.int64)
    q = np.concatenate([np.round(v / step), np.round(np.asarray(uv, np.float64) * 8192)], 1).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    f2 = inv.reshape(-1)[f]
    ok = (f2[:, 0] != f2[:, 1]) & (f2[:, 1] != f2[:, 2]) & (f2[:, 0] != f2[:, 2])
    f2, fm2 = f2[ok], fm[ok]
    used, inv2 = np.unique(f2, return_inverse=True)
    src = first[used]
    return v[src].astype(np.float32), inv2.reshape(-1, 3), np.asarray(uv, np.float32)[src], fm2


def merge(items: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    vs, fs, at = [], [], 0
    for v, f in items:
        if not len(f):
            continue
        vs.append(np.asarray(v, np.float64))
        fs.append(np.asarray(f, np.int64).reshape(-1, 3) + at)
        at += len(v)
    if not vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    return np.concatenate(vs), np.concatenate(fs)


def tris(parts: dict) -> int:
    return sum(len(t[1]) for t in parts.values())


def simplify(parts: dict, budget: int) -> dict:
    """Quadric simplification of the parts to `budget` triangles in all; the gun and rotor keep more of theirs."""
    total = tris(parts)
    if total <= budget:
        return parts

    weight = {"gun": 3.0, "turret": 1.5, "rotor": 2.0, "aerial": 2.0}
    ratio = budget / total
    keep = {n: min(len(t[1]), int(len(t[1]) * min(1.0, ratio * weight[n]))) for n, t in parts.items() if n in weight}
    rest = sum(len(t[1]) for n, t in parts.items() if n not in weight)
    rest_ratio = max(0.02, (budget - sum(keep.values())) / rest) if rest else 1.0
    out = {}
    for name, t in parts.items():
        f = np.asarray(t[1]).reshape(-1, 3)
        want = max(12, keep.get(name, int(len(f) * rest_ratio)))
        if len(f) <= want:
            out[name] = t
            continue
        if len(t) == 2:
            out[name] = _simplify_one(t[0], f, want) or t
            continue
        # with materials: each material's faces on their own, UVs from the nearest source vertex of that material
        v, f, uv, fm = full(t)
        pieces = []
        for mid in np.unique(fm):
            sel = f[fm == mid]
            w = max(4, int(round(want * len(sel) / len(f))))
            if len(sel) <= w:
                used, inv = np.unique(sel, return_inverse=True)
                pieces.append((np.asarray(v)[used], inv.reshape(-1, 3), uv[used], np.full(len(sel), mid)))
                continue
            used, inv = np.unique(sel, return_inverse=True)
            # simplified on its shape alone (UV seams joined), so seams are no open edges for it to fold in
            r = _simplify_one(*weld(np.asarray(v)[used], inv.reshape(-1, 3)), w)
            if r is None:
                pieces.append((np.asarray(v)[used], inv.reshape(-1, 3), uv[used], np.full(len(sel), mid)))
                continue
            v2, f2 = r
            from scipy.spatial import cKDTree

            near = cKDTree(np.asarray(v, np.float64)[used]).query(np.asarray(v2, np.float64))[1]
            pieces.append((v2, f2, uv[used][near], np.full(len(f2), mid)))
        vs, fs_, uvs, fms, at = [], [], [], [], 0
        for pv, pf, pu, pm in pieces:
            vs.append(np.asarray(pv, np.float64))
            fs_.append(np.asarray(pf, np.int64) + at)
            uvs.append(np.asarray(pu, np.float32))
            fms.append(np.asarray(pm, np.int64))
            at += len(pv)
        out[name] = weld_item((np.concatenate(vs), np.concatenate(fs_), np.concatenate(uvs), np.concatenate(fms)), 1e-5)
    return out


def _simplify_one(v, f, want: int):
    """Quadric simplification of one triangle set to about `want` triangles (None when it does not simplify)."""
    import fast_simplification

    v = np.asarray(v, np.float64)
    lo, hi = v.min(0), v.max(0)
    pad = 0.01 * float((hi - lo).max()) + 1e-3
    try:
        v2, f2 = fast_simplification.simplify(v, np.asarray(f, np.int64), target_reduction=1 - want / len(f), agg=5)
    except Exception:  # noqa: BLE001
        return None
    if not len(f2):
        return None
    bad = ~((v2 >= lo - pad) & (v2 <= hi + pad)).all(1)
    if bad.any():
        f2 = f2[~bad[f2].any(1)]
    return weld(v2, f2, 1e-5)


def pick_levels(tris_per_level: list[int], main: list[int] | None = None) -> list[int]:
    """The game's levels used as full, coarse and far, as their indices: the finest (0); the first with fewer
    triangles; after it the coarsest with FAR_MIN to FAR_MAX triangles, else the lightest one over FAR_MAX (the far
    level is then simplified from it, `game_lods`). Fewer than three when the game has no such levels (the rest is
    then simplified from the last).

    `main`: the vehicle's own model's triangles per level. A far level must be one of its real levels with at least
    FAR_MIN triangles: past them the body is a token shape (a few dozen triangles) and the count is mostly attachments
    held at their last level."""
    if not tris_per_level:
        return []
    t = tris_per_level
    chain = [0]
    rest = [i for i in range(1, len(t)) if t[i] < t[0]]
    if rest:
        chain.append(rest[0])

        def real(i: int) -> bool:
            return main is None or (i < len(main) and main[i] >= FAR_MIN)

        after = [i for i in rest[1:] if real(i)]
        fits = [i for i in after if FAR_MIN <= t[i] <= FAR_MAX]
        over = [i for i in after if t[i] > FAR_MAX]
        if fits:
            chain.append(min(fits, key=lambda i: (t[i], -i)))
        elif over:
            chain.append(min(over, key=lambda i: (t[i], -i)))
    return chain


def far_target(n: int) -> int:
    """The triangles a simplified far level is made with, from a source of `n`: about FAR_MAX, never under FAR_MIN,
    a third of a source that is already under FAR_MAX."""
    return max(FAR_MIN, min(FAR_MAX, n // 3 if n <= FAR_MAX else FAR_MAX))


def chunks(v: np.ndarray, f: np.ndarray, cap: int = VERT_CAP, uv=None, fm=None) -> list[tuple]:
    """A triangle set as runs of its triangles, in their order, each using at most `cap` vertices (with `uv` and
    `fm`: 4-tuples carrying them)."""
    f = np.asarray(f, np.int64).reshape(-1, 3)
    if len(np.unique(f)) <= cap:
        return [(v, f) if uv is None else (v, f, uv, fm)]
    out = []
    a = 0
    while a < len(f):
        # The longest run from `a` within the cap: a run of n triangles uses at most 3n vertices.
        lo, hi = min(len(f), a + max(1, cap // 3)), len(f)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if len(np.unique(f[a:mid])) <= cap:
                lo = mid
            else:
                hi = mid - 1
        used, inv = np.unique(f[a:lo], return_inverse=True)
        if uv is None:
            out.append((np.asarray(v)[used], inv.reshape(-1, 3)))
        else:
            out.append((np.asarray(v)[used], inv.reshape(-1, 3), np.asarray(uv)[used], np.asarray(fm)[a:lo]))
        a = lo
    return out


def split_parts(parts: dict, cap: int = VERT_CAP) -> tuple[dict, dict]:
    """Every part under `cap` vertices: one over it is split in chunks named `<part>.2`, `<part>.3`... after the
    numbers already taken. Returns the parts and, for each chunk, the part it came from (whose joint it keeps)."""
    out: dict = {}
    chunk_of: dict = {}
    taken = set(parts)
    for name in sorted(parts, key=part_rank):
        t = parts[name]
        base = name.split(".")[0]
        for k, piece in enumerate(chunks(t[0], t[1], cap, *(t[2:4] if len(t) > 2 else ()))):
            if k == 0:
                out[name] = piece
                continue
            n = 2
            while f"{base}.{n}" in taken:
                n += 1
            taken.add(f"{base}.{n}")
            out[f"{base}.{n}"] = piece
            chunk_of[f"{base}.{n}"] = name
    return out, chunk_of


def part_rank(name: str) -> tuple:
    base, _, n = name.partition(".")
    return (int(n) if n.isdigit() else 0, PARTS.index(base) if base in PARTS else len(PARTS), name)


def game_lods(levels: list[dict], domain: str) -> tuple[list[dict], list[bool]]:
    """Three levels from the game's chosen levels (full, coarse, far as `pick_levels` gave them): a missing coarse one
    simplified from the full one; the far one simplified part by part to `far_target` when it is over FAR_MAX or
    missing (from the coarse one; a source already within FAR_MIN is taken as it is). Returns the levels and, per
    level, whether it was simplified."""
    lods, simplified = list(levels[:3]), [False] * min(3, len(levels))
    if len(lods) == 1:
        full = lods[0]
        lods.append(simplify(full, min(BUDGET.get(domain, BUDGET["ground"])[0], max(12, tris(full) // 3))))
        simplified.append(True)
    if len(lods) == 2:
        lods.append(lods[1])
        simplified.append(False)
    far = lods[2]
    n = tris(far)
    if n > FAR_MAX or (len(levels) < 3 and n > FAR_MIN):
        lods[2] = simplify(far, far_target(n))
        simplified[2] = tris(lods[2]) < n
    return lods, simplified


class _Bin:
    def __init__(self):
        self.chunks: list[bytes] = []
        self.size = 0
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def add(self, data: bytes, target: int) -> int:
        pad = (-self.size) % 4
        if pad:
            self.chunks.append(b"\0" * pad)
            self.size += pad
        self.views.append({"buffer": 0, "byteOffset": self.size, "byteLength": len(data), "target": target})
        self.chunks.append(data)
        self.size += len(data)
        return len(self.views) - 1

    def mesh(self, v: np.ndarray, f: np.ndarray) -> dict:
        return {"primitives": [self.primitive(v, f)]}

    def primitive(self, v: np.ndarray, f: np.ndarray, uv=None, colour=None) -> dict:
        v = np.ascontiguousarray(v, np.float32)
        pv = self.add(v.tobytes(), 34962)
        self.accessors.append({"bufferView": pv, "componentType": 5126, "count": len(v), "type": "VEC3",
                               "min": v.min(0).tolist(), "max": v.max(0).tolist()})
        attrs = {"POSITION": len(self.accessors) - 1}
        if uv is not None:
            tv = self.add(np.ascontiguousarray(uv, np.float32).tobytes(), 34962)
            self.accessors.append({"bufferView": tv, "componentType": 5126, "count": len(v), "type": "VEC2"})
            attrs["TEXCOORD_0"] = len(self.accessors) - 1
        if colour is not None:
            c = np.tile(np.asarray(colour, np.uint8).reshape(1, 4), (len(v), 1))
            cv = self.add(np.ascontiguousarray(c).tobytes(), 34962)
            self.accessors.append({"bufferView": cv, "componentType": 5121, "normalized": True, "count": len(v),
                                   "type": "VEC4"})
            attrs["COLOR_0"] = len(self.accessors) - 1
        idx = np.ascontiguousarray(np.asarray(f).reshape(-1), np.uint16 if len(v) < 65536 else np.uint32)
        iv = self.add(idx.tobytes(), 34963)
        self.accessors.append({"bufferView": iv, "componentType": 5123 if idx.dtype == np.uint16 else 5125,
                               "count": len(idx), "type": "SCALAR"})
        return {"attributes": attrs, "indices": len(self.accessors) - 1, "mode": 4}

    def image(self, data: bytes) -> int:
        pad = (-self.size) % 4
        if pad:
            self.chunks.append(b"\0" * pad)
            self.size += pad
        self.views.append({"buffer": 0, "byteOffset": self.size, "byteLength": len(data)})
        self.chunks.append(data)
        self.size += len(data)
        return len(self.views) - 1


def encode_image(img: np.ndarray, alpha: bool, largest: int, quality: int = 85) -> bytes:
    """An image as JPEG (`quality`, 85) or, when its alpha is used, PNG; longest side at most `largest`."""
    import io

    from PIL import Image

    from .materials import resize_bands

    im = Image.fromarray(np.ascontiguousarray(img))
    if max(im.size) > largest:
        s = largest / max(im.size)
        im = resize_bands(im, (max(1, round(im.size[0] * s)), max(1, round(im.size[1] * s))), Image.LANCZOS)
    buf = io.BytesIO()
    if alpha:
        im.save(buf, "PNG", optimize=True)
    else:
        im.convert("RGB").save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()


class _Looks:
    """A unit file's glTF materials, textures and images, made as primitives ask for them."""

    def __init__(self, mats, largest: int = 1024, budget: int = IMAGE_BUDGET) -> None:
        self.mats = mats
        self.largest = largest
        self.budget = budget
        self.index: dict[tuple, int] = {}  # (material id, with maps) -> glTF material
        self.materials: list[dict] = []
        self.images: list[tuple] = []  # (material id, alpha), one per distinct image
        self.same: dict[bytes, int] = {}  # an image's content hash -> its index: materials that share one image share it
        self.maps: list[np.ndarray] = []  # normal and metal/roughness images, numbered after the base images
        self.same_map: dict[bytes, int] = {}
        self.refs: list[tuple[dict, int]] = []  # texture references to map images

    def _map(self, img: np.ndarray, **extra) -> dict:
        h = hashlib.blake2b(img.tobytes(), digest_size=16)
        h.update(repr(img.shape).encode())
        k = self.same_map.setdefault(h.digest(), len(self.maps))
        if k == len(self.maps):
            self.maps.append(img)
        ref = {"index": 0, **extra}
        self.refs.append((ref, k))
        return ref

    def material(self, mid: int, maps: bool = False):
        """(glTF material index or None, COLOR_0 bytes, textured); `maps`: with the material's normal and
        metal/roughness images (lod0; the coarser levels draw with their vertex normals)."""
        if self.mats is None or mid < 0:
            return None, (128, 128, 120, 255), False
        m = self.mats.by_id(int(mid))
        col = tuple(int(round(float(x) * 255)) for x in m.colour[:3]) + (255,)
        maps = bool(maps and m.image is not None and (m.normal is not None or m.mr is not None))
        key = (int(mid), maps)
        if key not in self.index:
            pbr: dict = {"metallicFactor": 0.0, "roughnessFactor": 1.0}
            alpha = float(m.alpha) if m.kind == "blend" else 1.0
            if m.image is not None:
                a = m.kind == "mask"
                h = hashlib.blake2b(m.image.tobytes(), digest_size=16)
                h.update(repr((m.image.shape, a)).encode())
                k = self.same.setdefault(h.digest(), len(self.images))
                if k == len(self.images):
                    self.images.append((int(mid), a))
                pbr["baseColorTexture"] = {"index": k}
                pbr["baseColorFactor"] = [1.0, 1.0, 1.0, alpha]
            else:  # the colour is the primitive's COLOR_0: glTF multiplies the two, so the factor stays white
                pbr["baseColorFactor"] = [1.0, 1.0, 1.0, alpha]
            g: dict = {"name": m.name[:64], "pbrMetallicRoughness": pbr}
            if m.kind == "mask":
                g["alphaMode"], g["alphaCutoff"] = "MASK", round(float(m.cutoff), 3)
            elif m.kind == "blend":
                g["alphaMode"] = "BLEND"
            if m.double_sided:
                g["doubleSided"] = True
            if m.extra:
                g["extras"] = {"kind": m.extra}
            if maps and m.normal is not None:
                g["normalTexture"] = self._map(m.normal, texCoord=0, scale=round(float(m.normal_scale), 3))
            if maps and m.mr is not None:
                pbr["metallicRoughnessTexture"] = self._map(m.mr)
                pbr["metallicFactor"] = 1.0
                if m.occlusion:
                    g["occlusionTexture"] = self._map(m.mr)
            self.materials.append(g)
            self.index[key] = len(self.materials) - 1
        return self.index[key], col, m.image is not None

    def write(self, b: "_Bin") -> dict:
        """The images into the buffer, halving the largest until the set fits the budget; the glTF arrays."""
        if not self.images:
            return {}  # maps go with a base colour image only
        side = {k: min(self.largest, max(self.mats.by_id(mid).image.shape[:2])) for k, (mid, _a) in enumerate(self.images)}
        enc = {k: encode_image(self.mats.by_id(mid).image, a, side[k]) for k, (mid, a) in enumerate(self.images)}
        while sum(len(x) for x in enc.values()) > self.budget:
            k = max(enc, key=lambda i: (side[i], len(enc[i])))
            if side[k] <= 128:
                break
            side[k] //= 2
            mid, a = self.images[k]
            enc[k] = encode_image(self.mats.by_id(mid).image, a, side[k])
        images = []
        for k, (mid, a) in enumerate(self.images):
            images.append({"bufferView": b.image(enc[k]), "mimeType": "image/png" if a else "image/jpeg"})
        menc = self._encode_maps()
        for ref, j in self.refs:
            ref["index"] = len(images) + j
        for data in menc:
            images.append({"bufferView": b.image(data), "mimeType": "image/jpeg"})
        return {
            "images": images,
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
            "textures": [{"sampler": 0, "source": k} for k in range(len(images))],
            "imageBytes": sum(len(x) for x in enc.values()) + sum(len(x) for x in menc),
        }

    def _encode_maps(self) -> list[bytes]:
        """The map images (JPEG q 90), the largest halved until they fit MAP_BUDGET."""
        side = [max(m.shape[:2]) for m in self.maps]
        enc = [encode_image(m, False, side[k], 90) for k, m in enumerate(self.maps)]
        while enc and sum(len(x) for x in enc) > MAP_BUDGET:
            k = max(range(len(enc)), key=lambda i: (side[i], len(enc[i])))
            if side[k] <= 64:
                break
            side[k] //= 2
            enc[k] = encode_image(self.maps[k], False, side[k], 90)
        return enc


def part_extras(part: str, pivots: dict, axes: dict | None = None) -> dict | None:
    """A part's joint: a turret's yaw, a gun's pitch (on the turret), a rotor's spin (with its shaft `axes[part]`)."""
    base = part.split(".")[0]
    if base == "turret" and part in pivots:
        return {"joint": "yaw", "pivot": pivots[part]}
    if base == "gun" and part in pivots:
        return {"joint": "pitch", "pivot": pivots[part], "parent": "turret" if "turret" in pivots else None}
    if base == "rotor" and part in pivots:
        ex = {"joint": "spin", "pivot": pivots[part]}
        if axes and part in axes:
            ex["axis"] = axes[part]
        return ex
    return None


def write_unit_glb(path: Path, lods: list[dict], pivots: dict, meta: dict, asset_extras: dict,
                   dm: list | None = None, axes: dict | None = None, mats=None) -> int:
    """Writes one unit: three levels of {part: (verts, faces[, uv, face material ids])}, each part over VERT_CAP
    vertices split in chunks that keep its joint; `dm` is a list of (name, verts, faces, extras); `mats` resolves
    the material ids (`materials.Materials`). Returns the file's size."""
    b = _Bin()
    meshes: list[dict] = []
    nodes: list[dict] = [{"name": "unit", "children": [], "extras": meta}]
    looks = _Looks(mats)

    def textured_mesh(t, maps: bool) -> dict:
        v, f, uv, fm = full(t)
        prims = []
        for mid in sorted(np.unique(fm).tolist(), key=lambda i: -int((fm == i).sum())):
            sel = f[fm == mid]
            used, inv = np.unique(sel, return_inverse=True)
            gi, col, textured = looks.material(int(mid), maps)
            p = b.primitive(np.asarray(v)[used], inv.reshape(-1, 3), np.asarray(uv)[used] if textured else None, col)
            if gi is not None:
                p["material"] = gi
            prims.append(p)
        return {"primitives": prims}

    def node(name: str, parent: int, v=None, f=None, extras=None, item=None, maps: bool = False) -> int:
        n: dict = {"name": name}
        if item is not None and len(item[1]):
            meshes.append(textured_mesh(item, maps))
            n["mesh"] = len(meshes) - 1
        elif v is not None and len(f):
            meshes.append(b.mesh(v, f))
            n["mesh"] = len(meshes) - 1
        if extras:
            n["extras"] = extras
        nodes.append(n)
        nodes[parent].setdefault("children", []).append(len(nodes) - 1)
        return len(nodes) - 1

    for k, lod in enumerate(lods):
        parts, chunk_of = split_parts(lod)
        li = node(f"lod{k}", 0, extras={"triangles": tris(parts)})
        for part in sorted(parts, key=part_rank):
            if not len(parts[part][1]):
                continue
            node(part, li, extras=part_extras(chunk_of.get(part, part), pivots, axes), item=parts[part], maps=k == 0)
    if dm:
        di = node("dm", 0)
        for name, v, f, ex in dm:
            node(f"dm:{name}", di, v, f, ex)
    imgs = looks.write(b)
    nodes[0]["extras"]["imageBytes"] = imgs.pop("imageBytes", 0)
    gltf = {
        "asset": {"version": "2.0", "generator": asset_extras.get("source", ""), "extras": asset_extras},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes,
        "buffers": [{"byteLength": b.size}], "bufferViews": b.views, "accessors": b.accessors,
    }
    if looks.materials:
        gltf["materials"] = looks.materials
    gltf.update(imgs)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binb = b"".join(b.chunks)
    binb += b"\0" * ((-len(binb)) % 4)
    total = 12 + 8 + len(js) + 8 + len(binb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".glb.part")
    with tmp.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(binb), 0x004E4942) + binb)
    tmp.replace(path)
    return total


def write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.part")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


class Pack:
    """A model pack folder: its index, kept up to date as units are written."""

    def __init__(self, folder: Path, game: str, game_build: str, source: str):
        self.folder = Path(folder)
        self.index_path = self.folder / "model-pack.json"
        self.index = {"format": PACK_FORMAT, "version": 1, "game": game, "gameBuild": game_build, "source": source,
                      "units": {}}
        if self.index_path.is_file():
            try:
                old = json.loads(self.index_path.read_text(encoding="utf-8"))
                if old.get("format") == PACK_FORMAT and old.get("game") == game:
                    self.index["units"] = old.get("units", {})
            except (OSError, ValueError):
                pass
        self.index.update({"gameBuild": game_build, "source": source})
        self.bytes = 0

    def fresh(self, unit: str, fingerprint: str) -> bool:
        e = self.index["units"].get(unit)
        return bool(e and e.get("fingerprint") == fingerprint and e.get("source") == self.index["source"]
                    and (self.folder / e["file"]).is_file())

    def add(self, unit: str, parts: dict, domain: str, kind: str, key: str = "", pivots: dict | None = None,
            aliases: list | None = None, dm: list | None = None, fingerprint: str = "", extra: dict | None = None,
            anchor: str | None = None, size_points: np.ndarray | None = None, levels: list[dict] | None = None,
            axes: dict | None = None, sources: list | None = None, mats=None) -> dict:
        """Writes the unit: `parts` ({part: (verts, faces)}, figure frame) is its full level, `levels` the game's
        coarse and far ones (`pick_levels`); the levels it lacks are simplified from the one before.

        The unit's size (`box`, `length`, `width`, `height`) is that of `size_points` when given, else of every part
        but the aerials."""
        pivots = pivots or {}

        def welded(ps: dict) -> dict:
            out = {p: weld_item(ps[p]) for p in ps if len(ps[p][1])}
            return {p: x for p, x in out.items() if len(x[1])}

        game = [welded(x) for x in [parts, *(levels or [])]]
        game = [x for x in game if x]
        if not game:
            raise ValueError("no geometry")
        lods, simplified = game_lods(game, domain)
        if size_points is not None and len(size_points):
            allv = np.asarray(size_points, np.float64)
        else:
            sized = [t[0] for k, t in lods[0].items() if k != "aerial"]
            allv = np.concatenate(sized or [t[0] for t in lods[0].values()])
        lo, hi = allv.min(0), allv.max(0)
        fname = re.sub(r"[^a-z0-9_.-]", "_", unit.lower()) + ".glb"
        meta = {
            "kind": kind, "domain": domain, "key": key,
            "anchor": anchor or ("centre" if domain in ("air",) else "ground"),
            "box": [round(float(x), 4) for x in (*lo, *hi)], "pivots": pivots,
            "length": round(float(hi[0] - lo[0]), 3), "width": round(float(hi[2] - lo[2]), 3),
            "height": round(float(hi[1] - lo[1]), 3),
            "parts": sorted(lods[0]), "tris": [tris(x) for x in lods], "dm": len(dm or []),
            "levels": sources if sources is not None else list(range(len(game))),
            "simplified": [k for k, s in enumerate(simplified) if s],
        }
        if extra:
            meta.update(extra)
        size = write_unit_glb(self.folder / fname, lods, pivots, {"unit": unit, **meta},
                              {"source": self.index["source"], "version": UNIT_FORMAT, "game": self.index["game"],
                               "gameBuild": self.index["gameBuild"], "unit": unit, "scale": 1}, dm, axes, mats)
        self.bytes += size
        entry = {**meta, "file": fname, "aliases": sorted(set(aliases or [])), "fingerprint": fingerprint,
                 "gameBuild": self.index["gameBuild"], "source": self.index["source"],
                 "sha256": hashlib.sha256((self.folder / fname).read_bytes()).hexdigest()}
        # `name` is the real vehicle's name (what other games' units are matched on), `names` further names,
        # `type` the class word the viewer picks a stand-in figure by.
        display = entry.get("name") or ""
        entry["displayName"] = display
        entry["name"] = key or display
        # A person's names (`names` in `extra`: the ones recordings use for his side and role) and class word stay.
        given = [n for n in (extra or {}).get("names", []) if n != entry["name"]]
        entry["names"] = given or ([display] if display and display != entry["name"] else [])
        entry["type"] = (extra or {}).get("type") or kind + (" helicopter" if kind.startswith("heli") else "")
        self.index["units"][unit] = entry
        return entry

    def save(self) -> None:
        write_json(self.index_path, self.index)


def write_catalog(path: Path, game: str, game_build: str, source: str, items: list[dict]) -> None:
    write_json(path, {"format": CATALOG_FORMAT, "version": 1, "game": game, "gameBuild": game_build,
                      "source": source, "items": sorted(items, key=lambda i: (i.get("kind", ""), i["id"]))})


def levels_dir(given: str | None = None) -> Path | None:
    import os

    lv = given or os.environ.get("HEAT3D_LEVELS")
    return Path(lv) if lv else None
