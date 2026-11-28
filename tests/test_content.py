"""The content hooks (catalogue, model pack, item ids), the wider catalogue and the app's record of maps, on made-up
archives (no game files)."""

from __future__ import annotations

from pathlib import Path

from heat3d_ext_reforger import cli, levels, manifest, standalone_spec as spec
from heat3d_ext_reforger.app.manifest import Manifest, game_status
from heat3d_ext_reforger.enfusion import FileSystem
from heat3d_ext_reforger.gear import build
from heat3d_ext_reforger.track import adopt, track

from .test_enfusion import GUIDS, pak, rdb, terrain_files, world_bytes

FACTION = b'GenericEntity {\n "faction affiliation" "USSR"\n}\n'
PREFABS = {
    "Prefabs/Vehicles/Wheeled/UAZ469/UAZ469.et": FACTION,
    "Prefabs/Vehicles/Wheeled/UAZ469/UAZ469_base.et": FACTION,
    "Prefabs/Weapons/Rifles/AK74/Rifle_AK74.et": FACTION,
    "Prefabs/Weapons/Flares/Flare_RSP30_red.et": b"{}",
    "Prefabs/Weapons/Explosives/Mine_PMN4/Mine_PMN4.et": b"{}",
    "Prefabs/Weapons/Explosives/Mine_PMN4/Mine_PMN4_EffectModuleEntity.et": b"{}",
    "Prefabs/Weapons/Magazines/Magazine_545x39_AK_30rnd_Last5Tracer.et": b"{}",
    "Prefabs/Weapons/Magazines/Magazine_545x39_AK_30rnd_base.et": b"{}",
    "Prefabs/Weapons/Ammo/Ammo_545x39_7N6.et": b"{}",
    "Prefabs/Weapons/Attachments/Optics/Optic_PSO1/Optic_PSO1.et": b"{}",
    "Prefabs/Items/Equipment/Radios/Radio_R148.et": FACTION,
    "Prefabs/Items/Equipment/Backpacks/Backpack_Veshmeshok.et": b"{}",
    "Prefabs/Items/Equipment/Binoculars/Binoculars_B8.et": b"{}",
    "Prefabs/Items/Equipment/Tripods/DeployablePreview_Tripod_6T5_PKM.et": b"{}",
    "Prefabs/Items/Medicine/FieldDressing_01/FieldDressing_USSR_01.et": b"{}",
    "Prefabs/Items/Core/Item_Base.et": b"{}",
    "Prefabs/Characters/HeadGear/Helmet_SSh68_01/Helmet_SSh68_01.et": b"{}",
    "Prefabs/Characters/HeadGear/Hat_FlatCap_01/Hat_FlatCap_01.et": b"{}",
    "Prefabs/Characters/Vests/Vest_SovietHarness/Vest_SovietHarness_01.et": b"{}",
    "Prefabs/Characters/Uniforms/Jacket_M88/Jacket_M88.et": b"{}",
    "Prefabs/Characters/Factions/OPFOR/USSR_Army/Character_USSR_Rifleman.et": FACTION,
    "Prefabs/Characters/Factions/OPFOR/USSR_Army/Character_USSR_Base.et": FACTION,
    "Prefabs/Characters/Factions/CIV/Character_CIV_Farmer.et": b"{}",
    "Prefabs/Characters/Factions/CIV/Generic/Character_CIV_Farmer.et": b"{}",
}


def _install(tmp_path: Path, extra: bytes = b"") -> Path:
    files = terrain_files()
    files["worlds/Isle/Isle.ent"] = world_bytes()
    files.update(PREFABS)
    files["Prefabs/Weapons/Ammo/Ammo_545x39_7N6.et"] = b"{}" + extra
    addon = tmp_path / "addons" / "data"
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "data.pak").write_bytes(pak(files))
    (addon / "resourceDatabase.rdb").write_bytes(rdb({"Prefabs/House.et": GUIDS[0]}) + extra)
    (tmp_path / "addons" / "rally").mkdir(exist_ok=True)
    (tmp_path / "addons" / "rally" / "RallyDLC.gproj").write_text("GameProject {}")
    return tmp_path


