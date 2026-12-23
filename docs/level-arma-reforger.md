---
title: Arma Reforger worlds
nav_order: 2
---

# Arma Reforger worlds: `worlds` and `world`

**What is it?** A whole Arma Reforger world as one 3D file. **Why?** So heat
from the game has the ground and the buildings under it. (*Enfusion* is the
engine Arma Reforger is made with; a *world* is what the game calls a map.)

Exports a whole Enfusion world of the installed Arma Reforger: the terrain in
the colours of its own supertexture tiles, the sea, and every placed model as
itself, in its own textures, in the game's own metres. `worlds` and `world` also answer to the
names 3DHeat GameFiles gave them, `enfusion-worlds` and `enfusion-world`, with
the same options.

![The steps of an enfusion-world export](assets/img/enfusion-steps.svg)

## Step by step

1. **List the worlds** that have a terrain. The first line says where the game
   was found:

   ```
   heat3d-reforger-maps worlds
   heat3d-reforger-maps worlds --install "D:\Games\Arma Reforger"
   ```

2. **Export one**, by its folder name under `worlds/` as listed:

   ```
   heat3d-reforger-maps world <world> -o world.glb
   ```

3. **Variations:**

   ```
   heat3d-reforger-maps world <world> --no-trees            # no vegetation (lighter)
   heat3d-reforger-maps world <world> --area 2950 2650 3350 3050   # one rectangle, a small sample
   heat3d-reforger-maps world <world> --boxes               # placed models as untextured boxes
   heat3d-reforger-maps world <world> --texture-size 0      # flat colour, small file
   heat3d-reforger-maps world <world> --ground-spacing 4 --no-structures
   ```

4. **Open `world.glb`** in the 3DHeat viewer's Background / level panel ([loading a level](https://holdi601.github.io/3DHeat/levels.html)).

## Options

