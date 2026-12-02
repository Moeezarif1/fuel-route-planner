"""Small, vectorised geometry helpers (no GIS stack required)."""

import numpy as np

EARTH_RADIUS_MILES = 3958.7613


def decode_polyline(encoded: str, precision: int = 6) -> np.ndarray:
    """Decode a Google encoded polyline into an (n, 2) array of [lat, lng].

    Vectorised with numpy: a coast-to-coast OSRM route (~35k points, ~140k characters) decodes
    in about a millisecond, versus tens of milliseconds for a per-character Python loop.
    """
    if not encoded:
        return np.empty((0, 2))
    chunks = np.frombuffer(encoded.encode("ascii"), dtype=np.uint8).astype(np.int64) - 63
    if chunks.min() < 0 or chunks.max() > 63:
        raise ValueError("not an encoded polyline")
    is_last = chunks < 0x20  # a chunk without the continuation bit ends a value
    if not is_last[-1]:
        raise ValueError("truncated polyline")
    starts = np.flatnonzero(np.concatenate(([True], is_last[:-1])))
    value_index = np.cumsum(np.concatenate(([0], is_last[:-1])))
    shift = 5 * (np.arange(len(chunks)) - starts[value_index])
    values = np.add.reduceat((chunks & 0x1F) << shift, starts)
    deltas = np.where(values & 1, ~(values >> 1), values >> 1)
    if len(deltas) % 2:
        raise ValueError("polyline has an odd number of values")
    return np.cumsum(deltas.reshape(-1, 2), axis=0) / 10.0**precision


def encode_polyline(coords: np.ndarray, precision: int = 6) -> str:
    """Inverse of decode_polyline (used for compact caching and in tests)."""
    ints = np.rint(np.asarray(coords, dtype=float) * 10**precision).astype(np.int64)
    deltas = np.diff(ints, axis=0, prepend=np.zeros((1, 2), dtype=np.int64)).ravel()
    out = []
    for value in deltas.tolist():
        value = ~(value << 1) if value < 0 else value << 1
        while value >= 0x20:
            out.append(chr((0x20 | (value & 0x1F)) + 63))
            value >>= 5
        out.append(chr(value + 63))
    return "".join(out)


def haversine_miles(lat1, lng1, lat2, lng2):
    """Great-circle distance in miles; accepts scalars or numpy arrays."""
    lat1, lng1, lat2, lng2 = map(np.radians, (lat1, lng1, lat2, lng2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def unit_vectors(lat, lng) -> np.ndarray:
    """Points on the unit sphere, so a KD-tree's Euclidean (chord) distance orders like great-circle."""
    lat, lng = np.radians(np.asarray(lat, dtype=float)), np.radians(np.asarray(lng, dtype=float))
    return np.column_stack((np.cos(lat) * np.cos(lng), np.cos(lat) * np.sin(lng), np.sin(lat)))


def miles_to_chord(miles: float) -> float:
    return 2.0 * np.sin(miles / (2.0 * EARTH_RADIUS_MILES))


def chord_to_miles(chord):
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.clip(np.asarray(chord) / 2.0, 0.0, 1.0))


def resample(coords: np.ndarray, step_miles: float = 1.0, total_miles: float | None = None):
    """Resample a polyline to points every `step_miles` along it.

    Returns (points, miles): an (m, 2) array of [lat, lng] and the distance of each point from
    the start. If `total_miles` is given (the router's own distance), mile markers are scaled to
    it so they agree with the reported trip length.
    """
    coords = np.asarray(coords, dtype=float)
    if len(coords) == 0:
        raise ValueError("empty route geometry")
    seg = haversine_miles(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])
    keep = np.concatenate(([True], seg > 0))  # drop repeated vertices so distance is strictly increasing
    coords, seg = coords[keep], seg[seg > 0]
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    if cum[-1] == 0.0:
        return coords[:1].copy(), np.zeros(1)
    if total_miles:
        cum *= total_miles / cum[-1]
    targets = np.append(np.arange(0.0, cum[-1], step_miles), cum[-1])
    points = np.column_stack((np.interp(targets, cum, coords[:, 0]), np.interp(targets, cum, coords[:, 1])))
    return points, targets
