"""
The extractors manager's record of what is extracted (`<levels>/arma-reforger/.heat3d-extract.json`,
app/manifest.py), kept in step with this tool's own `manifest.json`.

The standalone app records a map when it extracts one. Maps written by `heat3d-reforger-maps world`, `all` or
`extract` before there was such a record are known only to `manifest.json`; without a record the app would call
them `outdated` and offer to write them again. Here:

* `kit_record` adds the app's record after this tool wrote a map itself;
* `adopt` says, for a map the app has no record of, what this tool's own manifest knows: made by which version,
  and whether it is still current for the install (the same world files, the current level format) or changed;
* `track` writes the app's record for every map `manifest.json` knows (the `track` verb): current ones as current,
  ones a game update changed since as `changed`. It writes only that record, never a level.
"""

from __future__ import annotations

from pathlib import Path

SPEC_ID = "heat3d-reforger"
#: A source fingerprint no file has: an entry carrying it reads as `changed` to the app.
BEFORE = "unknown: extracted before this record existed"


def _version(extractor: str) -> str:
    """`heat3d-reforger-maps 0.4.0` -> `0.4.0`."""
    return (extractor or "").split()[-1] if extractor else ""


def map_source(w: dict):
    from .app.spec import MapSource

    return MapSource(w["id"], w["name"], [Path(s["path"]) for s in w["sources"]], note=w["world"])


def kit_record(install: Path, fs, world: str, files: list[Path], folder: Path) -> None:
    """The app's record of one map this tool just wrote. Never fails the export it follows."""
    try:
        from . import __version__
        from .app.manifest import Manifest
        from .levels import game_build, worlds

        w = next((x for x in worlds(fs) if x["world"].lower() == world.lower()), None)
        if w is None:
            return
        man = Manifest(folder, SPEC_ID)
        man.record(install, map_source(w), files, __version__, game_build(install), folder.parent)
        man.save()
    except Exception:  # noqa: BLE001 - the level is written; the record is a convenience
        pass


def own_states(fs, folder: Path) -> tuple[list[dict], dict[str, dict]]:
    """The install's worlds and this tool's own status rows by map id (`state`, `extractor`)."""
    from .levels import LEVEL_FORMAT, worlds
    from .manifest import status

    every = worlds(fs)
    return every, {r["id"]: r for r in status(folder, every, LEVEL_FORMAT)}


def adopt(root: Path, m, out: Path) -> tuple[str, str] | None:
    """For a map the app has no record of: (version that made it, "current" | "changed"), or None."""
    from .enfusion import FileSystem

    _every, rows = own_states(FileSystem.of_install(root), Path(out))
    row = rows.get(m.id)
    if not row or not row.get("extractor") or row["state"] not in ("current", "changed"):
        return None
    return _version(row["extractor"]), row["state"]


def track(install: Path, fs, folder: Path, log=print) -> dict[str, str]:
    """The app's record for every map `manifest.json` knows and the app does not: what each became."""
    from .app.manifest import Manifest
    from .manifest import load

    own = load(folder)["levels"]
    man = Manifest(folder, SPEC_ID)
    every, rows = own_states(fs, folder)
    done: dict[str, str] = {}
    for w in every:
        row, entry = rows.get(w["id"]), own.get(w["id"])
        if w["id"] in man.entries or not row or not entry or row["state"] not in ("current", "changed"):
            continue
        files = [folder / f for f in entry.get("files", [])]
        man.record(install, map_source(w), files, _version(entry.get("extractor", "")), entry.get("gameBuild"),
                   folder.parent)
        if row["state"] == "changed":
            for src in man.entries[w["id"]]["sources"].values():
                src.update(size=-1, mtime_ns=-1, sha256=BEFORE)
        done[w["id"]] = row["state"]
        log(f"  {row['state']:<9} {w['id']}")
    if done:
        man.save()
    return done


def kit_record_content(install: Path, cid: str, title: str, sources: list[Path], files: list[Path],
                       folder: Path) -> None:
    """The app's record of one content entry this tool just wrote (key `content:<id>`). Never fails the export."""
    try:
        from . import __version__
        from .app.manifest import Manifest
        from .app.spec import MapSource
        from .levels import game_build

        man = Manifest(folder, SPEC_ID)
        man.record(install, MapSource(f"content:{cid}", title, list(sources)), files, __version__,
                   game_build(install), folder.parent)
        man.save()
    except Exception:  # noqa: BLE001 - the output is written; the record is a convenience
        pass
