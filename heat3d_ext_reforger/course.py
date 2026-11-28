"""
Rally stages as race courses: `<levels>/arma-reforger/courses/<Stage>.glb`.

A rally stage is a world of its own that sits on a map's terrain (`worlds/Rally_<Map>_<Stage>.ent`, a `SubScene`
whose `Parent` is the map's world): a race (`SCR_RaceEntity`) on a spline (the stage's line, its points relative to
the spline's own place), with a start, numbered road checkpoints and a finish as the race's children, and the times
for the gold, silver and bronze medals. The binary world file (`EBIN`) keeps those points and records as lists of
objects inside an entity's properties; `_RaceWorld` reads them (the level reader skips them).

A course's glb is in the level's own frame (x east, y up, z north, metres from the map's origin), so it lies on the
map's level exactly: the ground of the corridor round the stage from the map's terrain, the stage's line as a road
ribbon on it, and a gate at the start, at every checkpoint and at the finish. Its `asset.extras` say the stage's
name, its map, its length, the checkpoints in order and the medal times.
"""

from __future__ import annotations

import math
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .enfusion import EnfusionError
from .enfusionworld import _Ebin, rotation

#: How far round the stage's line the ground is kept, metres; the ground's spacing; the ribbon's width.
MARGIN = 150.0
GROUND_SPACING = 4.0
ROAD_WIDTH = 7.0
COURSE_FORMAT = 1


class _RaceWorld(_Ebin):
    """The binary world reader, also reading the lists of objects and the objects a property holds."""

    def _objects(self, at: int, end: int) -> list[dict]:
        out = []
        while at < end:
            obj, at = self._object(at)
            out.append(obj)
        return out

    def _object(self, at: int) -> tuple[dict, int]:
        d = self.d
        cls, at = self._name(at)
        label = None
        while at < len(d) and d[at] in (0x43, 0x44, 0x45):
            if d[at] == 0x43:  # the object's name
                label, at = self._label(at)
            elif d[at] == 0x44:  # the object's own 64-bit id
                at += 9
            else:  # a reference to an id written before
                at += 3
        props: dict = {"name": label} if label else {}
        if at < len(d) and d[at] == 0x0E:
            inner, stop = self._block(at)
            props.update(self._values(inner + 3, stop))
            at = stop
        return {"class": cls, **props}, at

    def _values(self, at: int, end: int) -> dict:
        """The properties of an object inside a property: like an entity's, without child entities."""
        return self._read(at, end, None)

    def _props(self, at: int, end: int, me: int) -> dict:
        return self._read(at, end, me)

    def _read(self, at: int, end: int, me: int | None) -> dict:
        d, out = self.d, {}
        while at < end:
            if d[at] == 0x0E:
                inner, stop = self._block(at)
                if me is not None:
                    self.entities(inner, stop, me)
                at = stop
                continue
            key, at = self._name(at)
            kind = d[at]
            if kind == 0x08:
                out[key] = struct.unpack_from("<3f", d, at + 1)
                at += 13
            elif kind == 0x06:
                out[key] = struct.unpack_from("<f", d, at + 1)[0]
                at += 5
            elif kind == 0x01:
                out[key] = struct.unpack_from("<i", d, at + 1)[0]
                at += 5
            elif kind == 0x02:
                out[key] = struct.unpack_from("<q", d, at + 1)[0]
                at += 9
            elif kind == 0x09:
                out[key] = struct.unpack_from("<4f", d, at + 1)
                at += 17
            elif kind == 0x0B:
                out[key] = d[at + 1]
                at += 2
            elif kind == 0x0C:
                length = self._u16(at + 1)
                out[key] = d[at + 3 : at + 3 + length].decode("utf-8", "replace")
                at += 3 + length
            elif kind == 0x05:
                out[key] = self.world.guids[self._u16(at + 1)]
                at += 3
            elif kind == 0x0E:
                inner, stop = self._block(at)
                try:
                    out[key] = self._objects(inner, stop)
                except (EnfusionError, struct.error, IndexError):
                    out[key] = None  # a list of plain values or of a kind not read here: its block is skipped whole
                at = stop
            elif kind == 0x0D:
                out[key], at = self._object(at)
            else:
                self.world.unread[key] = self.world.unread.get(key, 0) + 1
                break
        return out


