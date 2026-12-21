"""
Enfusion animations (`.anm`, `FORM`/`ANIM` with a `SET7` chunk): each bone's keys, for posing a soldier.

`SET7` holds chunks (a four-letter tag and a big-endian u32 length): `HEAD`: u16 frames, u16 frames a second, u16
bones, u16 bytes of the name list, the bones' names (each null-terminated), then 32 bytes per bone: u16 keys of the
offset, the rotation and the scale, u16 (flags and the name's length), and six f32: the offset's lowest value and
step, the rotation's lowest value and step, two of the scale. `DATA` (u16 numbers), bone after bone: the offset's key
times and values (x, y, z), then the rotation's times and values (x, y, z, w), then the scale's. A track with a key on
every frame has no times. A value is lowest + step * number. Transforms are relative to the parent bone.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from .enfusion import EnfusionError


@dataclass
class Track:
    times: np.ndarray
    offsets: np.ndarray
    turn_times: np.ndarray
    turns: np.ndarray


@dataclass
class Animation:
    frames: int
    rate: int
    bones: dict[str, Track]

    def first(self) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """Each bone's (offset, rotation) on the first frame, a track without keys left out as None."""
        return {k: (t.offsets[0] if len(t.offsets) else None, t.turns[0] if len(t.turns) else None)
                for k, t in self.bones.items()}


def read_animation(data: bytes) -> Animation:
    if data[:4] != b"FORM" or data[8:12] != b"ANIM" or data[12:16] != b"SET7":
        raise EnfusionError("not an animation of the form known (FORM/ANIM/SET7)")
    parts, at = {}, 20
    while at + 8 <= len(data):
        tag, size = struct.unpack_from(">4sI", data, at)
        parts[tag] = data[at + 8 : at + 8 + size]
        at += 8 + size
    head, body = parts.get(b"HEAD", b""), parts.get(b"DATA", b"")
    try:
        frames, rate, count, size = struct.unpack_from("<4H", head, 0)
        names = [n.decode("utf-8", "replace") for n in head[8 : 8 + size].split(b"\0")[:-1]]
        if len(names) != count:
            raise EnfusionError(f"an animation of {count} bones names {len(names)}")
        w = np.frombuffer(body[: len(body) // 2 * 2], "<u2")
        out, p = {}, 0

        def track(keys: int, width: int, low: float, step: float):
            nonlocal p
            timed = 0 if keys == frames else keys
            if p + timed + keys * width > len(w):
                raise EnfusionError("an animation's keys run past its data")
            times = w[p : p + timed] if timed else np.arange(keys)
            p += timed
            v = w[p : p + keys * width].reshape(-1, width).astype(np.float64) * step + low
            p += keys * width
            return times, v

        for i, name in enumerate(names):
            nt, nr, ns, _flags = struct.unpack_from("<4H", head, 8 + size + 32 * i)
            f = struct.unpack_from("<6f", head, 8 + size + 32 * i + 8)
            t, v = track(nt, 3, f[0], f[1])
            rt, r = track(nr, 4, f[2], f[3])
            track(ns, 3, f[4], f[5])
            out[name] = Track(t, v, rt, r)
    except struct.error as exc:
        raise EnfusionError(f"an animation that ends early: {exc}") from exc
    return Animation(frames, rate, out)
