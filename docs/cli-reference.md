---
title: Command reference
nav_order: 90
---

# Command reference

Generated from the code by `tools/gen_docs_reference.py`: do not edit by hand.
The other pages explain each command step by step.

## `heat3d-reforger-maps`

```text
usage: heat3d-reforger-maps [-h] [--version]
                            {worlds,enfusion-worlds,world,enfusion-world,catalog,models,status,all,extract,track,layouts,courses,identify} ...

Arma Reforger worlds (Enfusion) from your own install into 3DHeat levels.

positional arguments:
  {worlds,enfusion-worlds,world,enfusion-world,catalog,models,status,all,extract,track,layouts,courses,identify}
    worlds (enfusion-worlds)
                        list the worlds of an installed Arma Reforger
    world (enfusion-world)
                        export an Arma Reforger world: terrain, its colour, the sea,
                        the placed models
    catalog             every vehicle, weapon, item, piece of clothing and soldier
                        prefab of your install -> catalog.json
    models              every catalogued vehicle's, soldier's and civilian's model ->
                        a local model pack for the viewer
    status              every map: new, changed, outdated, missing, current or removed
    all                 every map status does not call current: level, layouts,
                        manifest entry
    extract             maps by state or id, for the extractors manager
    track               record maps extracted before the extractors manager kept a
                        record (writes no level)
    layouts             a world's places, bases, relays and spawns as
                        <World>.layouts.json
    courses             the rally stages as race courses: <levels>/arma-
                        reforger/courses/<Stage>.glb
    identify            say whether a file is an Enfusion archive, terrain, world file
                        or texture

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit

What you point it at is subject to the game's own licence; the levels it writes are
for your own use.
```

## `worlds`

```text
usage: heat3d-reforger-maps worlds [-h] [--install INSTALL]

options:
  -h, --help         show this help message and exit
  --install INSTALL  the game's folder, if not in a Steam library
```

## `world`

```text
usage: heat3d-reforger-maps world [-h] [-o OUT] [--install INSTALL]
                                  [--ground-spacing METRES] [--texture-size PIXELS]
                                  [--no-structures] [--trees | --no-trees]
                                  [--trees-as {plants,models}] [--boxes]
                                  [--area X0 Z0 X1 Z1]
                                  world

positional arguments:
  world                 the world's name as `enfusion-worlds` lists it

options:
  -h, --help            show this help message and exit
  -o, --out OUT         the .glb (default: <world>.glb, in $HEAT3D_LEVELS/<game> when
                        that is set)
  --install INSTALL     the game's folder, if not in a Steam library
  --ground-spacing METRES
                        terrain vertex spacing in the file (default 2, the terrain's
                        own)
  --texture-size PIXELS
                        the ground colour image's larger side (default 4096; 0 for
                        none)
  --no-structures       leave out the placed models
  --trees, --no-trees   place trees and other vegetation (the default; --no-trees
                        leaves them out, as before 0.12.0)
  --trees-as {plants,models}
                        plants (default): each tree model once in all its levels of
                        detail, every tree an instance; models: one node per tree at a
                        budgeted level, as --trees did before 0.12.0
  --boxes               placed models as their boxes, untextured
  --area X0 Z0 X1 Z1    only this rectangle of the world, metres (a sample)
```

## `identify`

```text
usage: heat3d-reforger-maps identify [-h] path

positional arguments:
  path

options:
  -h, --help  show this help message and exit
```

## Output

### `.glb` parts

`ground:<world>` (the terrain, with its colour map), `water:<world>` (the sea, at height zero) and `structure:<model>` (one node per placed model, sharing its model's mesh, in the game's materials; trees and vegetation apart, as instanced `plants:<model>` kinds in every level of detail, unless `--no-trees` or `--trees-as models`; with `--boxes`, or for a model that does not read, a box in `structure:<world>`), where `<world>` is the last part of the world's name as `worlds` prints it.

`asset.generator`: `heat3d-reforger-maps`; with `--boxes`, `heat3d_gamefiles` (the glTF writer of 3DHeat GameFiles). `asset.extras.format`: the level format (3 since 0.9.0, textured models).

`enfusion-worlds` and `enfusion-world` are the same verbs as `worlds` and `world`, under the names 3DHeat GameFiles gave them.
