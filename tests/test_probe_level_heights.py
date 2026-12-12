"""tools/probe_level_heights.py on a synthetic level: placed models on the ground pass, floating ones fail."""

from __future__ import annotations

import importlib.util
import json
import struct
from pathlib import Path

import numpy as np

_SPEC = importlib.util.spec_from_file_location("probe_level_heights",
                                               Path(__file__).resolve().parents[1] / "tools" / "probe_level_heights.py")
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)


def _level(path: Path, objects: list[tuple[float, float, float]]) -> Path:
    # A 100 x 100 m ground sloping 0.1 m per metre in x, 2 m apart, and one structure node per object.
    xs, zs = np.meshgrid(np.arange(0, 101, 2.0), np.arange(0, 101, 2.0), indexing="ij")
    pos = np.stack([xs.ravel(), 0.1 * xs.ravel(), zs.ravel()], 1).astype(np.float32)
    blob = pos.tobytes()
    nodes = [{"name": "ground:Test", "mesh": 0}]
    for x, y, z in objects:
        nodes.append({"name": "structure:Rock", "mesh": 0,
                      "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]})
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes,
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 0}]}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
                          "min": pos.min(0).tolist(), "max": pos.max(0).tolist()}],
           "bufferViews": [{"buffer": 0, "byteLength": len(blob)}], "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + 8 + len(js) + 8 + len(blob))
                     + struct.pack("<I", len(js)) + b"JSON" + js + struct.pack("<I", len(blob)) + b"BIN\0" + blob)
    return path


def test_models_on_the_ground_pass(tmp_path, capsys):
    on = [(x, 0.1 * x + 0.5, z) for x in range(5, 95, 10) for z in range(5, 95, 10)]
    glb = _level(tmp_path / "on.glb", on)
    d = probe.heights(glb)
    assert d.size == len(on) and np.all(np.abs(d) < 1.0)
    assert probe.main([str(glb)]) == 0
    assert "ok" in capsys.readouterr().out


def test_floating_models_fail(tmp_path, capsys):
    # models at twice their height over the ground (the 0.10.0 prefab flags bug): a quarter float well above it
    objs = [(x, 0.1 * x + (2 * 0.1 * x + 6 if i % 4 == 0 else 0.2), z)
            for i, (x, z) in enumerate((x, z) for x in range(5, 95, 10) for z in range(5, 95, 10))]
    glb = _level(tmp_path / "float.glb", objs)
    assert probe.main([str(glb)]) == 1
    assert "FAIL" in capsys.readouterr().out
    assert probe.main([str(glb), "--max-floating", "30"]) == 0