def read_race_world(data: bytes):
    reader = _RaceWorld(data)
    reader.entities(reader.start, len(data))
    return reader.world


@dataclass
class Stage:
    id: str
    path: str
    parent: str | None  # the map's world id (`Cain`), when the database names it
    race: str = ""
    name: str = ""
    description: str = ""
    line: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    gates: list[dict] = field(default_factory=list)
    medals: list[dict] = field(default_factory=list)

    @property
    def length(self) -> float:
        return float(np.linalg.norm(np.diff(self.line[:, [0, 2]], axis=0), axis=1).sum()) if len(self.line) > 1 else 0.0


_STAGE = re.compile(r"^worlds/(Rally_[^/]+)\.ent$", re.I)


def stage_files(fs) -> list[tuple[str, str]]:
    """(stage id, world file) of every rally stage world, not the bases the stages build on nor test worlds."""
    out = []
    for path in sorted(fs.names.values()):
        m = _STAGE.match(path)
        if m and not re.search(r"_Base$|Test", m.group(1), re.I):
            out.append((m.group(1), path))
    return out


def _place(local: np.ndarray, frames: list[tuple]) -> np.ndarray:
    """Points from an entity's own frame to the world, through the frames of the entity and its parents."""
    p = np.asarray(local, dtype=np.float64).reshape(-1, 3)
    for coords, angles in frames:
        p = p @ rotation(angles) + np.asarray(coords, dtype=np.float64)
    return p


def _parent(world, guids: dict[str, str]) -> str:
    for e in world.entities:
        if e.cls == "SubScene" and isinstance(e.props.get("Parent"), str):
            return guids.get(e.props["Parent"], "")
    return ""


def map_of(fs, world, guids: dict[str, str]) -> str | None:
    """The map a stage lies on (`Cain`): up the chain of worlds it is a sub-scene of, to one in a map's folder."""
    path = _parent(world, guids)
    for _ in range(6):
        m = re.match(r"worlds/(.+)/[^/]+\.ent$", path, re.I)
        if m:
            return m.group(1).replace("/", "_")
        if not path:
            return None
        try:
            path = _parent(read_race_world(fs.read(path)), guids)
        except (FileNotFoundError, EnfusionError, struct.error, IndexError):
            return None
    return None


def read_stage(fs, sid: str, path: str, guids: dict[str, str], strings: dict[str, str]) -> Stage | None:
    """The stage's race, line, gates and medal times; None when the world holds no race on a line."""
    world = read_race_world(fs.read(path))
    stage = Stage(sid, path, map_of(fs, world, guids))
    races = [(i, e) for i, e in enumerate(world.entities) if e.cls == "SCR_RaceEntity"]
    if not races:
        return None
    index, race = races[0]

    def frames(i: int | None) -> list[tuple]:
        out = []
        while i is not None:
            ent = world.entities[i]
            out.append((ent.props.get("coords", (0.0, 0.0, 0.0)), ent.props.get("angles", (0.0, 0.0, 0.0))))
            i = ent.parent
        return out

    spline = race.parent
    if spline is None or not isinstance(world.entities[spline].props.get("Points"), list):
        return None
    points = [p.get("Position") for p in world.entities[spline].props["Points"] if isinstance(p, dict)]
    points = [p for p in points if p is not None]
    if len(points) < 2:
        return None
    stage.line = _place(np.array(points), frames(spline))
    stage.race = race.name or ""
    stage.name = _text(race.props.get("m_sRaceName", ""), strings) or _pretty(sid)
    stage.description = _text(race.props.get("m_sRaceDescription", ""), strings)
    for i, e in enumerate(world.entities):
        if e.parent != index or not e.cls.startswith("SCR_Race") or not e.cls.endswith("Checkpoint"):
            continue
        kind = {"SCR_RaceStartCheckpoint": "start", "SCR_RaceEndCheckpoint": "finish"}.get(e.cls, "checkpoint")
        at = _place(np.zeros(3), frames(i))[0]
        yaw = float(e.props.get("angles", (0.0, 0.0, 0.0))[1])
        for _coords, angles in frames(index):
            yaw += float(angles[1])
        gate = {"kind": kind, "position": [round(float(v), 3) for v in at], "heading": round(yaw % 360.0, 2)}
        if kind == "checkpoint":
            gate["number"] = int(e.props.get("m_iCheckpointID", 0))
        stage.gates.append(gate)
    order = {"start": -1, "checkpoint": 0, "finish": 1 << 30}
    stage.gates.sort(key=lambda g: (order[g["kind"]] if g["kind"] != "checkpoint" else g["number"]))
    for rec in race.props.get("m_aRaceRecords", []) or []:
        if isinstance(rec, dict) and "m_fFinalTime" in rec:
            medal = re.sub(r"^.*Medal_", "", str(rec.get("m_sWinningText", ""))).lower() or "time"
            stage.medals.append({"medal": medal, "seconds": round(float(rec["m_fFinalTime"]), 3)})
    return stage