def test_the_catalogue_lists_items_clothing_and_soldiers(tmp_path):
    items = {(i["kind"], i["id"]): i for i in build(FileSystem.of_install(_install(tmp_path)))}
    kinds = {k for k, _ in items}
    assert {"vehicle", "weapon", "magazine", "ammo", "attachment", "equipment", "backpack", "helmet", "headgear",
            "vest", "uniform", "man"} <= kinds
    assert items[("vehicle", "UAZ469")]["key"] == "UAZ-469" and ("vehicle", "UAZ469_base") not in items
    assert items[("weapon", "Flare_RSP30_red")]["class"] == "flare"
    assert ("weapon", "Mine_PMN4") in items and ("weapon", "Mine_PMN4_EffectModuleEntity") not in items
    assert ("magazine", "Magazine_545x39_AK_30rnd_base") not in items
    assert items[("attachment", "Optic_PSO1")]["class"] == "optic"
    radio = items[("equipment", "Radio_R148")]
    assert radio["class"] == "radio" and radio["nation"] == "USSR"
    assert items[("equipment", "Binoculars_B8")]["class"] == "binocular"
    assert items[("equipment", "FieldDressing_USSR_01")]["class"] == "medical"
    assert items[("backpack", "Backpack_Veshmeshok")]["class"] == "backpack"
    assert not any("Preview" in i or i == "Item_Base" for _, i in items)
    assert items[("helmet", "Helmet_SSh68_01")]["class"] == "helmet"
    assert items[("headgear", "Hat_FlatCap_01")]["class"] == "headgear"
    man = items[("man", "Character_USSR_Rifleman")]
    assert man["side"] == "east" and man["faction"] == "USSR_Army" and ("man", "Character_USSR_Base") not in items
    # a soldier only in a faction's folder; one prefab name once
    assert ("man", "Character_CIV_Farmer") not in items or items[("man", "Character_CIV_Farmer")]["class"] == "civilian"


def test_contents_and_item_ids(tmp_path):
    root = _install(tmp_path)
    contents = {c.id: c for c in spec._contents(root)}
    assert set(contents) == {"catalog", "models"} and contents["catalog"].kind == "catalog"
    assert [p.name for p in contents["models"].sources] == ["resourceDatabase.rdb", "RallyDLC.gproj"]
    ids = spec._catalog_items(root)
    assert ids["vehicle"] == ["UAZ469"] and "Radio_R148" in ids["equipment"] and "Ammo_545x39_7N6" in ids["ammo"]
    g = spec.SPEC.games[0]
    assert g.contents is spec._contents and g.catalog_items is spec._catalog_items and g.adopt is spec._adopt
    out = tmp_path / "levels" / "arma-reforger"
    files = spec._extract_content(root, contents["catalog"], out, print)
    assert files == [out / "catalog.json"] and b'"equipment"' in files[0].read_bytes()


def test_track_and_adopt(tmp_path):
    root = _install(tmp_path / "game")
    folder = tmp_path / "levels" / "arma-reforger"
    fs = FileSystem.of_install(root)
    w = levels.worlds(fs)[0]
    folder.mkdir(parents=True)
    (folder / f"{w['id']}.glb").write_bytes(b"glTF")
    manifest.record(folder, levels.GAME, levels.PROG, "0.4.0", levels.LEVEL_FORMAT, w["id"], build="1",
                    sources=w["sources"], files=[folder / f"{w['id']}.glb"])
    m = spec.MapSource(w["id"], w["name"], [Path(s["path"]) for s in w["sources"]])
    assert adopt(root, m, folder) == ("0.4.0", "current")
    assert track(root, fs, folder, log=lambda s: None) == {w["id"]: "current"}
    assert Manifest(folder, "heat3d-reforger").entries[w["id"]]["extractor_version"] == "0.4.0"
    assert track(root, fs, folder, log=lambda s: None) == {}
    # an update moves the world's files in the archive: changed, for this tool and for the app
    (folder / ".heat3d-extract.json").unlink()
    files = terrain_files()
    files["worlds/Isle/Isle.ent"] = world_bytes() + b"\0"
    files.update(PREFABS)
    (root / "addons" / "data" / "data.pak").write_bytes(pak(files))
    fs = FileSystem.of_install(root)
    assert adopt(root, m, folder) == ("0.4.0", "changed")
    assert track(root, fs, folder, log=lambda s: None) == {w["id"]: "changed"}
    g = spec.SPEC.games[0]
    g2 = spec._game_spec(key=g.key, label=g.label, find=lambda given: root, subdir=g.subdir,
                         maps=lambda game: [m], existing_outputs=g.existing_outputs)
    st = game_status(g2, root, folder.parent, "heat3d-reforger")
    assert [(s["id"], s["state"]) for s in st["maps"]] == [(w["id"], "changed")]


def test_track_verb(tmp_path, capsys):
    root = _install(tmp_path / "game")
    folder = tmp_path / "levels" / "arma-reforger"
    assert cli.main(["track", "--install", str(root), "--levels", str(folder)]) == 0
    assert "nothing to record" in capsys.readouterr().out


def test_existing_outputs_by_kind(tmp_path):
    out = tmp_path / "levels" / "arma-reforger"
    src = {k: spec._content_source(i, i, [], k) for i, k in (("catalog", "catalog"), ("models", "models"),
                                                              ("Rally_X_Y", "course"))}
    assert spec._existing(out, src["catalog"]) == [out / "catalog.json"]
    assert spec._existing(out, src["models"]) == [tmp_path / "levels" / "model-packs" / "arma-reforger" / "model-pack.json"]
    assert spec._existing(out, src["course"]) == [out / "courses" / "Rally_X_Y.glb"]
    assert spec._existing(out, spec.MapSource("Eden", "Everon", [])) == [out / "Eden.glb"]
