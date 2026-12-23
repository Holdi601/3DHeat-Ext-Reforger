"""
The standalone app's description of this tool (app/spec.py): the Arma
Reforger install it reads, its maps (new ones after an update or a DLC are
found by app/manifest.py), and how one map becomes a level with its layouts; its other content (the
catalogue, the vehicle model pack, the rally stages as race courses) and the catalogue's item ids, so new
vehicles, weapons, equipment and courses after an update are noticed.
`python -m heat3d_ext_reforger.standalone_spec` runs the app from a checkout;
the release executables run the same.
"""

from __future__ import annotations

from pathlib import Path

from . import __version__
from .app.spec import Check, GameSpec, MapSource, Spec


def _find(given: str | None) -> Path | None:
    from . import library

    if not library.ensure():
        return None
    from .enfusion import find_install

    return find_install(given)


def _maps(game: Path) -> list[MapSource]:
    """The maps `status` lists (not the editor and test worlds), each with the archives its files are in."""
    from .enfusion import FileSystem
    from .levels import worlds

    fs = FileSystem.of_install(game)
    return [MapSource(w["id"], w["name"], [Path(s["path"]) for s in w["sources"]], note=w["world"])
            for w in worlds(fs) if w["kind"] == "map"]


def _extract(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    code = cli.main(["extract", m.id, "--install", str(game), "--levels", str(out)])
    if code != 0:
        raise RuntimeError(f"heat3d-reforger-maps extract exited {code}")
    return [p for p in (out / f"{m.id}.glb", out / f"{m.id}.layouts.json") if p.is_file()]


def _build(game: Path) -> str | None:
    from .levels import game_build

    b = game_build(game)
    return None if b == "unknown" else b


# ------------------------------------------------------------------ content (catalogue, model pack)

CONTENT = {"catalog": ("catalog", "Vehicles, weapons, equipment and soldiers"), "models": ("models", "Vehicle and soldier models")}


def _content_source(cid: str, title: str, sources: list[Path], kind: str) -> MapSource:
    """A MapSource of another kind than a map (the kit's `kind` field; set by hand on a kit that predates it)."""
    try:
        return MapSource(cid, title, sources, kind=kind)  # type: ignore[call-arg]
    except TypeError:
        m = MapSource(cid, title, sources)
        m.kind = kind  # type: ignore[attr-defined]
        return m


def _databases(game: Path) -> list[Path]:
    """What the catalogue and the model pack are read from, cheaply: each addon's resource database (it lists every
    file of the addon's archives and changes with them), the addon's project file where it has none."""
    addons = game / "addons"
    out = []
    for folder in sorted((p for p in addons.iterdir() if p.is_dir()), key=lambda p: p.name.lower()) if addons.is_dir() else []:
        rdb = folder / "resourceDatabase.rdb"
        if rdb.is_file():
            out.append(rdb)
        else:
            out += sorted(folder.glob("*.gproj"))
    return out


def _contents(game: Path) -> list[MapSource]:
    """The catalogue, the model pack and every rally stage (a race course on a map) of the install."""
    sources = _databases(game)
    if not sources:
        return []
    out = [_content_source(cid, title, sources, kind) for cid, (kind, title) in CONTENT.items()]
    from .course import sources_of, stages
    from .enfusion import FileSystem
    from .levels import MAP_NAMES

    fs = FileSystem.of_install(game)
    for st in stages(fs, game):
        where = MAP_NAMES.get((st.parent or "").lower(), st.parent or "")
        out.append(_content_source(st.id, f"{st.name} (rally stage, {where})", sources_of(fs, st), "course"))
    return out


def _extract_content(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    if m.id == "catalog":
        target = Path(out) / "catalog.json"
        code = cli.main(["catalog", "--game", str(game), "-o", str(target)])
        if code != 0:
            raise RuntimeError(f"heat3d-reforger-maps catalog exited {code}")
        return [target]
    if m.id == "models":
        levels = Path(out).parent
        code = cli.main(["models", "--game", str(game), "--out", str(levels)])
        if code != 0:
            raise RuntimeError(f"heat3d-reforger-maps models exited {code}")
        index = levels / "model-packs" / "arma-reforger" / "model-pack.json"
        return [index] if index.is_file() else []
    from .course import export, stages
    from .enfusion import FileSystem

    fs = FileSystem.of_install(game)
    stage = next((st for st in stages(fs, game) if st.id == m.id), None)
    if stage is not None:
        return [export(game, fs, stage, Path(out), log=log)]
    raise KeyError(f"no such content: {m.id}")


def _catalog_items(game: Path) -> dict[str, list[str]]:
    """Every catalogue id of the install by its kind (vehicle, weapon, magazine, ammo, equipment, vest ...)."""
    from .enfusion import FileSystem
    from .gear import build

    out: dict[str, list[str]] = {}
    for item in build(FileSystem.of_install(game)):
        out.setdefault(item["kind"], []).append(item["id"])
    return {k: sorted(v) for k, v in sorted(out.items())}


def _existing(out: Path, m: MapSource) -> list[Path]:
    """What an entry extracted before the app kept a record left: a map's glb, the catalogue, the pack's index, a
    course's glb."""
    kind = getattr(m, "kind", "map")
    if kind == "catalog":
        return [Path(out) / "catalog.json"]
    if kind == "models":
        return [Path(out).parent / "model-packs" / "arma-reforger" / "model-pack.json"]
    if kind == "course":
        return [Path(out) / "courses" / f"{m.id}.glb"]
    return [Path(out) / f"{m.id}.glb"]


def _adopt(game: Path, m: MapSource, out: Path):
    from .track import adopt

    return adopt(game, m, out)


def _game_spec(**hooks) -> GameSpec:
    """The game, with the content hooks set whether or not this copy of the kit declares them yet."""
    known = {k: v for k, v in hooks.items() if k in GameSpec.__dataclass_fields__}
    g = GameSpec(**known)
    for k, v in hooks.items():
        if k not in known:
            setattr(g, k, v)
    return g


def _checks(found: dict, levels: Path) -> list[Check]:
    from . import library

    ok = library.ensure()
    return [Check("gamefiles", "3DHeat GameFiles (the library the readers build on)", ok,
                  "found" if ok else library.MISSING)]


SPEC = Spec(
    id="heat3d-reforger",
    name="3DHeat Reforger",
    repo="Holdi601/3DHeat-Ext-Reforger",
    version=__version__,
    tools={"heat3d-reforger-maps": "heat3d_ext_reforger.cli:main"},
    default_tool="heat3d-reforger-maps",
    description="Arma Reforger maps as 3D levels, the game's catalogue and its vehicles' models for the 3DHeat viewer",
    module="heat3d_ext_reforger.standalone_spec",
    games=[_game_spec(
        key="arma-reforger", label="Arma Reforger", find=_find, subdir="arma-reforger", build=_build,
        maps=_maps, extract=_extract,
        existing_outputs=_existing,
        output_version="0.12.1",  # 0.10.0: level format 4, unit format 3; 0.12.1: level format 5 (textured trees)
        content_output_versions={"models": "0.11.0"},  # 0.11.0: the soldiers
        platforms=("windows-x64", "linux-x64"),
        contents=_contents, extract_content=_extract_content, catalog_items=_catalog_items, adopt=_adopt,
    )],
    checks=_checks,
    min_free_gb=5.0,
    notice="Not affiliated with or endorsed by Bohemia Interactive.",
)

if __name__ == "__main__":
    from . import update
    from .app.entry import main

    raise SystemExit(main(SPEC, apply_source=update.apply))
