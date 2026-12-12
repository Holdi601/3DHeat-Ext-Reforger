"""
Do a level's placed models stand on its ground? A check on an extracted level .glb (no game files needed).

    python tools/probe_level_heights.py <Level.glb> [--max-floating 2.0] [--above 3.0]

Every `structure:*` node's origin is compared with the ground mesh (`ground:*`) under it. Models whose origin is
more than `--above` metres over the ground are "floating"; more than `--max-floating` percent of them fails (exit 1).
Placed models at the wrong height showed as dark clusters over woods and runways (prefab flags read wrong, 0.10.0).
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
_TYPES = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}


def _read(path: Path):
    f = path.open("rb")
    head = f.read(20)
    if head[:4] != b"glTF" or head[16:20] != b"JSON":
        raise ValueError(f"{path}: not a binary glTF")
    n = struct.unpack_from("<I", head, 12)[0]
    doc = json.loads(f.read(n))
    return f, doc, 20 + n + 8


def _accessor(f, doc, base: int, i: int) -> np.ndarray:
    a = doc["accessors"][i]
    bv = doc["bufferViews"][a["bufferView"]]
    comp, dt = _COMPONENTS[a["type"]], np.dtype(_TYPES[a["componentType"]])
    f.seek(base + bv.get("byteOffset", 0) + a.get("byteOffset", 0))
    stride = bv.get("byteStride") or comp * dt.itemsize
    raw = np.frombuffer(f.read(stride * (a["count"] - 1) + comp * dt.itemsize), np.uint8)
    raw = np.pad(raw, (0, stride * a["count"] - raw.size)).reshape(a["count"], stride)
    return raw[:, : comp * dt.itemsize].copy().view(dt).reshape(a["count"], comp)


def heights(path: Path, cell: float = 4.0) -> np.ndarray:
    """Each placed model's origin height over the ground under it (metres), for models over the ground mesh."""
    f, doc, base = _read(path)
    with f:
        nodes = doc.get("nodes", [])
        ground = [nd for nd in nodes if nd.get("name", "").startswith("ground") and "mesh" in nd]
        if not ground:
            raise ValueError(f"{path}: no ground node")
        pos = np.concatenate([_accessor(f, doc, base, p["attributes"]["POSITION"])
                              for nd in ground for p in doc["meshes"][nd["mesh"]]["primitives"]])
    x0, z0 = float(pos[:, 0].min()), float(pos[:, 2].min())
    ix = ((pos[:, 0] - x0) / cell).astype(np.int64)
    iz = ((pos[:, 2] - z0) / cell).astype(np.int64)
    grid = np.full((ix.max() + 1, iz.max() + 1), np.nan, np.float32)
    grid[ix, iz] = pos[:, 1]
    out = []
    for nd in nodes:
        if not nd.get("name", "").startswith("structure:"):
            continue
        m = nd.get("matrix")
        x, y, z = (m[12], m[13], m[14]) if m else tuple(nd.get("translation", (0.0, 0.0, 0.0)))
        gx, gz = int((x - x0) // cell), int((z - z0) // cell)
        if 0 <= gx < grid.shape[0] and 0 <= gz < grid.shape[1] and not np.isnan(grid[gx, gz]):
            out.append(y - float(grid[gx, gz]))
    return np.asarray(out, np.float64)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("glb", type=Path)
    ap.add_argument("--above", type=float, default=3.0, help="metres over the ground that count as floating")
    ap.add_argument("--max-floating", type=float, default=2.0, help="percent of floating models that fails")
    a = ap.parse_args(argv)
    d = heights(a.glb)
    if d.size == 0:
        print(f"{a.glb.name}: no placed models over the ground")
        return 0
    floating = 100.0 * float(np.mean(d > a.above))
    near = 100.0 * float(np.mean(np.abs(d) <= a.above))
    ok = floating <= a.max_floating
    print(f"{a.glb.name}: {d.size} placed models, {near:.1f}% within {a.above:g} m of the ground, "
          f"{floating:.1f}% above it (at most {a.max_floating:g}%): {'ok' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
