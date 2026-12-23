"""
A world's placed models drawn as themselves, in their materials, and the level `.glb` that holds them.

Each placed model (`enfusionworld.place_structures`) is read once (`xob.py`) at one of its own levels of detail and
drawn wherever it stands, as a glTF mesh many nodes share (each node: `structure:<model>`, its placement as the
node's matrix). The level of detail is the finest within a triangle budget: TREE_TRIS for vegetation (a tree's
far levels are crossed cards cut out by their alpha), BIG_TRIS for models over BIG metres across (buildings),
SMALL_TRIS for the rest; a model with no level within it is drawn at its coarsest. A whole map would hold far
more than a browser draws, so the budgets shrink together (halving, `plan`) until every placed model's triangles
add up to LEVEL_TRIS at most (from the models' headers, before anything is decoded); at MIN_SCALE the smallest
placed models are left out until they do. A model that does not read is
drawn as its box, as before.

Materials as `materials.py` resolves them, their images at most 512 px (`IMAGE_SIDE`), one image per material
however often it is drawn, identical images once (a leaf atlas several materials share): JPEG, or PNG where its alpha
cuts it out (foliage, fences, decals: glTF MASK); glass BLEND; a surface drawn in the terrain's own textures (`MatTerrainObject`) in the ground's mean colour. Every
primitive carries COLOR_0, the material's colour (sRGB bytes), and TEXCOORD_0 when it has an image
(repeating: a wall's UVs may run past 0..1). A material's `baseColorFactor` stays white (but for glass's alpha):
glTF multiplies it with COLOR_0. A textured material also carries its normal map and metal/roughness image
(`materials.py`; at most 256 px, identical images once, MAP_BUDGET bytes in all, then none).

The vegetation's instanced kinds (`levelplants.py`) are drawn in the same materials, one primitive per material,
their images shared with the placed models'.

The ground keeps its colour map (POSITION, NORMAL, TEXCOORD_0 and one JPEG, clamped), the sea its flat colour.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .enfusion import EnfusionError
from .xob import Xob

TREE_TRIS = 400
BIG_TRIS = 6000
SMALL_TRIS = 1200
BIG = 8.0
#: The placed models' triangles in all, at most (`plan`), and the smallest budget share before small models go.
LEVEL_TRIS = 12_000_000
MIN_SCALE = 1 / 16
IMAGE_SIDE = 512
#: The placed models' normal and metal/roughness images in all, encoded, at most about this many bytes.
MAP_BUDGET = 50_000_000
VEGETATION = re.compile(r"^assets/vegetation/", re.I)


@dataclass
class Prim:
    positions: np.ndarray  # (n, 3) float32, model space (game frame)
    faces: np.ndarray  # (m, 3)
    uv: np.ndarray  # (n, 2) float32
    material: int  # material id (`Materials`)


class ObjectModels:
    """Placed models read at their chosen level of detail, cached; `report` counts what was read and what not."""

    def __init__(self, fs, mats) -> None:
        self.fs = fs
        self.mats = mats
        self._cache: dict[str, list[Prim] | None] = {}
        self.report: dict[str, int] = {}
        self.scale = 1.0  # the budgets' share (`plan`)

    def budget(self, path: str, size: float) -> int:
        base = TREE_TRIS if VEGETATION.match(path) else BIG_TRIS if size >= BIG else SMALL_TRIS
        return int(base * self.scale)

    def plan(self, placed: list, total: int = LEVEL_TRIS) -> list:
        """Sets the largest budget share (1, 1/2, ... down to MIN_SCALE) whose levels of detail keep the placed
        models' triangles within `total`, from the models' headers; past that the smallest placed models are left
        out until they fit. Returns the placed models kept."""
        counts: dict[str, list[int]] = {}
        for p in placed:
            if p.model not in counts:
                try:
                    counts[p.model] = [sum(s.triangles for s in lod.submeshes) for lod in Xob(self.fs.read(p.model)).lods]
                except (FileNotFoundError, KeyError, EnfusionError, ValueError, IndexError, struct.error):
                    counts[p.model] = [12]

        def cost(p) -> int:
            c = counts[p.model] or [12]
            b = self.budget(p.model, p.size)
            return next((x for x in c if 0 < x <= b), c[-1])

        self.scale = 1.0
        while True:
            n = sum(cost(p) for p in placed)
            if n <= total or self.scale <= MIN_SCALE:
                break
            self.scale /= 2
        kept = placed
        if n > total:
            kept, n = [], 0
            for p in sorted(placed, key=lambda q: -q.size):
                c = cost(p)
                if n + c > total:
                    break
                kept.append(p)
                n += c
            smallest = min((p.size for p in kept), default=0.0)
            self._note(f"smaller than {smallest:.1f} m across (the level's triangle budget)", len(placed) - len(kept))
        self.report["placed model triangles (planned)"] = n
        return kept

    def _note(self, k: str, n: int = 1) -> None:
        self.report[k] = self.report.get(k, 0) + n

    def get(self, path: str, size: float) -> list[Prim] | None:
        key = path.lower()
        if key in self._cache:
            return self._cache[key]
        prims = None
        try:
            prims = self._read(path, size)
        except (FileNotFoundError, KeyError, EnfusionError, ValueError, IndexError, struct.error) as exc:
            self._note(f"model not read ({type(exc).__name__}): drawn as its box")
        self._cache[key] = prims
        return prims

    def _read(self, path: str, size: float) -> list[Prim] | None:
        x = Xob(self.fs.read(path))
        if not x.lods:
            return None
        mids = [self.mats.id(p, n) for n, p in x.materials]
        drawn = [self.mats.by_id(i).kind != "skip" for i in mids]
        counts = [sum(s.triangles for s in lod.submeshes if s.material < len(drawn) and drawn[s.material])
                  for lod in x.lods]
        budget = self.budget(path, size)
        level = next((k for k, n in enumerate(counts) if 0 < n <= budget), len(counts) - 1)
        groups: dict[int, list] = {}
        for mesh in x.mesh(level):
            k = mesh.submesh.material
            if k >= len(mids) or not drawn[k] or not len(mesh.faces):
                continue
            m = self.mats.by_id(mids[k])
            if mesh.uvs:
                uv = mesh.uvs[min(m.uv_set, len(mesh.uvs) - 1)]
                uv = uv * np.array(m.uv_scale, np.float32) + np.array(m.uv_offset, np.float32)
            else:
                uv = np.zeros((len(mesh.positions), 2), np.float32)
            groups.setdefault(mids[k], []).append((mesh.positions, mesh.faces, uv))
        out = []
        for mid, items in groups.items():
            at, vs, fs, uvs = 0, [], [], []
            for v, f, uv in items:
                vs.append(np.asarray(v, np.float32))
                fs.append(np.asarray(f, np.int64) + at)
                uvs.append(np.asarray(uv, np.float32))
                at += len(v)
            out.append(Prim(np.concatenate(vs), np.concatenate(fs), np.concatenate(uvs), mid))
        self._note("models read")
        return out or None


class _Glb:
    def __init__(self) -> None:
        self.bin = bytearray()
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def view(self, data: bytes, target: int | None = None) -> int:
        self.bin.extend(b"\0" * ((-len(self.bin)) % 4))
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            v["target"] = target
        self.bin.extend(data)
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, data: np.ndarray, kind: str, component: int, target: int = 34962, **extra) -> int:
        a = np.ascontiguousarray(data)
        acc = {"bufferView": self.view(a.tobytes(), target), "componentType": component, "count": len(a), "type": kind,
               **extra}
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def primitive(self, v, f, uv=None, colour=None, normals=None) -> dict:
        v = np.asarray(v, np.float32)
        attrs = {"POSITION": self.accessor(v, "VEC3", 5126, min=v.min(0).tolist(), max=v.max(0).tolist())}
        if normals is not None:
            attrs["NORMAL"] = self.accessor(np.asarray(normals, np.float32), "VEC3", 5126)
        if uv is not None:
            attrs["TEXCOORD_0"] = self.accessor(np.asarray(uv, np.float32), "VEC2", 5126)
        if colour is not None:
            c = np.tile(np.asarray(colour, np.uint8).reshape(1, 4), (len(v), 1))
            attrs["COLOR_0"] = self.accessor(c, "VEC4", 5121, normalized=True)
        f = np.asarray(f).reshape(-1)
        idx = f.astype(np.uint16 if len(v) < 65536 else np.uint32)
        i = self.accessor(idx, "SCALAR", 5123 if idx.dtype == np.uint16 else 5125, target=34963)
        return {"attributes": attrs, "indices": i, "mode": 4}


def _colour_bytes(rgb) -> tuple:
    return tuple(int(round(float(np.clip(c, 0, 1)) * 255)) for c in rgb[:3]) + (255,)


def _write_kinds(g: _Glb, meshes: list, nodes: list, material, kinds: list, stats: dict) -> None:
    """Each kind as a node with `EXT_mesh_gpu_instancing` over its finest shape, its coarser shapes' meshes in
    `extras.lods`, the distance up to which each but the last is drawn in `extras.lodDistances`. A shape is one
    primitive per material, in the placed models' materials (`material(id)` -> glTF index, COLOR_0, textured), so an
    image is written once however many kinds and models draw it."""
    from heat3d_gamefiles.glb import compute_normals

    for k in kinds:
        if not k.count or not k.shapes or not len(k.shapes[0][1]):
            continue
        label = f"plants:{k.name}"
        ids = []
        for i, (v, f, uv, parts) in enumerate(k.shapes):
            n = compute_normals(np.asarray(v, np.float64), np.asarray(f, np.int64))
            prims = []
            for mid, v0, v1, f0, f1 in sorted(parts, key=lambda p: p[3] - p[4]):
                if f1 <= f0:
                    continue
                gi, col, textured = material(mid)
                q = g.primitive(v[v0:v1], np.asarray(f[f0:f1], np.int64) - v0, uv[v0:v1] if textured else None, col,
                                n[v0:v1])
                q["material"] = gi
                prims.append(q)
            meshes.append({"name": label if i == 0 else f"{label} {k.labels[i]}", "primitives": prims})
            ids.append(len(meshes) - 1)

        def inst(data, kind, bounds=False):
            d = np.ascontiguousarray(data, np.float32)
            extra = {"min": d.min(0).tolist(), "max": d.max(0).tolist()} if bounds else {}
            return g.accessor(d, kind, 5126, target=None, **extra)

        attrs = {"TRANSLATION": inst(k.translation, "VEC3", True), "ROTATION": inst(k.rotation, "VEC4"),
                 "SCALE": inst(k.scale, "VEC3")}
        if k.rows is not None:
            for r in range(3):
                attrs[f"_ROW{r}"] = inst(np.asarray(k.rows)[:, r, :], "VEC4")
        extras = {"kind": k.name, "family": "trees", "lods": ids[1:], "levels": list(k.labels),
                  "triangles": k.triangles, "count": int(k.count), "height": round(float(k.height), 3)}
        if k.lod_distances:
            extras["lodDistances"] = [float(d) for d in k.lod_distances]
        nodes.append({"name": label, "mesh": ids[0], "extensions": {"EXT_mesh_gpu_instancing": {"attributes": attrs}},
                      "extras": extras})
        stats["plants"] += int(k.count)
        stats["plantKinds"] += 1
        stats["plantTriangles"] += k.triangles[0]


def write_level(path: Path, name: str, ground: tuple, water: tuple | None, placed: list, models: ObjectModels,
                boxes: tuple | None, extras: dict | None = None, kinds: list | None = None) -> dict:
    """Writes the level: `ground` (positions, faces, uv, image or None), `water` (positions, faces) or None, the
    placed models (`placed`: items with `model`, `rot` 3x3 for row vectors, scale included, `at` and `size`),
    `boxes` (positions, faces) for those whose model did not read, and the vegetation as instanced kinds
    (`levelplants.Kind`) in the same materials. Returns counts."""
    from heat3d_gamefiles.glb import compute_normals

    from .modelpack import encode_image

    g = _Glb()
    meshes: list[dict] = []
    nodes: list[dict] = []
    materials: list[dict] = []
    images: list[dict] = []
    textures: list[dict] = []
    samplers = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497},
                {"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}]
    stats = {"objects": 0, "boxes": 0, "models": 0, "materials": 0, "images": 0, "imageBytes": 0, "triangles": 0,
             "mapBytes": 0, "plants": 0, "plantKinds": 0, "plantTriangles": 0}

    def image(data: bytes, mime: str, sampler: int) -> int:
        images.append({"bufferView": g.view(data), "mimeType": mime})
        textures.append({"sampler": sampler, "source": len(images) - 1})
        stats["images"] += 1
        stats["imageBytes"] += len(data)
        return len(textures) - 1

    # ground
    gv, gf, guv, gimg = ground
    gn = compute_normals(np.asarray(gv, np.float64), np.asarray(gf, np.int64))
    gmat: dict = {"name": "ground", "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 1.0}}
    gcol = (140, 133, 115, 255)
    if gimg is not None:
        t = image(encode_image(gimg, False, max(gimg.shape[:2])), "image/jpeg", 1)
        gmat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": t}
        gcol = _colour_bytes(np.asarray(gimg[..., :3], np.float32).reshape(-1, 3).mean(0) / 255.0)
    materials.append(gmat)
    gp = g.primitive(gv, gf, guv if gimg is not None else None, gcol, gn)
    gp["material"] = 0
    meshes.append({"primitives": [gp]})
    nodes.append({"name": f"ground:{name}", "mesh": 0})
    if water is not None and len(water[1]):
        wv, wf = water
        materials.append({"name": "water", "pbrMetallicRoughness": {"metallicFactor": 0.0}})
        wp = g.primitive(wv, wf, None, (56, 102, 140, 255))
        wp["material"] = len(materials) - 1
        meshes.append({"primitives": [wp]})
        nodes.append({"name": f"water:{name}", "mesh": len(meshes) - 1})
    # materials of the placed models, made as they are drawn
    gl_mat: dict[int, tuple] = {}
    map_of: dict[bytes, int] = {}

    def map_image(img: np.ndarray) -> int | None:
        h = hashlib.blake2b(img.tobytes(), digest_size=16)
        h.update(repr(img.shape).encode())
        k = h.digest()
        if k not in map_of:
            if stats["mapBytes"] > MAP_BUDGET:
                return None
            data = encode_image(img, False, max(img.shape[:2]), 90)
            stats["mapBytes"] += len(data)
            map_of[k] = image(data, "image/jpeg", 0)
        return map_of[k]

    base_of: dict[bytes, int] = {}

    def base_image(img: np.ndarray, cut: bool) -> int:
        """A base colour image, written once however many materials draw it (a leaf atlas several trees share)."""
        h = hashlib.blake2b(img.tobytes(), digest_size=16)
        h.update(repr((img.shape, cut)).encode())
        k = h.digest()
        if k not in base_of:
            base_of[k] = image(encode_image(img, cut, IMAGE_SIDE), "image/png" if cut else "image/jpeg", 0)
        return base_of[k]

    def material(mid: int) -> tuple:
        if mid not in gl_mat:
            m = models.mats.by_id(mid)
            pbr: dict = {"metallicFactor": 0.0, "roughnessFactor": 1.0}
            alpha = float(m.alpha) if m.kind == "blend" else 1.0
            if m.image is not None:
                cut = m.kind == "mask"
                pbr["baseColorTexture"] = {"index": base_image(m.image, cut)}
                pbr["baseColorFactor"] = [1.0, 1.0, 1.0, alpha]
            else:  # the colour is the primitive's COLOR_0 (glTF multiplies the two)
                pbr["baseColorFactor"] = [1.0, 1.0, 1.0, alpha]
            d: dict = {"name": m.name[:64], "pbrMetallicRoughness": pbr}
            if m.kind == "mask":
                d["alphaMode"], d["alphaCutoff"], d["doubleSided"] = "MASK", round(float(m.cutoff), 3), True
            elif m.kind == "blend":
                d["alphaMode"], d["doubleSided"] = "BLEND", True
            elif m.double_sided:
                d["doubleSided"] = True
            if m.extra:
                d["extras"] = {"kind": m.extra}
            if m.image is not None and m.normal is not None:
                t = map_image(m.normal)
                if t is not None:
                    d["normalTexture"] = {"index": t, "texCoord": 0, "scale": round(float(m.normal_scale), 3)}
            if m.image is not None and m.mr is not None:
                t = map_image(m.mr)
                if t is not None:
                    pbr["metallicRoughnessTexture"], pbr["metallicFactor"] = {"index": t}, 1.0
                    if m.occlusion:
                        d["occlusionTexture"] = {"index": t}
            materials.append(d)
            stats["materials"] += 1
            col = gcol if m.extra == "terrain" else _colour_bytes(m.colour)
            gl_mat[mid] = (len(materials) - 1, col, m.image is not None)
        return gl_mat[mid]

    mesh_of: dict[str, int | None] = {}
    tris_of: dict[str, int] = {}
    for p in placed:
        key = p.model.lower()
        if key not in mesh_of:
            prims = models.get(p.model, p.size)
            if prims is None:
                mesh_of[key] = None
            else:
                out = []
                for pr in sorted(prims, key=lambda q: -len(q.faces)):
                    gi, col, textured = material(pr.material)
                    q = g.primitive(pr.positions, pr.faces, pr.uv if textured else None, col)
                    q["material"] = gi
                    out.append(q)
                meshes.append({"name": p.model.rsplit("/", 1)[-1], "primitives": out})
                mesh_of[key] = len(meshes) - 1
                tris_of[key] = sum(len(pr.faces) for pr in prims)
                stats["models"] += 1
        mi = mesh_of[key]
        if mi is None:
            continue
        m4 = np.eye(4)
        m4[:3, :3] = np.asarray(p.rot, np.float64).T  # row-vector rotation -> column-vector matrix
        m4[:3, 3] = p.at
        nodes.append({"name": f"structure:{p.model.rsplit('/', 1)[-1].rsplit('.', 1)[0]}", "mesh": mi,
                      "matrix": [round(float(x), 6) for x in m4.flatten(order="F")]})
        stats["objects"] += 1
        stats["triangles"] += tris_of[key]
    if boxes is not None and len(boxes[1]):
        materials.append({"name": "box", "pbrMetallicRoughness": {"metallicFactor": 0.0}})
        bp = g.primitive(boxes[0], boxes[1], None, (191, 189, 179, 255))
        bp["material"] = len(materials) - 1
        meshes.append({"primitives": [bp]})
        nodes.append({"name": f"structure:{name}", "mesh": len(meshes) - 1})
        stats["boxes"] = len(boxes[1]) // 12
    _write_kinds(g, meshes, nodes, material, kinds or [], stats)
    gltf = {
        "asset": {"version": "2.0", "generator": "heat3d-reforger-maps", "extras": extras or {}},
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes,
        "materials": materials, "buffers": [{"byteLength": len(g.bin)}], "bufferViews": g.views,
        "accessors": g.accessors,
    }
    if images:
        gltf.update({"images": images, "textures": textures, "samplers": samplers})
    if any("extensions" in n for n in nodes):
        # Not required: a reader without it still shows each kind's finest shape once, at the origin.
        gltf["extensionsUsed"] = ["EXT_mesh_gpu_instancing"]
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    g.bin.extend(b"\0" * ((-len(g.bin)) % 4))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".glb.part")
    with tmp.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(g.bin)))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(g.bin), 0x004E4942))
        fh.write(g.bin)
    tmp.replace(path)
    return stats
