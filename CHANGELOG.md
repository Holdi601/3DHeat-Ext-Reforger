# Changelog

## 0.12.1

- **Trees and plants look like the game's.** They have their own pictures with cut-out leaves; before, the leaves
  were solid cards. Extract your maps again to get this.
- **Textures keep their colours.** Some came out too dark.
- **Looking for new maps no longer slows the PC down.** Big game files are read again only when the game was
  updated.
- **Coming from 0.12.0 or older:** updating inside the old program does not work on Windows. Close it, click the
  file that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from
  there. Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat
  app, it updates its tools for you.

### Details

- The instanced trees and plants are drawn in their textures: each level of detail one primitive per material, with
  TEXCOORD_0 and the material's base colour image (leaf cards `alphaMode` MASK at their cutoff), the images shared with
  the placed models' (until now each corner carried its material's mean colour, so leaf cards showed as solid cards).
  Level format 5: levels written before are listed as `outdated`.
- An extract that writes an empty or broken .glb (or any other empty file) is no longer recorded as
  installed: the map fails with "<file>: empty or broken glTF, not installed", and the status shows such a
  file already in the levels folder as `changed`, so the program offers to extract it again.
- Resized material maps and model pack pictures keep their colour where alpha is 0 or low: each channel is
  resized on its own (Pillow weights an RGBA picture's colour by its alpha, which darkened colour maps that
  keep roughness there).
- A check for new maps reads a game's item lists and hashes its big archives again only when the game or the tool changed,
  and no longer holds the PC up while it runs.

## 0.12.0

- `world` places trees and other vegetation by default, as instanced kinds (glTF `EXT_mesh_gpu_instancing`): each
  model once in every level of detail it has, `plants:<model>`, every tree one instance, with the game's own switch
  points turned into `extras.lodDistances`. The viewer draws them in its plants pass, the finest level everywhere at
  **Level detail: Full**. They are kept apart from the placed models' triangle budget, so buildings keep their detail.
  `--no-trees` leaves them out and `--trees-as models` draws them as `--trees` did before.

## 0.11.0

- `models` writes the soldiers of the US Army, the Soviet Army and FIA by role, and the civilians, beside the vehicles
  (`models --soldiers`: only them): the body with one of the game's heads, the uniform, vest, pack, pouches and headgear
  their prefab lists, and the weapon with its magazine, optic and bipod in the hands, posed by the game's own idle
  with the weapon raised (civilians: standing), three levels of detail and a `rig`, so the viewer makes them walk,
  crouch, lie and aim. Look-alikes (a suppressed rifle only) share one file.
- Readers: `anm.py` (the animations), the skin weights and submesh names of `xob.py`.
- A layered material with one layer and no mask (every uniform) is drawn with that layer's map, not in one colour.

## 0.10.1

- The app's `extract` takes map ids in any case (`arland` is `Arland`) and says when an id names no map or content
  instead of only "nothing to extract"; a map recorded under another case is the same map, not a missing one.
  Outputs unchanged (no new extract needed).
- `tools/probe_level_heights.py <Level.glb>`: checks that a level's placed models stand on its ground (fails when
  more than 2 % float over 3 m above it, as Arland's rocks and decals did before 0.10.0).

## 0.10.0

- Normal and metal/roughness maps (glTF `normalTexture`, `metallicRoughnessTexture`, `occlusionTexture`) from the
  game's materials: the `NMO` map's red and green are the normal (green flipped: the game stores it pointing down),
  its blue metalness and its alpha occlusion; a `BCR` map's alpha is roughness, times `RoughnessScale`, metalness
  times `MetalnessScale`, `NormalPower` the normal's scale. Layered paint (`MatPBRMulti`): the global `NMO` map's
  normal, and each layer's roughness (`BCR_n` alpha x `Roughness_n`) and metalness (`NMO_n` blue x `Metalness_n`)
  laid by the same mask as its colour; its occlusion stays baked in the colour. Detail normals are left out.
- `models` (unit format 3): the maps on the finest level only, at most 512 px, about 2 MB a vehicle (JPEG q 90);
  the two coarser levels reference none.
- `world` (level format 4): textured materials carry their maps, at most 256 px, identical images once, about
  50 MB per map; `all` and `extract --outdated` redo the maps.