def _text(key: str, strings: dict[str, str]) -> str:
    key = str(key or "")
    return strings.get(key.lstrip("#"), "") if key.startswith("#") else key


def _pretty(sid: str) -> str:
    """`Rally_Cain_CoastToCoast` -> `Coast To Coast`."""
    tail = sid.split("_", 2)[-1]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", tail.replace("_", " ")).strip()


def stages(fs, install: Path) -> list[Stage]:
    """Every rally stage of the install with a race on a line."""
    from .enfusionworld import resource_paths
    from .layouts import string_table

    guids = resource_paths(install)
    strings = string_table(fs)
    out = []
    for sid, path in stage_files(fs):
        try:
            st = read_stage(fs, sid, path, guids, strings)
        except (EnfusionError, struct.error, IndexError, KeyError, ValueError):
            continue
        if st is not None:
            out.append(st)
    return out


# --------------------------------------------------------------------------
# The course's glb


def _resample(line: np.ndarray, step: float = 2.0) -> np.ndarray:
    seg = np.linalg.norm(np.diff(line[:, [0, 2]], axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if s[-1] <= 0:
        return line
    t = np.linspace(0.0, s[-1], max(2, int(math.ceil(s[-1] / step)) + 1))
    return np.stack([np.interp(t, s, line[:, k]) for k in range(3)], 1)


def _gate(at: np.ndarray, heading: float, width: float = ROAD_WIDTH + 3.0) -> np.ndarray:
    """A gate across the road: two posts and a bar, as three boxes' corners (24 points)."""
    yaw = math.radians(heading)
    across = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])  # right of a heading that turns +z towards +x
    along = np.array([math.sin(yaw), 0.0, math.cos(yaw)])
    up = np.array([0.0, 1.0, 0.0])
    boxes = []
    for centre, half in (
        (at + across * width / 2 + up * 2.0, (0.25, 2.0, 0.25)),
        (at - across * width / 2 + up * 2.0, (0.25, 2.0, 0.25)),
        (at + up * 4.2, (width / 2 + 0.25, 0.25, 0.25)),
    ):
        for a in (-1, 1):
            for b in (-1, 1):
                for c in (-1, 1):
                    boxes.append(centre + across * a * half[0] + up * b * half[1] + along * c * half[2])
    return np.array(boxes)


_BOX = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7],
                 [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]], dtype=np.int64)


