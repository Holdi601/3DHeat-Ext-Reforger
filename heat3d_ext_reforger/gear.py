"""
Arma Reforger's catalogue: every vehicle and weapon prefab of your own install, as `catalog.json`.

Vehicles are the prefabs under `Prefabs/Vehicles/<kind>/<model>/` (not their parts, lights, debris or probes):
each with its model folder, kind (wheeled, tracked, helicopter, boat), the faction its `faction affiliation` names
(followed up the chain of parent prefabs), the model (`.xob`) it is drawn with, and the real vehicle it stands for.
Weapons are the prefabs under `Prefabs/Weapons/` that are weapons (rifles, machine guns, handguns, launchers,
grenades, mortars, heavy and aircraft weapons, explosives and mines, flares), with their class.
Also, each by its folder (`class`), with the faction it belongs to where the prefab says:

* magazines and belts (`kind` `magazine`, `Prefabs/Weapons/Magazines/`) and cartridges (`ammo`, `.../Ammo/`);
* weapon attachments (`attachment`): optics, muzzle devices, underbarrel launchers, handguards, bayonets, mounts,
  stocks and camouflage;
* equipment (`equipment`, `Prefabs/Items/`): binoculars, compasses, maps, radios, watches, flashlights, canteens,
  detonators, medical kits and supplies, mine flags, sandbags and barbed wire, tripods, tents, jerrycans; backpacks
  are `backpack`;
* clothing (`helmet`, `headgear`, `vest`, `uniform`, `gloves`, `boots`, `eyewear`, `Prefabs/Characters/`);
* soldiers and civilians (`man`, `Prefabs/Characters/Factions/<side>/<faction>/`), with their side and faction.

Everything is plain text in the game's archives.
"""

from __future__ import annotations

import re
from pathlib import Path

from .enfusion import EnfusionError, FileSystem

#: Real vehicles by their model folder.
REAL = {
    "brdm2": ("BRDM-2", "ground", "car"), "btr70": ("BTR-70", "ground", "apc"), "lav25": ("LAV-25", "ground", "ifv"),
    "m151a2": ("M151A2", "ground", "car"), "m923a1": ("M923A1", "ground", "truck"), "m998": ("M998 HMMWV", "ground", "car"),
    "mi8mt": ("Mi-8MT", "air", "heli-transport"), "uh1h": ("UH-1H", "air", "heli-transport"),
    "s105": ("Škoda 105", "ground", "car"), "s1203": ("Škoda 1203", "ground", "car"), "t601": ("Trabant 601", "ground", "car"),
    "uaz452": ("UAZ-452", "ground", "car"), "uaz469": ("UAZ-469", "ground", "car"), "ural4320": ("Ural-4320", "ground", "truck"),
    "v2101": ("VAZ-2101", "ground", "car"), "z7211": ("Zetor 7211", "ground", "car"), "bmp1": ("BMP-1", "ground", "ifv"),
    "t72": ("T-72", "ground", "mbt"), "m113": ("M113", "ground", "apc"), "m1025": ("M1025 HMMWV", "ground", "car"),
}
KIND_DOMAIN = {"wheeled": "ground", "tracked": "ground", "helicopters": "air", "planes": "air", "boats": "sea"}
WEAPON_CLASS = {"rifles": "rifle", "machineguns": "lmg", "handguns": "pistol", "launchers": "launcher",
                "grenades": "grenade", "mortars": "mortar", "heavyweapons": "heavy", "aircraftweapons": "aircraft",
                "cannons": "cannon", "explosives": "explosive", "flares": "flare"}
SKIP_DIRS = re.compile(r"/(VehParts|Lights|Dst|Dbr|Probes|Core|Generic|Conflict_Variants|Attachments)/", re.I)
_PARENT = re.compile(r'^\s*\w+\s*:\s*"(?:\{[0-9A-F]+\})?([^"]+)"', re.M)
_FACTION = re.compile(r'"faction affiliation"\s+"([^"]+)"')
_MODEL = re.compile(r'Object\s+"(?:\{[0-9A-F]+\})?([^"]+\.xob)"')


def _follow(fs: FileSystem, path: str, rx: re.Pattern, depth: int = 0) -> str:
    try:
        text = fs.read(path).decode("utf-8", "replace")
    except (FileNotFoundError, EnfusionError, KeyError):
        return ""
    m = rx.search(text)
    if m:
        return m.group(1)
    parent = _PARENT.search(text)
    if parent and depth < 12:
        return _follow(fs, parent.group(1), rx, depth + 1)
    return ""


