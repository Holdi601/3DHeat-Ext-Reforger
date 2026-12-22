"""
Enfusion materials (`.emat`, text) as one base-colour image and colour each, for model packs and levels.

An `.emat` is a block `Class [: "{GUID}parent.emat"] { Key value ... }`; a material that names a parent inherits
every line it does not set itself (nested blocks such as `MatUVTransform` too). Colours (`Color`, `Color_n`) are
linear RGBA multipliers; `BCR` maps hold the base colour in RGB (roughness in alpha), opacity maps their coverage in
red. What is read, by class:

- `MatPBRBasic` and the classes like it (`...Glass`, emissive, vegetation): `BCRMap` x `Color`, its UV set's
  `GlobalMapsUVTransform` tiling and offset; `OpacityMap` with `AlphaTest` makes it alpha-tested (MASK); a blended
  material (`BlendMode AlphaBlend`, `ZWrite 0`) or a glass class is see-through glass (BLEND); a tree crown's,
  grass's or foliage card's `OpacityMap` always cuts it out.
- `MatPBRMulti` (the layered vehicle paint): baked into one image in its global maps' UV set (`UVSrcGlobalMaps`):
  layer 1 is `Color_1` x the mean of `BCR_1`; each enabled layer 2, 3, 4 lies over it where the global `MaskMap`'s
  red, green and blue are (`MaskRedScale`, `MaskGreenScale`, `MaskBlueScale`), broken up by its own tiled detail
  mask (`Mask_n`, `MaskUVScale_n`, `MaskOffset_n`, `MaskSharpness_n`); the ambient occlusion (`GlobalAOMap`, else
  the global `NMO` map's alpha) darkens the creases a little. Dirt and mud (they depend on the world and weather) are left out.
  Without a mask and with layer 1 alone (every uniform) it is the plain material of that layer's maps.
- `MatPBRDecal`: its `BCRMap` (or plain `Color`) cut out by its `OpacityMap` (MASK); a decal with neither, or
  whose only colour is a shared tiling map (rivets, wear: they shape the surface's light more than its colour), is
  left out.
- `MatTerrainObject` (embankments and the like, drawn in the ground's own textures): `extra` `terrain`, no image;
  a level gives it the ground's colour.
- Light portals, water-culling and shadow helpers are never drawn: `kind` `skip`.

A material whose maps do not read is drawn in its colour alone; nothing is ever drawn black or missing.

Surface maps (`maps`, at most half the base colour's side): the `NMO` map holds the normal's x and y in red and
green (DirectX style, green down: flipped here to glTF's +Y up, checked on the game's maps), metalness in blue and
ambient occlusion in alpha; a `BCR` map's alpha is roughness. So:

- `MatPBRBasic` and its kin: `normal` from `NMOMap` (glTF `normalTexture`, `NormalPower` its scale, 0: none) and
  `mr` (glTF metal/roughness: red the occlusion, green `BCRMap` alpha x `RoughnessScale`, blue `NMOMap` blue x
  `MetalnessScale`), on the base colour's UVs; glass carries none.
- `MatPBRMulti`: `normal` from `GlobalNMOMap`; `mr` green and blue laid by the same mask weights as the colour from
  each layer's roughness (`BCR_n` alpha's mean x `Roughness_n`) and metalness (`NMO_n` blue's mean x
  `Metalness_n`), red full (the global occlusion is in the colour already). Detail normals are left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .enfusion import EnfusionError, read_edds
from .prefab import Block, parse, ref

#: Materials the game never draws as a surface.
SKIP_CLASS = re.compile(r"LightPortal|WaterErase|Shadow|Occlu|Portal|Collision|Invisible", re.I)
SKIP_NAME = re.compile(r"WaterErase|m_PRT_|_PRT_|ShadowOnly|Occluder", re.I)
#: Classes whose opacity map always cuts them out (tree crowns, grass, foliage cards).
CUTOUT_CLASS = re.compile(r"Crown|Foliage|Grass|Leaf|Leaves|Vegetation|Polyplane", re.I)
GLASS = re.compile(r"glass|window|windshield|windscreen", re.I)
LIGHT = re.compile(r"light|lamp|emissive", re.I)
_GUID = re.compile(r"^\{[0-9A-Fa-f]{16}\}")
#: The share of the global ambient occlusion baked into a layered material's image.
AO_STRENGTH = 0.5
#: Colour of a material without anything readable (a neutral mid grey, never black).
FALLBACK = (0.45, 0.45, 0.42, 1.0)


def srgb_to_linear(c):
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, np.float32), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


@dataclass
class Material:
    """A material as drawn: `image` sRGB RGBA uint8 (None: colour only), `colour` sRGB RGBA 0..1 (the image's mean
    times its tint: what a far or untextured draw shows), `mode` OPAQUE / MASK / BLEND, `uv_set` the mesh UV set
    the image is laid on and `uv_scale`/`uv_offset` the tiling applied to it."""

    key: str
    name: str = ""
    kind: str = "opaque"  # opaque, mask, blend, skip
    extra: str = ""  # paint, glass, decal, light (material.extras.kind)
    image: np.ndarray | None = field(default=None, repr=False)
    colour: tuple = FALLBACK
    alpha: float = 1.0
    cutoff: float = 0.5
    double_sided: bool = False
    uv_set: int = 0
    uv_scale: tuple = (1.0, 1.0)
    uv_offset: tuple = (0.0, 0.0)
    note: str = ""
    normal: np.ndarray | None = field(default=None, repr=False)  # glTF normal map RGB uint8 (None: none)
    normal_scale: float = 1.0
    mr: np.ndarray | None = field(default=None, repr=False)  # glTF metal/roughness RGB uint8: R ao, G rough, B metal
    occlusion: bool = False  # the `mr` image's red is ambient occlusion


def _floats(v: list[str], n: int, default) -> tuple:
    try:
        out = tuple(float(x) for x in v[:n])
        return out if len(out) == n else default
    except ValueError:
        return default


class _Emat:
    """An `.emat` with its parents' lines merged in (child first)."""

    def __init__(self, cls: str, props: dict, blocks: dict):
        self.cls = cls
        self.props = props
        self.blocks = blocks

    def s(self, key: str) -> str:
        v = self.props.get(key)
        return ref(v[0]) if v else ""

    def f(self, key: str, default: float) -> float:
        v = self.props.get(key)
        return _floats(v, 1, (default,))[0] if v else default

    def colour(self, key: str, default=(1.0, 1.0, 1.0, 1.0)) -> tuple:
        v = self.props.get(key)
        if not v:
            return default
        c = _floats(v, 4, None) or _floats(v, 3, None)
        if c is None:
            return default
        return tuple(c) + ((1.0,) if len(c) == 3 else ())

    def tiling(self, key: str) -> tuple[tuple, tuple]:
        b = self.blocks.get(key)
        if b is None:
            return (1.0, 1.0), (0.0, 0.0)
        g = lambda k, d: _floats(b.props.get(k, []), 1, (d,))[0] if b.props.get(k) else d  # noqa: E731
        return (g("TilingU", 1.0), g("TilingV", 1.0)), (g("OffsetU", 0.0), g("OffsetV", 0.0))