- The app's `status` calls maps and the model pack written before 0.10.0 outdated (its output version was still
  0.4.0), so the normal extract writes them again in level format 4 and unit format 3.
- `world`: placed models stand at their true height. A prefab writes its flags as two hex words
  (`Flags 0x80403 0`), which were not read, and a height counts from the ground only with flag bit 19 (bit 51 clear):
  about 5,800 of Arland's rocks, embankments, runway decals and props floated at twice their height (dark clusters
  over the woods and the airfield); now 98 % stand within 3 m of the ground.

## 0.9.0

- `models`: vehicles in their own textures. Each part has one primitive per game material, with its UVs (`TEXCOORD_0`)
  and a base-colour image of at most 1,024 px (JPEG, PNG only where the alpha cuts something out), shared by every
  level of detail. The layered vehicle paint (base, camouflage and wear layers by the model's mask) is baked into one
  image; prefab material overrides are followed. Nets, foliage and decals are cut out (`MASK`), glass is see-through
  (`BLEND`, extras `kind: glass`), light portals and rivet/wear decals are left out. Every primitive carries its
  colour as `COLOR_0` (the image's mean), for viewers without textures. About 3 MB of images a vehicle at most (the
  largest images halve until they fit; materials with the same image share one). Unit file format 2; the root
  node's extras give `imageBytes`.
- `world`: placed models drawn as themselves, in their materials and textures (images at most 512 px, one per
  material, shared across the map), one mesh per model shared by every place it stands. A map keeps its placed models
  to about 12 million triangles: each model's level of detail is chosen by size (buildings, small objects,
  vegetation), the budgets halve together until they fit, and on the largest maps the smallest models are left out
  after that. `--boxes` gives the old untextured boxes, `--area X0 Z0 X1 Z1` one rectangle of the world (a sample).
  Level format 3: `all` and `extract --outdated` redo the maps.
- Textures: `.edds` reads the mip level a size needs, and the plain RGBA, BGRA and R8 formats besides BCn.
- Models: the level-of-detail count is read as one byte (some models did not read before), and models without
  nodes read (they carry one more record before their first level).

## 0.8.1

- `models`: a light far level. The far level is now the coarsest of the game's levels with 600 to 8,000 triangles
  over the whole vehicle (it was the game's third level, 7,600 to 62,000), on a level where the vehicle's own model
  still has at least 600 (past that the body is a token shape and the count is mostly attachments at their last
  level); where the game has none, the lightest level over it is simplified part by part to about 8,000 (never under
  600), every part and joint kept. The full and coarse levels stay the game's own, whole.

## 0.8.0

- `models`: each vehicle as the game draws it. The full level is every model's finest level of detail whole (it was
  simplified to about 14,000 triangles), the coarse one their next level, the far one the first level after that
  with at least 600 triangles; a level is simplified only where the game's models have none. A part over 65,000
  vertices is split in chunks (`hull.2`, `hull.3` ...; a turret's or gun's chunks keep its joint), as the viewer packs
  a part's positions in 16 bits. The index records the levels used (`levels`) and any simplified one (`simplified`).
- `models`: nothing visible left out any more - interiors, decals, glass, seats, cockpit panels, commanders'
  cupolas, antennas, pedals and steering wheels are drawn, a door gun's or pintle mount's weapon too. Left out are
  only the water-culling helper surfaces, crew, items, magazines and ammunition, the supply cargo (the game shows it
  only while the vehicle carries supplies) and the shadow, sound, light and virtual-arsenal helpers. A commander's
  cupola no longer stands in for the turret, a steering wheel is no running gear.
- `models`: a helicopter's main rotor (`rotor`) and tail rotor (`rotor.2`) spin about their shafts (extras `axis`,
  pivot at the hub).

## 0.7.0

- The window and command line from the shared 3DHeat app: content beside maps (state per catalogue, model pack and
  course, and the item ids new in the install), `extract --content`, and `check-new` - the unattended check the
  3DHeat app runs every few hours while the game is not running, extracting only what is new without replacing
  anything; a tray notice when there is something new.
- What's new: the rally stages as race courses. `courses` (and the extractors manager, as content of its own)
  writes every rally stage of your install - seven with the Rally DLC: Airport Run and Lighthouse Race on Arland,
  Coast to Coast, Gift of Coal and Mineraly Descent on Kolguyev, Southern Serpentines and Northern Forest on Everon -
  as `courses/<Stage>.glb`: the ground round the stage from its map, the stage's line as a road, gates at the start,
  each checkpoint and the finish, with the stage's name, length, checkpoints and medal times. It lies on the map's
  level exactly. The world reader also reads the lists of objects an entity's properties hold (spline points, race
  records).
