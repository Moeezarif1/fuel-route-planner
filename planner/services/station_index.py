"""All fuel stations as numpy arrays, built once per process, plus the "which stations are near
this route, and at which mile" search."""

import threading
import uuid
from dataclasses import dataclass

import numpy as np
from django.core.cache import cache
from scipy.spatial import cKDTree

from .errors import StationsNotLoaded
from .geo import chord_to_miles, miles_to_chord, unit_vectors

_VERSION_KEY = "planner:stations-version"
_MILES_PER_DEGREE_LAT = 69.0


@dataclass(frozen=True)
class Corridor:
    """Stations within the corridor, as parallel arrays."""

    station: np.ndarray  # index into StationIndex.records
    mile: np.ndarray  # distance along the route of the closest route point
    off_route: np.ndarray  # straight-line miles from that route point to the station

    def __len__(self) -> int:
        return len(self.station)


class StationIndex:
    def __init__(self, records: list[dict]):
        self.records = records
        self.lat = np.array([r["lat"] for r in records], dtype=float)
        self.lng = np.array([r["lng"] for r in records], dtype=float)
        self.price = np.array([r["price"] for r in records], dtype=float)
        self.xyz = unit_vectors(self.lat, self.lng) if records else np.empty((0, 3))

    def __len__(self) -> int:
        return len(self.records)

    @classmethod
    def from_db(cls) -> "StationIndex":
        from planner.models import FuelStation

        fields = ("opis_id", "name", "address", "city", "state", "price", "lat", "lng", "geo_source")
        records = list(FuelStation.objects.order_by("opis_id").values(*fields))
        for r in records:
            r["price"] = float(r["price"])
        return cls(records)

    def along_route(self, points: np.ndarray, miles: np.ndarray, corridor_miles: float) -> Corridor:
        """Stations within `corridor_miles` of the route.

        `points` must be dense (about a mile apart) for the off-route distance to be meaningful.
        A KD-tree over the route's points is queried with every station near the route's bounding box.
        """
        empty = Corridor(np.empty(0, dtype=int), np.empty(0), np.empty(0))
        if len(self) == 0 or len(points) == 0:
            return empty
        lat_pad = corridor_miles / _MILES_PER_DEGREE_LAT + 0.05
        max_abs_lat = min(float(np.abs(points[:, 0]).max()) + lat_pad, 89.0)
        lng_pad = lat_pad / np.cos(np.radians(max_abs_lat))
        candidates = np.flatnonzero(
            (self.lat >= points[:, 0].min() - lat_pad)
            & (self.lat <= points[:, 0].max() + lat_pad)
            & (self.lng >= points[:, 1].min() - lng_pad)
            & (self.lng <= points[:, 1].max() + lng_pad)
        )
        if len(candidates) == 0:
            return empty
        tree = cKDTree(unit_vectors(points[:, 0], points[:, 1]))
        chord, nearest = tree.query(self.xyz[candidates], distance_upper_bound=miles_to_chord(corridor_miles))
        inside = np.isfinite(chord)
        return Corridor(
            station=candidates[inside],
            mile=miles[nearest[inside]],
            off_route=chord_to_miles(chord[inside]),
        )


_lock = threading.Lock()
_index: StationIndex | None = None
_index_version: str | None = None


def get_station_index() -> StationIndex:
    """The process-wide index; rebuilt when `load_stations` has run since it was built."""
    global _index, _index_version
    version = cache.get(_VERSION_KEY)
    if _index is None or version != _index_version:
        with _lock:
            if _index is None or version != _index_version:
                _index, _index_version = StationIndex.from_db(), version
    if len(_index) == 0:
        raise StationsNotLoaded("No fuel stations are loaded. Run `python manage.py load_stations`.")
    return _index


def invalidate_station_index() -> None:
    global _index
    cache.set(_VERSION_KEY, uuid.uuid4().hex, timeout=None)
    _index = None
