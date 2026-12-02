"""Offline lookup of US towns from the Census gazetteer (`data/us_places.csv`, built by `build_places`).

Used twice: once at data-prep time to give each fuel station coordinates, and on every request
to resolve "City, ST" input without calling a geocoding service.
"""

import csv
import functools
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from scipy.spatial import cKDTree

from .geo import chord_to_miles, unit_vectors
from .text import census_display_name, census_keys, normalize

PLACES_CSV_FIELDS = ["state", "name", "lsad", "kind", "lat", "lng"]


@dataclass(frozen=True, slots=True)
class Place:
    name: str
    state: str
    lat: float
    lng: float
    kind: str  # "place" (city, town, CDP) or "cousub" (New England town, township)

    @property
    def label(self) -> str:
        return f"{self.name}, {self.state}"


class PlaceIndex:
    """(normalised name, state) -> Place, plus a nearest-place search for coordinate input."""

    def __init__(self, rows: Iterable[dict]):
        best: dict[tuple[str, str], tuple[tuple[int, int], Place]] = {}
        places = []
        for order, row in enumerate(rows):  # rows arrive in preference order
            place = Place(census_display_name(row["name"]), row["state"], float(row["lat"]), float(row["lng"]),
                          row["kind"])  # fmt: skip
            places.append(place)
            for key, prio in census_keys(row["name"], row.get("lsad", "")):
                current = best.get((key, place.state))
                if current is None or (prio, order) < current[0]:
                    best[(key, place.state)] = ((prio, order), place)
        self._by_key = {key: place for key, (_, place) in best.items()}
        self._places = places
        self._tree: cKDTree | None = None
        self._tree_lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._places)

    @classmethod
    def from_csv(cls, path: Path) -> "PlaceIndex":
        with open(path, newline="", encoding="utf-8") as f:
            return cls(csv.DictReader(f))

    def lookup(self, city: str, state: str) -> Place | None:
        key = normalize(city)
        return self._by_key.get((key, state)) or self._by_key.get((key.replace(" ", ""), state))

    def nearest(self, lat: float, lng: float) -> tuple[Place, float]:
        """Closest known place and its distance in miles."""
        if self._tree is None:
            with self._tree_lock:
                if self._tree is None:
                    self._tree = cKDTree(unit_vectors([p.lat for p in self._places], [p.lng for p in self._places]))
        chord, i = self._tree.query(unit_vectors([lat], [lng])[0])
        return self._places[int(i)], float(chord_to_miles(chord))


@functools.cache
def get_place_index() -> PlaceIndex:
    return PlaceIndex.from_csv(settings.FUEL_PLANNER["PLACES_CSV"])
