"""Rally stages as race courses, on a made-up stage world (no game files): the lists of objects inside an entity's
properties, the map a stage lies on, the line, gates and medal times, the glb and the content hooks."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from heat3d_ext_reforger import cli, standalone_spec as spec
from heat3d_ext_reforger.course import read_race_world, stage_files, stages
from heat3d_ext_reforger.enfusion import FileSystem

from .test_enfusion import EBIN, glb_json, pak, rdb, terrain_files, world_bytes

NAMES = ["SubScene", "Parent", "SplineShapeEntity", "coords", "angles", "Points", "ShapePoint", "Position", "Data",
         "SplinePointData", "InTangent", "SCR_RaceEntity", "m_aRaceRecords", "SCR_RaceRecord", "m_fFinalTime",
         "m_sWinningText", "m_raceStartingPoint", "PointInfo", "Offset", "m_sRaceName", "m_aIcons",
         "SCR_RaceStartCheckpoint", "SCR_RaceRoadCheckpoint", "SCR_RaceEndCheckpoint", "m_iCheckpointID"]
MAP, STAGE = "1111111111111111", "2222222222222222"


def _f(w: EBIN, key: str, v: float) -> bytes:
    return w.n(key) + b"\x06" + struct.pack("<f", v)


def _s(w: EBIN, key: str, text: str) -> bytes:
    return w.n(key) + b"\x0c" + struct.pack("<H", len(text)) + text.encode()


def _obj(w: EBIN, cls: str, props: bytes, oid: bool = True, label: str | None = None) -> bytes:
    out = w.n(cls)
    if label:
        out += b"\x43" + struct.pack("<H", len(label)) + label.encode()
    if oid:
        out += b"\x44" + bytes(range(8))
    return out + w.block(bytes(3) + props)


def stage_bytes() -> bytes:
    w = EBIN(NAMES, [MAP])
    sub = w.entity("SubScene", None, w.n("Parent") + w.guid(MAP))
    tangent = _obj(w, "SplinePointData", w.vec("InTangent", 0, 0, 0), oid=False, label="SplinePointData")
    points = w.block(
        _obj(w, "ShapePoint", w.vec("Position", 0, 0, 0))
        + _obj(w, "ShapePoint", w.vec("Position", 4, 0, 0) + w.n("Data") + w.block(tangent))
        + _obj(w, "ShapePoint", w.vec("Position", 4, 0, 4))
    )
    records = w.block(
        _obj(w, "SCR_RaceRecord", _f(w, "m_fFinalTime", 61.5) + _s(w, "m_sWinningText", "#AR-RallyDLC-Medal_Gold"))
        + _obj(w, "SCR_RaceRecord", _f(w, "m_fFinalTime", 70.0) + _s(w, "m_sWinningText", "#AR-RallyDLC-Medal_Silver"))
    )
    icons = w.block(w.guid(MAP) + w.guid(MAP))  # a list of plain values: skipped whole
    race_props = (w.vec("coords", 0, 0, 0) + w.n("m_aRaceRecords") + records
                  + w.n("m_raceStartingPoint") + _obj(w, "PointInfo", w.vec("Offset", 1, 0, 1), oid=False)
                  + w.n("m_aIcons") + icons + _s(w, "m_sRaceName", "#AR-RallyDLC-RaceName_Hill"))
    gates = (w.entity("SCR_RaceStartCheckpoint", None, w.vec("coords", 0, 0, 0) + w.vec("angles", 0, 90, 0))
             + w.entity("SCR_RaceRoadCheckpoint", None, w.vec("coords", 4, 0, 0) + w.n("m_iCheckpointID") + b"\x01"
                        + struct.pack("<i", 1))
             + w.entity("SCR_RaceEndCheckpoint", None, w.vec("coords", 4, 0, 4)))
    race = w.entity("SCR_RaceEntity", None, race_props + w.block(gates), name="RaceHill")
    spline = w.entity("SplineShapeEntity", None, w.vec("coords", 2, 0, 2) + w.n("Points") + points + w.block(race))
    return w.bytes(sub + spline)


TABLE = (b'StringTableRuntime {\n Ids {\n  "AR-RallyDLC-RaceName_Hill"\n  "AR-Other"\n }\n'
         b' Texts {\n  "Hill "\\\n  "Climb"\n  "Other"\n }\n}\n')


def install(tmp_path: Path) -> Path:
    files = terrain_files()
    files["worlds/Isle/Isle.ent"] = world_bytes()
    files["worlds/Rally_Isle_Hill.ent"] = stage_bytes()
    files["worlds/Rally_Isle_Base.ent"] = stage_bytes()  # a base the stages build on: not a stage
    files["Language/localization.en_us.conf"] = TABLE
    addon = tmp_path / "addons" / "data"
    addon.mkdir(parents=True)
    (addon / "data.pak").write_bytes(pak(files))
    (addon / "resourceDatabase.rdb").write_bytes(rdb({"worlds/Isle/Isle.ent": MAP,
                                                      "worlds/Rally_Isle_Hill.ent": STAGE}))
    return tmp_path


def test_lists_of_objects_in_properties():
    world = read_race_world(stage_bytes())
    spline = next(e for e in world.entities if e.cls == "SplineShapeEntity")
    pts = spline.props["Points"]
    assert [p["Position"] for p in pts] == [(0, 0, 0), (4, 0, 0), (4, 0, 4)]
    assert pts[1]["Data"][0]["class"] == "SplinePointData" and pts[1]["Data"][0]["name"] == "SplinePointData"
    race = next(e for e in world.entities if e.cls == "SCR_RaceEntity")
    assert race.name == "RaceHill" and race.props["m_aIcons"] is None
    assert race.props["m_raceStartingPoint"]["Offset"] == (1, 0, 1)
    assert [e.cls for e in world.entities if e.parent is not None][:2] == ["SCR_RaceEntity", "SCR_RaceStartCheckpoint"]
    assert not world.unread


def test_stage_line_gates_medals_and_map(tmp_path):
    root = install(tmp_path)
    fs = FileSystem.of_install(root)
    assert [s for s, _ in stage_files(fs)] == ["Rally_Isle_Hill"]
    (st,) = stages(fs, root)
    assert st.parent == "Isle" and st.name == "Hill Climb"
    assert st.line.tolist() == [[2, 0, 2], [6, 0, 2], [6, 0, 6]] and st.length == 8
    assert [g["kind"] for g in st.gates] == ["start", "checkpoint", "finish"]
    assert st.gates[0]["position"] == [2, 0, 2] and st.gates[0]["heading"] == 90
    assert st.gates[2]["position"] == [6, 0, 6] and st.gates[1]["number"] == 1
    assert st.medals == [{"medal": "gold", "seconds": 61.5}, {"medal": "silver", "seconds": 70.0}]


def test_course_glb_and_content(tmp_path, capsys):
    root = install(tmp_path / "game")
    levels = tmp_path / "levels" / "arma-reforger"
    assert cli.main(["courses", "--install", str(root), "--levels", str(levels)]) == 0
    out = levels / "courses" / "Rally_Isle_Hill.glb"
    doc = glb_json(out)
    names = [n["name"] for n in doc["nodes"]]
    assert names[:2] == ["ground:Rally_Isle_Hill", "road:Rally_Isle_Hill"]
    assert {"structure:start", "structure:checkpoint", "structure:finish"} <= set(names)
    from heat3d_ext_reforger.app.manifest import Manifest

    entry = Manifest(levels, "heat3d-reforger").entries["content:Rally_Isle_Hill"]
    assert entry["outputs"] == ["arma-reforger/courses/Rally_Isle_Hill.glb"]
    x = doc["asset"]["extras"]
    assert x["level"] == "Isle" and x["name"] == "Hill Climb" and x["length_m"] == 8 and len(x["gates"]) == 3
    assert x["source"].startswith("heat3d-reforger-maps") and x["frame"]["z"] == "north"
    capsys.readouterr()
    assert cli.main(["courses", "--json", "--install", str(root), "--levels", str(levels)]) == 0
    assert json.loads(capsys.readouterr().out)["courses"][0]["extracted"] is True
    # the content hooks: the stage is a course, extracted into the game's folder
    course = next(c for c in spec._contents(root) if c.id == "Rally_Isle_Hill")
    assert course.kind == "course" and course.title == "Hill Climb (rally stage, Isle)"
    assert [p.name for p in course.sources] == ["resourceDatabase.rdb"]
    again = tmp_path / "again" / "arma-reforger"
    assert spec._extract_content(root, course, again, print) == [again / "courses" / "Rally_Isle_Hill.glb"]