- The catalogue also lists magazines and belts, cartridges, weapon attachments (optics, muzzle devices,
  underbarrel launchers, bayonets ...), equipment (binoculars, compasses, maps, radios, watches, flashlights,
  detonators, medical kits and supplies, mine flags, sandbags, barbed wire, tripods, tents, jerrycans), backpacks,
  headgear and helmets, vests, uniforms, gloves, boots, eyewear and the soldiers and civilians of each faction, and
  flares; a mine's effect prefab is no longer listed as a weapon.
- The extractors manager notices new content: the catalogue, the vehicle model pack and every rally stage are
  content of their own, and it compares the catalogue's item ids with the install's.
- Maps extracted from the command line are recorded for the extractors manager too; `track` records maps extracted
  before that (current ones as current, ones a game update changed as changed), so the window no longer calls them
  "made by an older version". It writes only that record.
- Place names in layouts again: the game's string table now continues long texts over several lines, which left the
  whole table unread (every place without its name).
- Maps and content extracted before the extract record (`.heat3d-extract.json`) existed are judged by
  the tool's own record (the kit's `adopt` hook): current ones are recorded with the version that made
  them, changed ones are offered again; without an answer, outputs newer than their game files count as
  current (`"untracked": true` in `status --json`). A game file rewritten within the same second as its
  record is compared by its content.
- `plugin.json`: the manifest 3DHeat's Games page reads to know what this tool does, which games it is
  for and how to call it. The release archive carries it and the tool's icon (`icon-64.png`) beside the
  program.

## 0.6.0