def build(fs: FileSystem) -> list[dict]:
    items: list[dict] = []
    for path in sorted(fs.find("Prefabs/Vehicles/", ".et")):
        if SKIP_DIRS.search(path) or path.count("/") != 4:
            continue
        _p, _v, kind, folder, file = path.split("/")
        stem = file[:-3]
        if re.search(r"_base$|tutorial|broken", stem, re.I):
            continue
        real = REAL.get(folder.lower())
        key, domain, cls = real if real else (folder, KIND_DOMAIN.get(kind.lower(), "ground"), "vehicle")
        variant = stem[len(folder):].strip("_").replace("_", " ") if stem.lower().startswith(folder.lower()) else stem
        items.append({
            "id": stem, "kind": "vehicle", "name": f"{key} {variant}".strip() if variant else key, "class": cls,
            "domain": domain, "nation": _follow(fs, path, _FACTION), "key": key, "prefab": path,
            "shape": _follow(fs, path, _MODEL),
        })
    for path in sorted(fs.find("Prefabs/Weapons/", ".et")):
        parts = path.split("/")
        cls = WEAPON_CLASS.get(parts[2].lower()) if len(parts) > 3 else None
        if not cls or SKIP_DIRS.search(path) or re.search(r"_base$|base_", parts[-1][:-3], re.I):
            continue
        stem = parts[-1][:-3]
        if _NOT_ITEM.search(stem):
            continue
        name = re.sub(r"^(Rifle|MG|Handgun|Launcher|Grenade|Mortar|Weapon)_", "", stem).replace("_", " ")
        items.append({"id": stem, "kind": "weapon", "name": name, "class": cls, "nation": _follow(fs, path, _FACTION),
                      "key": name, "prefab": path})
    return items + equipment(fs)


#: Prefabs that are no item of their own: bases, parts and effects, previews, opened or test variants.
_NOT_ITEM = re.compile(r"_base$|base_|^base|_basic_base|EffectModule|_open$|Preview|^Test|_test$", re.I)
_NOT_ITEM_DIR = re.compile(r"/(Core|Test|Tests|Preview|dst|Dbr|Dst|Debris|Parts|Campaign|Tutorial|CaptureAndHold)/", re.I)
#: Item folders: (prefix, kind, class by the next folder's name or None for a fixed class, fixed class).
ITEM_FOLDERS = [
    ("Prefabs/Weapons/Magazines/", "magazine", None, "magazine"),
    ("Prefabs/Weapons/Ammo/", "ammo", None, "cartridge"),
    ("Prefabs/Weapons/Attachments/", "attachment", {"optics": "optic", "muzzle": "muzzle", "underbarrel": "underbarrel",
                                                    "handguards": "handguard", "bayonets": "bayonet", "mounts": "mount",
                                                    "stocks": "stock", "camouflage": "camouflage"}, "attachment"),
    ("Prefabs/Items/Equipment/", "equipment", {
        "accessories": "accessory", "backpacks": "backpack", "kits": "kit", "tripods": "tripod", "maps": "map",
        "radios": "radio", "detonators": "detonator", "binoculars": "binocular", "canteens": "canteen",
        "watches": "watch", "mortars": "mortar-part", "tents": "tent", "ballistictable": "ballistic-table",
        "flashlights": "flashlight", "compass": "compass"}, "item"),
    ("Prefabs/Items/Medicine/", "equipment", None, "medical"),
    ("Prefabs/Items/Demining/", "equipment", None, "mine-flag"),
    ("Prefabs/Items/Misc/", "equipment", {"barbedtape": "fortification", "sandbags": "fortification"}, None),
    ("Prefabs/Items/Fuel/", "equipment", None, "jerrycan"),
    ("Prefabs/Characters/HeadGear/", "headgear", None, "headgear"),
    ("Prefabs/Characters/Vests/", "vest", None, "vest"),
    ("Prefabs/Characters/Uniforms/", "uniform", None, "uniform"),
    ("Prefabs/Characters/Handwear/", "gloves", None, "gloves"),
    ("Prefabs/Characters/Footwear/", "boots", None, "boots"),
    ("Prefabs/Characters/Eyewear/", "eyewear", None, "eyewear"),
]
SIDES = {"blufor": "west", "opfor": "east", "indfor": "guer", "civ": "civ"}


def _name(stem: str) -> str:
    return re.sub(r"^(Character|Magazine|Box|Ammo|Helmet|Hat|Vest|Jacket|Shirt|Pants)_", "", stem).replace("_", " ")