| Option | Default | Meaning |
|---|---|---|
| `<world>` | required | a world as `worlds` prints it |
| `-o`, `--out FILE` | `<world>.glb` (in `$HEAT3D_LEVELS/<game>/` when that is set) | the file to write |
| `--install FOLDER` | the Steam library that holds the game (`steamapps\common\Arma Reforger`) | the game's folder: the one with `addons` in it |
| `--ground-spacing METRES` | 2 (the terrain's own) | the terrain's vertex spacing in the file |
| `--texture-size PIXELS` | 4096 | the ground colour image's larger side; 0 for flat colour |
| `--no-structures` | | leave the placed models out |
| `--trees`, `--no-trees` | on | place trees and other vegetation, or leave them out |
| `--trees-as {plants,models}` | plants | `plants`: instanced, every level of detail (see below); `models`: one node per tree at a budgeted level, textured, as `--trees` did before 0.12.0 |
| `--boxes` | off | the placed models as their boxes, untextured (as before 0.9.0) |
| `--area X0 Z0 X1 Z1` | whole world | only this rectangle, in metres: ground, colour, sea and the models in it |

## Example output

`worlds`:

```text
Arma Reforger at D:\Games\Steam\steamapps\common\Arma Reforger: <n> worlds with a terrain
  <world>                                  worlds/<world>/.../<world>.terr
  ...
```

`world`, after a line per step (`<world>: reading ...`):

```text
<world> -> world.glb
  ground      <n> triangles, <w> x <h> m; <n> of <n> tile-edge vertices disagree; colour <w> x <h>
  structure   <n> placed from <n> entities {objects, boxes, models, materials, images, imageBytes, triangles}
  water       <n> triangles (the sea)
  left out    <what>: <n>, ...
```

## The parts

`ground:<world>` (the terrain and its colour map), `water:<world>` (the sea, at height zero) and one
`structure:<model>` node per placed model. A model is read once, at one of its own levels of detail (the finest
within a triangle budget: about 6,000 for buildings, 1,200 for smaller objects, 400 for vegetation), and every
place it stands shares that mesh (the node's matrix places, turns and scales it). Its materials are the game's:
one base-colour image each, at most 512 px (JPEG, PNG where its alpha cuts leaves, fences or decals out), glass
see-through, the layered paint of vehicles and props baked into one image, surfaces that take the terrain's own
textures in the ground's mean colour; every primitive carries its colour as `COLOR_0`. Textured materials also carry
the game's normal map (`normalTexture`, from the `NMO` map, green flipped to glTF's +Y up) and a metal/roughness
image (`metallicRoughnessTexture`: roughness from the `BCR` map's alpha, metalness and occlusion from the `NMO`
map; for layered paint each layer's roughness and metalness laid by its mask), at most 256 px, identical images
once, about 50 MB per map at most (since 0.10.0, level format 4). A whole map keeps its placed
models to about 12 million triangles: the budgets halve together until they fit, and on the largest maps the
smallest models are left out after that (the `left out` line says how many and how small). A model that does not
read is drawn as its box (`structure:<world>`). Coordinates are the game's own: x east, y up,
z north, in metres - what an in-game recording reports. The game's frame is
left-handed; *invert world axis* in the viewer shows it unmirrored.

**Trees and other vegetation** (entities of class `Tree` and models under `assets/vegetation/`, at least 1.5 m
across) are drawn apart from that budget, as instanced kinds (glTF `EXT_mesh_gpu_instancing`): each model once,
node `plants:<model path>`, its mesh the model's finest level of detail and `extras.lods` every coarser one, every
tree that stands it one instance (position, turn, size; exact rows `_ROW0`..`_ROW2` where those do not say it). The
viewer draws them in its plants pass, solid, in the shape their distance asks for; **Level detail: Full** draws every
tree at the model's finest level, as in the game close up. Each level carries the share of the screen's height down to
which the game draws it (0.5, 0.15, 0.02, then 0); `extras.lodDistances` turns these into metres for a model of the
placements' typical size in a 1080-pixel view 60 degrees high (a 20 m tree: about 35 m, 115 m and 870 m; a level
whose share is 0 gets twice the distance before it). The shapes are drawn in their materials as the placed models
are, one primitive per material: COLOR_0 (the material's colour), TEXCOORD_0 and the base colour image where the
material has one, leaf cards cut out by their alpha (`alphaMode` MASK at the material's cutoff); each image is
written once, shared by every kind and placed model that draws it (since 0.12.1, level format 5). A tree mirrored by its
placement is a kind of its own (`plants:<model> mirrored`). `--trees-as models` draws the vegetation as before 0.12.0;
`--boxes` leaves it out unless `--trees-as models`.

## How it is read and checked

No Workbench is needed and nothing is encrypted.

| Format | What it is | Checked against |
|---|---|---|
| `.pak` | a data chunk and a directory tree, entries stored or zlib | the tree uses up its chunk exactly; sampled zlib entries inflate to exactly their stated size |
| `.edds` | a DDS header, then per mip level `COPY` or `LZ4 ` chunks | chunked levels decode to exactly their size using exactly their bytes |
| `.terr` / `.ttile` | a header and tiles of 16-bit heights | every shared tile edge agrees exactly |
| supertexture | each tile's ground colour, about a metre a pixel | it matches the sea in the heights; no flip or transpose fits as well |
| `.ent` | names, resource GUIDs, then entities as typed values | a world file parses to its last byte |
| `resourceDatabase.rdb` | GUID to path | nearly every GUID a world uses names a file that exists |

Objects marked as standing at an absolute height sit within centimetres of the
decoded terrain (with the grid transposed they would be metres off). Not drawn:
trees with `--no-trees`, child entities, lakes and rivers,
textures with pre-DX10 headers, decals that only shape the light (rivets, wear).

**Terms:** the tool reads the files of your own install; the output is for your
own use and is not to be shared ([Terms and licence](terms.md)).

## Messages and exit status

| Message | Exit | Means |
|---|---|---|
| `Arma Reforger not found; pass --install <game folder>` | 2 | install the game through Steam, or pass `--install` |
| `no world '<name>'; there are: ...` | 2 | the name is not one `worlds` lists; the line names those there are |
| `needs 3DHeat GameFiles: ...` | 2 | install 3DHeat GameFiles ([Before you start](before-you-start.md)) |
| anything else | 1 | an archive or file could not be read; the line says which |

0 means the world was written; its report starts `<world> -> <file>`.

## Through 3DHeat GameFiles

3DHeat GameFiles' own `enfusion-worlds` and `enfusion-world` run this tool
with the same arguments, so `python -m heat3d_gamefiles enfusion-world <world>`
does the same once both are installed.