def write_course(stage: Stage, terrain, out: Path, source: str, build: str) -> dict:
    """The stage's glb: corridor ground, road ribbon and gates on the map's terrain. Returns its extras."""
    from heat3d_gamefiles.glb import Part, write_glb

    line = stage.line.copy()
    line[:, 1] = terrain.height_at(line[:, 0], line[:, 2])
    lo = line[:, [0, 2]].min(0) - MARGIN
    hi = line[:, [0, 2]].max(0) + MARGIN
    width, depth = terrain.size
    lo = np.maximum(lo, 0.0)
    hi = np.minimum(hi, (width, depth))
    xs = np.arange(lo[0], hi[0] + GROUND_SPACING / 2, GROUND_SPACING)
    zs = np.arange(lo[1], hi[1] + GROUND_SPACING / 2, GROUND_SPACING)
    gx, gz = np.meshgrid(xs, zs)
    grid = np.stack([gx, terrain.height_at(gx, gz), gz], -1).astype(np.float32)
    rows, cols = gx.shape
    index = np.arange(rows * cols).reshape(rows, cols)
    a, b, c, d = index[:-1, :-1], index[:-1, 1:], index[1:, :-1], index[1:, 1:]
    ground = np.concatenate([np.stack([a, c, b], -1).reshape(-1, 3), np.stack([b, c, d], -1).reshape(-1, 3)])
    positions = [grid.reshape(-1, 3)]
    parts = [Part(f"ground:{stage.id}", ground, colour=(0.45, 0.47, 0.36))]
    offset = len(positions[0])

    road = _resample(line)
    tangent = np.gradient(road[:, [0, 2]], axis=0)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-9)
    side = np.stack([tangent[:, 1], np.zeros(len(road)), -tangent[:, 0]], 1) * (ROAD_WIDTH / 2)
    left, right = road - side, road + side
    for edge in (left, right):
        edge[:, 1] = terrain.height_at(edge[:, 0], edge[:, 2]) + 0.15
    ribbon = np.empty((2 * len(road), 3), dtype=np.float32)
    ribbon[0::2], ribbon[1::2] = left, right
    n = len(road)
    i = np.arange(n - 1) * 2
    faces = np.concatenate([np.stack([i, i + 1, i + 2], 1), np.stack([i + 1, i + 3, i + 2], 1)])
    # Wound so the face normal points up (+y), as the ground's.
    up = np.cross(ribbon[faces[0, 1]] - ribbon[faces[0, 0]], ribbon[faces[0, 2]] - ribbon[faces[0, 0]])[1]
    if up < 0:
        faces = faces[:, [0, 2, 1]]
    positions.append(ribbon)
    parts.append(Part(f"road:{stage.id}", faces + offset, colour=(0.62, 0.55, 0.42)))
    offset += len(ribbon)

    colours = {"start": (0.20, 0.75, 0.30), "checkpoint": (0.95, 0.80, 0.20), "finish": (0.85, 0.20, 0.20)}
    for kind in ("checkpoint", "start", "finish"):
        gates = [g for g in stage.gates if g["kind"] == kind]
        if not gates:
            continue
        corners, faces = [], []
        for j, g in enumerate(gates):
            p = np.array(g["position"], dtype=np.float64)
            p[1] = float(terrain.height_at(p[0], p[2]))
            corners.append(_gate(p, g["heading"]))
            faces += [_BOX + offset + 24 * j + 8 * k for k in range(3)]
        allc = np.concatenate(corners).astype(np.float32)
        positions.append(allc)
        parts.append(Part(f"structure:{kind}", np.concatenate(faces), colour=colours[kind]))
        offset += len(allc)

    extras = {
        "source": source, "gameBuild": build, "course_format": COURSE_FORMAT, "game": "arma-reforger",
        "course": stage.id, "name": stage.name, "description": stage.description, "level": stage.parent,
        "length_m": round(stage.length, 1), "medals": stage.medals,
        "gates": stage.gates, "line": [[round(float(v), 2) for v in p] for p in line],
        "frame": {"x": "east", "y": "up", "z": "north", "units": "m", "origin": "the map's south-west corner"},
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    write_glb(out, np.concatenate(positions), parts=parts, extras=extras)
    return extras


# --------------------------------------------------------------------------
# Command line: `courses`


def courses_folder(levels: Path) -> Path:
    return Path(levels) / "courses"


def sources_of(fs, stage: Stage) -> list[Path]:
    """What a course is made from, cheaply: the resource database of the addons holding the stage and its map."""
    from .enfusionworld import find_world

    files = [stage.path]
    if stage.parent:
        try:
            files.append(find_world(fs, stage.parent)[1])
        except LookupError:
            pass
    out: list[Path] = []
    for f in files:
        entry = fs.files.get(f.lower())
        if entry is None:
            continue
        rdb = Path(entry.archive).parent / "resourceDatabase.rdb"
        p = rdb if rdb.is_file() else Path(entry.archive)
        if p not in out:
            out.append(p)
    return out


def export(install: Path, fs, stage: Stage, levels: Path, terrains: dict | None = None, log=print) -> Path:
    from . import __version__
    from .enfusionworld import find_world, read_terrain
    from .levels import PROG, game_build

    if not stage.parent:
        raise LookupError(f"{stage.id}: the map it lies on is not in the resource database")
    terrains = terrains if terrains is not None else {}
    if stage.parent not in terrains:
        terrains[stage.parent] = read_terrain(fs, find_world(fs, stage.parent)[1])
    out = courses_folder(levels) / f"{stage.id}.glb"
    x = write_course(stage, terrains[stage.parent], out, f"{PROG} {__version__}", game_build(install))
    medals = ", ".join(f"{m['medal']} {m['seconds']:.0f} s" for m in stage.medals)
    log(f"{stage.id} -> {out}: {x['name']} on {stage.parent}, {x['length_m'] / 1000:.1f} km, "
        f"{len(stage.gates)} gates, medals {medals}")
    return out


def cmd_courses(args) -> int:
    import json

    from .levels import _open, levels_folder

    install, fs = _open(args)
    if install is None:
        return 2
    levels = levels_folder(args, install)
    found = stages(fs, install)
    if args.ids:
        wanted = {i.lower() for i in args.ids}
        found = [s for s in found if s.id.lower() in wanted]
        if not found:
            print("no such rally stage; `courses --list` lists them", file=sys.stderr)
            return 2
    if args.list or args.json:
        rows = [{"id": s.id, "name": s.name, "level": s.parent, "length_m": round(s.length, 1),
                 "gates": len(s.gates), "extracted": (courses_folder(levels) / f"{s.id}.glb").is_file()} for s in found]
        if args.json:
            print(json.dumps({"courses": rows}, indent=1))
        else:
            for r in rows:
                print(f"  {'extracted' if r['extracted'] else 'new':<10} {r['id']:<32} {r['name']:<20} on {r['level']}, "
                      f"{r['length_m'] / 1000:.1f} km, {r['gates']} gates")
        return 0
    terrains: dict = {}
    from .track import kit_record_content

    failed = 0
    for st in found:
        if (courses_folder(levels) / f"{st.id}.glb").is_file() and not args.force:
            print(f"{st.id}: already extracted (--force writes it again)")
            continue
        try:
            out = export(install, fs, st, levels, terrains)
        except (LookupError, EnfusionError, ValueError) as exc:
            failed += 1
            print(f"{st.id}: not extracted: {exc}", file=sys.stderr)
            continue
        kit_record_content(install, st.id, st.name, sources_of(fs, st), [out], levels)
    return 1 if failed else 0


def add_verbs(sub) -> None:
    p = sub.add_parser("courses", help="the rally stages as race courses: <levels>/arma-reforger/courses/<Stage>.glb")
    p.add_argument("ids", nargs="*", help="only these stages (as --list names them)")
    p.add_argument("--install", type=Path, default=None, help="the game's folder, if not in a Steam library")
    p.add_argument("--levels", default=None, help="the levels folder (default $HEAT3D_LEVELS/arma-reforger)")
    p.add_argument("--list", action="store_true", help="list the stages and whether each is extracted; write nothing")
    p.add_argument("--json", action="store_true", help="the list as JSON")
    p.add_argument("--force", action="store_true", help="write stages already extracted again")
    p.set_defaults(run=cmd_courses)