def equipment(fs: FileSystem) -> list[dict]:
    """Magazines, ammunition, attachments, equipment, clothing and soldiers, each prefab once (the first folder wins)."""
    items: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for prefix, kind, by_folder, fixed in ITEM_FOLDERS:
        for path in sorted(fs.find(prefix, ".et")):
            if not path.startswith(prefix) or _NOT_ITEM_DIR.search(path):
                continue
            stem = path.rsplit("/", 1)[-1][:-3]
            if _NOT_ITEM.search(stem):
                continue
            rest = path[len(prefix):].split("/")
            cls = fixed
            if by_folder is not None and len(rest) > 1:
                cls = by_folder.get(rest[0].lower(), fixed)
            if cls is None:
                continue
            k = kind
            if kind == "headgear" and stem.lower().startswith("helmet"):
                k = cls = "helmet"
            if cls == "backpack":
                k = "backpack"
            if (k, stem.lower()) in seen:
                continue
            seen.add((k, stem.lower()))
            item = {"id": stem, "kind": k, "name": _name(stem), "class": cls, "key": _name(stem), "prefab": path}
            nation = _follow(fs, path, _FACTION)
            if nation:
                item["nation"] = nation
            items.append(item)
    prefix = "Prefabs/Characters/Factions/"
    for path in sorted(fs.find(prefix, ".et")):
        rest = path[len(prefix):].split("/")
        stem = rest[-1][:-3]
        if not path.startswith(prefix) or len(rest) < 3 or _NOT_ITEM_DIR.search(path) or _NOT_ITEM.search(stem):
            continue
        if re.search(r"BaseLoadout|_Base", stem, re.I) or ("man", stem.lower()) in seen:
            continue
        seen.add(("man", stem.lower()))
        items.append({"id": stem, "kind": "man", "name": _name(stem), "class": "soldier" if rest[0].lower() != "civ" else "civilian",
                      "key": _name(stem), "side": SIDES.get(rest[0].lower(), ""), "faction": rest[1],
                      "nation": _follow(fs, path, _FACTION) or rest[1], "prefab": path})
    return items


def game_build(install: Path) -> str:
    import time

    exe = next((p for p in (install / "ArmaReforgerSteam.exe", install / "ArmaReforger.exe") if p.is_file()), None)
    return time.strftime("%Y-%m-%d", time.gmtime(exe.stat().st_mtime)) if exe else "unknown"


def cmd_models(args) -> int:
    """Every catalogued vehicle, soldier and civilian as a local model pack: `<levels>/model-packs/arma-reforger/`."""
    import hashlib
    import os
    import time

    from . import __version__
    from .enfusion import find_install
    from .modelpack import Pack, pick_levels
    from .prefab import Chain
    from .vehicles import Builder, geometry_key, merged_parts, rotor_axes, size_points

    install = find_install(args.game)
    if install is None:
        print("no Arma Reforger install found: give it with --game <folder>", flush=True)
        return 2
    lv = args.out or os.environ.get("HEAT3D_LEVELS")
    if not lv:
        print("no output folder: pass --out <levels folder> or set HEAT3D_LEVELS", flush=True)
        return 2
    fs = FileSystem.of_install(install)
    t0 = time.monotonic()
    catalogue = build(fs)
    items = [it for it in catalogue if it["kind"] == "vehicle" and not getattr(args, "soldiers", False)]
    if args.only:
        items = [it for it in items if any(o.lower() in it["id"].lower() for o in args.only)]
    pack = Pack(Path(lv) / "model-packs" / "arma-reforger", "arma-reforger", game_build(install),
                f"heat3d-reforger-maps {__version__}")
    builder = Builder(fs)
    print(f"arma-reforger: {len(items)} vehicles", flush=True)
    shared: dict[str, str] = {}
    done = same = failed = 0
    for it in items:
        chain = Chain(fs, it["prefab"])
        fp = hashlib.sha256("\n".join(chain.texts).encode()).hexdigest()[:20]
        if not args.force and pack.fresh(it["id"], fp):
            same += 1
            continue
        try:
            b = builder.build(it["prefab"])
            key = geometry_key(b)
            if key in shared and shared[key] in pack.index["units"]:
                owner = pack.index["units"][shared[key]]
                owner["aliases"] = sorted(set(owner.get("aliases", [])) | {it["id"]})
                pack.index["units"].pop(it["id"], None)
                same += 1
                continue
            pivots = {k: [round(float(x), 4) for x in v] for k, v in b.pivots.items() if not k.startswith("_")}
            # The game's own levels: full = every model's finest whole, coarse = their next, far = the first after
            # that within 600 to 8,000 triangles, on a real level of the body (`pick_levels`, on the models' own counts).
            count = builder.level_count(b)
            main = [builder.level_triangles(b.models[0], k) for k in range(builder.levels(b.models[0]))]
            chosen = pick_levels([builder.level_triangles_of(b, k) for k in range(count)], main)
            levels = [merged_parts(builder.build(it["prefab"], k)) for k in chosen[1:]]
            e = pack.add(it["id"], merged_parts(b), it["domain"], it["class"], key=it["key"], pivots=pivots,
                         dm=b.dm, fingerprint=fp, size_points=size_points(b), levels=levels, axes=rotor_axes(b),
                         sources=chosen, mats=builder.mats,
                         extra={"name": it["name"], "nation": it.get("nation", ""), "prefab": it["prefab"]})
            shared[key] = it["id"]
            done += 1
            print(f"  {it['id']}: {e['parts']} {e['tris']} tris, dm {e['dm']}, "
                  f"{e['length']} x {e['width']} x {e['height']} m", flush=True)
        except Exception as exc:  # noqa: BLE001 - one vehicle never stops the rest
            failed += 1
            print(f"  {it['id']}: FAILED {exc}", flush=True)
    for u in list(pack.index["units"]):
        e = pack.index["units"][u]
        e["aliases"] = sorted(a for a in e.get("aliases", []) if a != u)
    from .soldiers import write

    written, unchanged, missed = write(fs, pack, catalogue, builder.mats, args.only, args.force)
    done, same, failed = done + written, same + unchanged, failed + missed
    pack.save()
    print(f"arma-reforger: {done} written, {same} unchanged or shared, {failed} failed; {pack.bytes / 1e6:.1f} MB; "
          f"{time.monotonic() - t0:.0f} s -> {pack.index_path}")
    return 1 if failed and not done else 0