def _one_layer(e: _Emat) -> _Emat:
    """A layered material with its first layer only, as the plain material it amounts to."""
    of = {"Color": "Color_1", "BCRMap": "BCR_1", "NMOMap": "NMO_1", "UVSrcGlobalMaps": "UVSrc_1",
          "RoughnessScale": "Roughness_1", "MetalnessScale": "Metalness_1"}
    props = {k: v for k, v in e.props.items() if k not in of}
    props.update({k: e.props[v] for k, v in of.items() if v in e.props})
    blocks = {k: v for k, v in e.blocks.items() if k != "GlobalMapsUVTransform"}
    if "UVTransform_1" in blocks:
        blocks["GlobalMapsUVTransform"] = blocks["UVTransform_1"]
    return _Emat(e.cls, props, blocks)


class Materials:
    """Resolves `.emat` paths to `Material`s through a file system, caching materials and decoded maps.

    `largest`: the longest side of an image written (1024 for model packs, 512 for level objects); `maps`: the
    longest side of the normal and metal/roughness images (half `largest` by default, 0: none)."""

    def __init__(self, fs, largest: int = 1024, maps: int | None = None) -> None:
        self.fs = fs
        self.largest = largest
        self.maps = largest // 2 if maps is None else maps
        self._emat: dict[str, _Emat | None] = {}
        self._mat: dict[str, Material] = {}
        self._tex: dict[tuple, np.ndarray | None] = {}
        self.keys: list[str] = []  # material ids: index -> key (stable within a run)
        self._ids: dict[str, int] = {}
        self.failures: dict[str, int] = {}

    # --- ids ---------------------------------------------------------------------------------------------------
    def id(self, path: str, name: str = "") -> int:
        path = _GUID.sub("", ref(path)) if path else ""
        key = (path or f"#{name}").lower()
        if key not in self._ids:
            self._ids[key] = len(self.keys)
            self.keys.append(key)
            self._mat[key] = self._resolve(path, name, key)
        return self._ids[key]

    def by_id(self, i: int) -> Material:
        return self._mat[self.keys[i]]

    def get(self, path: str, name: str = "") -> Material:
        return self.by_id(self.id(path, name))

    # --- reading -----------------------------------------------------------------------------------------------
    def _read_emat(self, path: str, depth: int = 0) -> _Emat | None:
        key = path.lower()
        if key in self._emat:
            return self._emat[key]
        self._emat[key] = None
        try:
            root = parse(self.fs.read(path).decode("utf-8", "replace"))
        except (FileNotFoundError, KeyError, EnfusionError, OSError):
            return None
        top: Block | None = root.blocks[0] if root.blocks else None
        if top is None:
            return None
        props, blocks = dict(top.props), {b.kind: b for b in top.blocks}
        cls = top.kind
        if top.parent and depth < 12:
            above = self._read_emat(top.parent, depth + 1)
            if above is not None:
                props = {**above.props, **props}
                blocks = {**above.blocks, **blocks}
        e = _Emat(cls, props, blocks)
        self._emat[key] = e
        return e

    def texture(self, path: str, largest: int | None = None) -> np.ndarray | None:
        """A map decoded at about `largest` px (RGBA uint8), None when it does not read."""
        largest = largest or self.largest
        key = (path.lower(), largest)
        if key in self._tex:
            return self._tex[key]
        img = None
        if path:
            try:
                img = read_edds(self.fs.read(path), largest)
                if max(img.shape[:2]) > largest:
                    img = _resize(img, largest)
            except (FileNotFoundError, KeyError, EnfusionError, OSError, ValueError) as exc:
                self.failures[type(exc).__name__] = self.failures.get(type(exc).__name__, 0) + 1
                img = None
        if len(self._tex) > 400:  # a bounded cache: maps repeat within a vehicle and a level's model set
            self._tex.pop(next(iter(self._tex)))
        self._tex[key] = img
        return img

    def _resolve(self, path: str, name: str, key: str) -> Material:
        m = Material(key, name or path.rsplit("/", 1)[-1])
        if SKIP_NAME.search(name or "") or SKIP_NAME.search(path):
            m.kind, m.note = "skip", "helper"
            return m
        e = self._read_emat(path) if path else None
        if e is None:
            m.note = "material not read: colour only"
            return m
        if SKIP_CLASS.search(e.cls):
            m.kind, m.note = "skip", e.cls
            return m
        m.double_sided = (e.s("Cull") or "").lower() == "none"
        if "Terrain" in e.cls:  # drawn in the ground's own colours under it: the caller gives it those
            m.extra, m.note = "terrain", e.cls
            return m
        try:
            if e.cls == "MatPBRMulti" or any(k.startswith("BCR_") for k in e.props):
                self._multi(e, m)
            elif "Decal" in e.cls:
                self._decal(e, m)
            else:
                self._basic(e, m)
        except Exception as exc:  # noqa: BLE001 - a material never stops a model: its colour stands in
            self.failures[f"{e.cls}: {type(exc).__name__}"] = self.failures.get(f"{e.cls}: {type(exc).__name__}", 0) + 1
            m.image, m.note = None, f"not baked: {exc}"
        m.colour = _mean_colour(m)
        return m

    @staticmethod
    def _uv_set(e: _Emat, key: str = "UVSrcGlobalMaps") -> int:
        mm = re.search(r"(\d+)", e.s(key) or "")
        return max(0, int(mm.group(1)) - 1) if mm else 0

    def _basic(self, e: _Emat, m: Material) -> None:
        tint = e.colour("Color")
        bcr = self.texture(e.s("BCRMap")) if e.s("BCRMap") else None
        m.uv_set = self._uv_set(e)
        m.uv_scale, m.uv_offset = e.tiling("GlobalMapsUVTransform")
        blended = (e.s("BlendMode") or "").lower() == "alphablend" or e.s("ZWrite") == "0"
        glass = "Glass" in e.cls or (blended and GLASS.search(m.name or ""))
        if bcr is not None:
            rgb = srgb_to_linear(bcr[..., :3] / 255.0) * np.array(tint[:3], np.float32)
            img = np.empty(bcr.shape, np.uint8)
            img[..., :3] = np.round(linear_to_srgb(rgb) * 255)
            img[..., 3] = 255
        else:
            img = None
        if glass:
            m.kind, m.extra = "blend", "glass"
            m.alpha = float(np.clip(e.f("AlphaMul", 0.4) * tint[3], 0.15, 0.6))
            m.double_sided = True
            if img is None:
                m.colour = (*linear_to_srgb(np.array(tint[:3]) * 0.6).tolist(), m.alpha)
            m.image = img
            return
        op = e.s("OpacityMap")
        test = e.f("AlphaTest", 0.0)
        if op and (test > 0 or blended or CUTOUT_CLASS.search(e.cls)):
            a = self.texture(op)
            if a is not None:
                if img is None:
                    img = np.empty(a.shape, np.uint8)
                    img[..., :3] = np.round(linear_to_srgb(np.array(tint[:3])) * 255)
                elif a.shape[:2] != img.shape[:2]:
                    a = _resize(a, max(img.shape[:2]), img.shape[:2])
                img[..., 3] = a[..., 0]
                m.kind, m.cutoff = "mask", float(np.clip(test if test >= 0.1 else 0.5, 0.1, 0.9))
        elif blended:
            m.kind, m.alpha = "blend", float(np.clip(e.f("AlphaMul", 0.5) * tint[3], 0.15, 0.9))
        if LIGHT.search(m.name or "") and "light" not in (m.extra or ""):
            m.extra = "light" if re.search(r"light|lamp", m.name or "", re.I) else m.extra
        m.image = img
        if img is None:
            m.colour = (*linear_to_srgb(np.array(tint[:3])).tolist(), 1.0)
        elif self.maps:
            self._basic_maps(e, m, bcr)

    def _basic_maps(self, e: _Emat, m: Material, bcr: np.ndarray | None) -> None:
        nmo = self.texture(e.s("NMOMap"), self.maps) if e.s("NMOMap") else None
        power = e.f("NormalPower", 1.0)
        if nmo is not None and power > 0:
            m.normal, m.normal_scale = normal_from_nmo(nmo), float(np.clip(power, 0.0, 2.0))
        if nmo is None and bcr is None:
            return
        shape = nmo.shape[:2] if nmo is not None else _resize(bcr, self.maps).shape[:2]
        rs, ms = e.f("RoughnessScale", 1.0), e.f("MetalnessScale", 1.0)
        rough = (_resize(bcr, max(shape), shape)[..., 3].astype(np.float32) / 255 * rs if bcr is not None
                 else np.full(shape, rs, np.float32))
        metal = (nmo[..., 2].astype(np.float32) / 255 * ms if nmo is not None else np.zeros(shape, np.float32))
        ao = nmo[..., 3] if nmo is not None else np.full(shape, 255, np.uint8)
        m.mr = mr_image(ao, rough, metal)
        m.occlusion = nmo is not None

    def _decal(self, e: _Emat, m: Material) -> None:
        bcr_path, op = e.s("BCRMap"), e.s("OpacityMap")
        has_colour = "Color" in e.props
        if not op or (not bcr_path and not has_colour):
            m.kind, m.note = "skip", "decal without colour of its own"
            return
        if "/_shareddata/" in bcr_path.lower() and not has_colour:
            m.kind, m.note = "skip", "surface-detail decal (rivets, wear): a shared tiling map, no colour of its own"
            return
        self._basic(e, m)
        if m.kind != "mask":  # a decal is always cut out, never blended over the surface it lies on
            a = self.texture(op)
            if a is None or m.image is None:
                m.kind, m.note = "skip", "decal map not read"
                return
            if a.shape[:2] != m.image.shape[:2]:
                a = _resize(a, max(m.image.shape[:2]), m.image.shape[:2])
            m.image[..., 3] = a[..., 0]
            m.kind, m.cutoff = "mask", 0.5
        m.extra = "decal"

    def _multi(self, e: _Emat, m: Material) -> None:
        if not e.s("MaskMap") and e.s("BCR_1") and not any(e.f(f"Enabled_{k}", 0.0) >= 0.5 for k in (2, 3, 4)):
            self._basic(_one_layer(e), m)  # clothing: one layer whose map is the whole piece, camouflage and all
            return
        m.extra, m.uv_set = "paint", self._uv_set(e)
        m.uv_scale, m.uv_offset = e.tiling("GlobalMapsUVTransform")
        mask = self.texture(e.s("MaskMap")) if e.s("MaskMap") else None
        size = (mask.shape[0], mask.shape[1]) if mask is not None else (4, 4)

        def layer_colour(k: int) -> np.ndarray:
            c = np.array(e.colour(f"Color_{k}")[:3], np.float32)
            b = self.texture(e.s(f"BCR_{k}"), 64) if e.s(f"BCR_{k}") else None
            if b is not None:
                c = c * srgb_to_linear(b[..., :3] / 255.0).reshape(-1, 3).mean(0)
            return c

        def layer_surface(k: int) -> np.ndarray:
            """(roughness, metalness) of layer k: its maps' means times its factors."""
            b = self.texture(e.s(f"BCR_{k}"), 64) if e.s(f"BCR_{k}") else None
            n = self.texture(e.s(f"NMO_{k}"), 64) if e.s(f"NMO_{k}") else None
            rough = (float(b[..., 3].mean()) / 255 if b is not None else 1.0) * e.f(f"Roughness_{k}", 1.0)
            metal = (float(n[..., 2].mean()) / 255 * e.f(f"Metalness_{k}", 1.0) if n is not None
                     else e.f(f"Metalness_{k}", 0.0))
            return np.array([np.clip(rough, 0.05, 1.0), np.clip(metal, 0.0, 1.0)], np.float32)

        out = np.broadcast_to(layer_colour(1), (*size, 3)).copy()
        surf = np.broadcast_to(layer_surface(1), (*size, 2)).copy() if self.maps else None
        scale = {2: e.f("MaskRedScale", 1.0), 3: e.f("MaskGreenScale", 1.0), 4: e.f("MaskBlueScale", 1.0)}
        for k in (2, 3, 4):
            if e.f(f"Enabled_{k}", 0.0) < 0.5 or mask is None:
                continue
            w = np.clip(mask[..., k - 2].astype(np.float32) / 255.0 * scale[k], 0, 1)
            detail = e.s(f"Mask_{k}")
            if detail:
                d = self._tiled(detail, size, e.tiling(f"UVTransform_{k}")[0], e.f(f"MaskUVScale_{k}", 1.0))
                if d is not None:
                    sharp = max(0.05, e.f(f"MaskSharpness_{k}", 1.0))
                    d = np.clip((d - 0.5 + e.f(f"MaskOffset_{k}", 0.0)) * sharp + 0.5, 0, 1)
                    w = w * d
            out += (layer_colour(k) - out) * w[..., None]
            if surf is not None:
                surf += (layer_surface(k) - surf) * w[..., None]
        ao_map, channel = (e.s("GlobalAOMap"), 0) if e.s("GlobalAOMap") else (e.s("GlobalNMOMap"), 3)
        ao = self.texture(ao_map, max(size)) if ao_map and mask is not None else None
        if ao is not None:
            if ao.shape[:2] != size:
                ao = _resize(ao, max(size), size)
            out *= (1 - AO_STRENGTH * (1 - ao[..., channel].astype(np.float32) / 255.0))[..., None]
        img = np.empty((*size, 4), np.uint8)
        img[..., :3] = np.round(linear_to_srgb(out) * 255)
        img[..., 3] = 255
        if mask is None:  # no global mask: one colour, written as such
            m.image = None
            m.colour = (*linear_to_srgb(out[0, 0]).tolist(), 1.0)
            return
        m.image = img
        if surf is not None:
            nmo = self.texture(e.s("GlobalNMOMap"), self.maps) if e.s("GlobalNMOMap") else None
            power = e.f("NormalPower", 1.0)
            if nmo is not None and power > 0:
                m.normal, m.normal_scale = normal_from_nmo(nmo), float(np.clip(power, 0.0, 2.0))
            small = _resize(np.ascontiguousarray(np.round(surf * 255).astype(np.uint8)[..., [0, 1, 0]]), self.maps)
            m.mr = mr_image(np.full(small.shape[:2], 255, np.uint8), small[..., 0] / 255.0, small[..., 1] / 255.0)

    def _tiled(self, path: str, size: tuple, tiling: tuple, scale: float) -> np.ndarray | None:
        """A detail mask's red repeated over an image of `size`, `tiling * scale` times each way."""
        reps = (max(0.25, tiling[1] * scale), max(0.25, tiling[0] * scale))
        cell = (max(2, int(round(size[0] / reps[0]))), max(2, int(round(size[1] / reps[1]))))
        t = self.texture(path, max(cell))
        if t is None:
            return None
        t = _resize(t, max(cell), cell)[..., 0].astype(np.float32) / 255.0
        ny, nx = -(-size[0] // cell[0]), -(-size[1] // cell[1])
        return np.tile(t, (ny, nx))[: size[0], : size[1]]


def normal_from_nmo(nmo: np.ndarray) -> np.ndarray:
    """An `NMO` map's normal (x red, y green pointing down as the game stores it) as a glTF normal map: RGB uint8,
    +Y up (green flipped), z rebuilt."""
    x = nmo[..., 0].astype(np.float32) / 127.5 - 1
    y = 1 - nmo[..., 1].astype(np.float32) / 127.5
    q = x * x + y * y
    k = np.where(q > 1, 1 / np.sqrt(np.maximum(q, 1e-12)), 1.0)
    x, y = x * k, y * k
    z = np.sqrt(np.clip(1 - x * x - y * y, 0, 1))
    return np.clip(np.round((np.stack([x, y, z], -1) + 1) * 127.5), 0, 255).astype(np.uint8)


def mr_image(ao: np.ndarray, rough, metal) -> np.ndarray:
    """The glTF metal/roughness image: red occlusion (bytes), green roughness and blue metalness (0..1)."""
    g = np.round(np.clip(rough, 0.0, 1.0) * 255).astype(np.uint8)
    b = np.round(np.clip(metal, 0.0, 1.0) * 255).astype(np.uint8)
    return np.stack([np.asarray(ao, np.uint8), g, b], -1)


def resize_bands(im, size: tuple[int, int], resample):
    """An image resized channel by channel. Pillow weights an RGBA image's colour by its alpha when it resizes,
    so where alpha is 0 the colour came out black: wrong where alpha is data (masks, gloss, layer weights)."""
    from PIL import Image

    if im.mode != "RGBA":
        return im.resize(size, resample)
    return Image.merge("RGBA", [band.resize(size, resample) for band in im.split()])


def _resize(img: np.ndarray, largest: int, shape: tuple | None = None) -> np.ndarray:
    from PIL import Image

    h, w = img.shape[:2]
    if shape is None:
        s = largest / max(h, w)
        shape = (max(1, round(h * s)), max(1, round(w * s)))
    if (h, w) == tuple(shape):
        return img
    return np.asarray(resize_bands(Image.fromarray(img), (shape[1], shape[0]), Image.BILINEAR))


def _mean_colour(m: Material) -> tuple:
    """The image's mean (over its drawn pixels when cut out), sRGB, with the material's alpha."""
    if m.image is None:
        c = m.colour
        return (float(c[0]), float(c[1]), float(c[2]), m.alpha if m.kind == "blend" else 1.0)
    px = m.image.reshape(-1, 4)
    if m.kind == "mask":
        keep = px[:, 3] >= m.cutoff * 255
        px = px[keep] if keep.any() else px
    lin = srgb_to_linear(px[:, :3] / 255.0).mean(0)
    rgb = linear_to_srgb(lin)
    return (float(rgb[0]), float(rgb[1]), float(rgb[2]), m.alpha if m.kind == "blend" else 1.0)