- Its own icon: the 3DHeat cube with a text badge for its game (letters in 3DHeat's colours), as the
  program, window, taskbar and docs icon.
- A new window: the 3DHeat look in dark and light (follows the system, switchable), the logo and
  icon, sharp at any display scaling. Four steps: find the game (each requirement with its fix),
  choose (maps ticked when there is something to do, filters, search; jobs with their fields
  inline), work (progress, time left, cancel), done (open in 3DHeat, open the output folder, and
  for a failure what went wrong and what to do, copy details, report a problem).
- No console window on Windows: the program is a window program. From a terminal it still prints
  as before; `heat3d-reforger-cli.cmd` beside it waits for it in a terminal and passes its exit code.
- The update offer in the same look: Update now / Later / Skip this version, and "Update
  automatically" from the dialog.
- CI draws every page and dialog of the window (on Linux under a virtual display) and checks the
  Windows build is a window program.

## 0.5.0

- A standalone program for Windows and Linux (no Python needed), built by CI with a `SHA256SUMS` file. Without
  arguments it opens a window: what is found and what is missing (install, disk space), the levels folder, the
  maps as new / changed by a game update / extracted by an older version / up to date, and extraction of the
  picked ones one at a time into `<levels>/arma-reforger/` (the level and its layouts), and updates.
- Each map it extracts is also recorded in `<levels>/arma-reforger/.heat3d-extract.json` (extractor version, game
  build, size and SHA-256 of the archives its files are in), which its `status --json` and
  `extract --new` / `--changed` / `--outdated` / `<map>...` / `--progress-json` read; `manifest.json` and the
  tool's own `status`, `all` and `extract` stay as they were.
- Updates ask first (update now / later / skip this version) unless automatic updates were chosen
  (`--auto-update`, the window's checkbox, or `HEAT3D_AUTO_UPDATE=1`).
- The install is also found in every Steam library Steam's own settings list on Windows.

## 0.4.0

- `status [--json]`: every map of the install (Everon `Eden`, Arland, Kolguyev `Cain`, and any newer one) as `new`,
  `changed` (an update changed the world's files), `outdated` (written by an older level format), `current` or no
  longer installed, against `<levels>/arma-reforger/manifest.json`. Editor, test and showcase worlds only with
  `--all-worlds`. `--json` answers in the shape the 3DHeat extractors manager reads.
- `all` and `extract [ids] [--new] [--changed] [--outdated] [--progress-json]`: the maps not yet current, each as
  `<World>.glb` and `<World>.layouts.json`, recorded in the manifest (id, game build, the world's fingerprints,
  extractor and level-format version, files). Maps over 8 km at 4 m ground spacing, the rest at 2 m.
- `layouts <world>`: the map's named places (towns by size, airports, military bases, hills, bays, lakes, named by
  their English map labels) and one layout per scenario world built on it (Conflict, Game Master, combat ops,
  capture and hold): military bases, airbases, radio relays, supply caches, capture areas and spawn points with
  their faction.
- Installs are also found in the Linux, Flatpak and Snap Steam libraries (Proton).

## 0.3.2

- `models`: thin posts and masts up to 5 cm about their axis (was 3 cm) are found by their shape as aerials too,
  drawn and left out of the vehicle's size: the LAV-25 is 2.71 m tall in the pack, not 3.02 m.

## 0.3.1

- `models`: radio antennas, whips and masts no longer make vehicles look taller than they are. They are found by
  name (a node or material called antenna, aerial or whip) or by shape (a thin, long, mostly upright piece, with the
  small bits along it, reaching above everything else) and written as their own part `aerial` (on a turret they
  stay with the turret). The size in the pack (`box`, `length`, `width`, `height`) leaves them out.
- `models`: only running gear is `gear`. Steering wheels, dials, spare tyres and the adjusting wheels of a gun sight
  were taken for wheels; a helicopter with a pilot's sight had a stray `gear` part.
- The size in the pack is measured on the full-detail model.

## 0.3.0

- `models`: every catalogued vehicle's model from your own install as a local model pack
  (`<levels>/model-packs/arma-reforger/`), drawn by the 3DHeat viewer in place of its figures. Each vehicle is built
  from its prefab: the body model and what its slots hold (wheels, turret, main rotor, doors, roofs, glass) on their
  nodes, the turret's weapons on its gun node; parts hull, gear, turret (yaw pivot), gun (pitch pivot) and rotor.
  The prefabs' hit zones (engine, fuel tanks, gearbox, battery...) and the hull's armour plates by thickness go under
  `dm`. Variants with the same models share one file.
- A reader for Enfusion models (`.xob`): node tree, levels of detail, triangle meshes with their materials and skin
  bones, and the collision shapes (boxes, convex hulls, capsules, triangle meshes with their game materials).
- `catalog` links each vehicle to its file in the model pack when there is one.

## 0.2.0

- `catalog`: every vehicle and weapon prefab of your install as `catalog.json`: each vehicle's name, class,
  faction (followed up its parent prefabs), model and the real vehicle it stands for; each weapon's class. The
  viewer names Arma Reforger units by it and draws them with another game's local model of the same vehicle.

## 0.1.0

- First version, moved out of 3DHeat GameFiles with its history (GameFiles'
  `enfusion-worlds` and `enfusion-world` now run this tool): an Arma Reforger
  world from your own install as a 3DHeat level - the terrain in its own
  colours, the sea and every placed model as a box. `worlds` and `world` take
  the same options and defaults as in GameFiles, and answer to the GameFiles
  names `enfusion-worlds` and `enfusion-world` too.
- `worlds` says where the game was found; a world that is not there is exit 2,
  with the names there are.
- `identify <file>`: an Enfusion archive, terrain, terrain tile, world file or
  texture described; exit 2 and `not an Arma Reforger file` for anything else.
- Installs with one pip line from the release zip, no Git needed (GameFiles comes from its own release zip); a pip install knows its version and updates itself with pip when a newer release is out.
- README: a quick start for new users.

## Docs

Where each feature is documented
([holdi601.github.io/3DHeat-Ext-Reforger](https://holdi601.github.io/3DHeat-Ext-Reforger/)):

| Feature | Page |
|---|---|
| Installing, GameFiles, a first run | [Before you start](docs/before-you-start.md) |
| Listing worlds and exporting one (`worlds`, `world` and every option), the parts, how each format is read and checked | [Arma Reforger worlds](docs/level-arma-reforger.md) |
| `identify` | [Identifying a file](docs/identify.md) |
| Bohemia Interactive's game, what the tool reads, the format sources, why it is its own project | [Terms and licence](docs/terms.md) |
| Every option and part name, generated | [Command reference](docs/cli-reference.md) |
| Release checklist for the docs | [Maintaining these docs](docs/maintaining.md) |