def cmd_catalog(args) -> int:
    import json
    import os
    import time

    from . import __version__
    from .enfusion import find_install

    install = find_install(args.game)
    if install is None:
        print("no Arma Reforger install found: give it with --game <folder>", flush=True)
        return 2
    fs = FileSystem.of_install(install)
    lv = os.environ.get("HEAT3D_LEVELS")
    out = Path(args.out) if args.out else (Path(lv) / "arma-reforger" / "catalog.json" if lv else Path("catalog.json"))
    t0 = time.monotonic()
    items = build(fs)
    pack = out.parent.parent / "model-packs" / "arma-reforger" / "model-pack.json"
    if pack.is_file():
        units = json.loads(pack.read_text(encoding="utf-8")).get("units", {})
        files = {a: e["file"] for u, e in units.items() for a in [u, *e.get("aliases", [])]}
        for it in items:
            if it["id"] in files:
                it["model"] = f"model-packs/arma-reforger/{files[it['id']]}"
    build_id = game_build(install)
    doc = {"format": "3dheat-catalog", "version": 1, "game": "arma-reforger", "gameBuild": build_id,
           "source": f"heat3d-reforger-maps {__version__}", "items": sorted(items, key=lambda i: (i["kind"], i["id"]))}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.part")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    kinds: dict[str, int] = {}
    for it in items:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    print(f"{len(items)} items {kinds} in {time.monotonic() - t0:.0f} s -> {out}")
    return 0


def add_verbs(sub) -> None:
    p = sub.add_parser("catalog", help="every vehicle, weapon, item, piece of clothing and soldier prefab of your "
                                       "install -> catalog.json")
    p.add_argument("-o", "--out", help="the .json to write (default <HEAT3D_LEVELS>/arma-reforger/catalog.json)")
    p.add_argument("--game", help="the Arma Reforger folder")
    p.set_defaults(run=cmd_catalog)
    p = sub.add_parser("models", help="every catalogued vehicle's, soldier's and civilian's model -> a local model "
                                      "pack for the viewer")
    p.add_argument("-o", "--out", help="the levels folder (default HEAT3D_LEVELS); the pack goes to "
                                       "<out>/model-packs/arma-reforger/")
    p.add_argument("--game", help="the Arma Reforger folder")
    p.add_argument("--only", nargs="*", help="only vehicles and soldiers whose name contains one of these")
    p.add_argument("--soldiers", action="store_true", help="only the soldiers and civilians, no vehicles")
    p.add_argument("--force", action="store_true", help="write every model again, even unchanged ones")
    p.set_defaults(run=cmd_models)
