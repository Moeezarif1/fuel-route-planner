"""Turn the user's start/finish text into coordinates.

Accepted, in order of preference:
  * "lat,lng"           e.g. "40.7128,-74.0060"           (no lookup)
  * "City, ST"          e.g. "Austin, TX", "St. Louis, Missouri"   (offline Census lookup)
  * anything else       e.g. "1600 Pennsylvania Ave NW, Washington, DC 20500" (Nominatim, cached)

Only the lower 48 states and DC are accepted: that is where the fuel price list has stations.
"""

import hashlib
import re
from dataclasses import asdict, dataclass

from django.conf import settings
from django.core.cache import cache

from .errors import LocationNotFound, LocationOutsideCoverage
from .geocoding import NominatimGeocoder
from .places import PlaceIndex
from .text import CANADIAN_PROVINCES, CONTIGUOUS_STATES, state_code

_COORDINATES = re.compile(r"^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*[,\s]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$")
_CITY_COMMA_STATE = re.compile(r"^(?P<city>.+?)\s*,\s*(?P<state>[A-Za-z][A-Za-z .]*?)(?:\s+\d{5}(?:-\d{4})?)?$")
_ZIP_SUFFIX = re.compile(r"\s+\d{5}(?:-\d{4})?$")
# Coordinates must be this close to a Census town of the lower 48 (rejects Toronto, the Gulf, the Pacific).
MAX_MILES_FROM_A_TOWN = 20.0
COVERAGE_HINT = "Only the contiguous United States (lower 48 + DC) is covered by the fuel price data."


@dataclass(frozen=True)
class ResolvedLocation:
    query: str
    label: str
    lat: float
    lng: float
    source: str  # "coordinates" | "census" | "nominatim"

    @property
    def point(self) -> tuple[float, float]:
        return (self.lat, self.lng)

    def as_dict(self) -> dict:
        return asdict(self) | {"lat": round(self.lat, 6), "lng": round(self.lng, 6)}


class LocationResolver:
    def __init__(self, places: PlaceIndex, geocoder: NominatimGeocoder | None = None):
        self.places = places
        self.geocoder = geocoder
        self.geocoding_calls = 0

    def resolve(self, text: str) -> ResolvedLocation:
        query = " ".join(text.split())
        if not query:
            raise LocationNotFound("Location is empty.")
        if m := _COORDINATES.match(query):
            return self._from_coordinates(query, float(m[1]), float(m[2]))
        for city, state_text in _city_state_splits(query):
            state = state_code(state_text)
            if state_text.upper() in CANADIAN_PROVINCES:
                state = state_text.upper()
            if not state:
                continue
            if state not in CONTIGUOUS_STATES:
                raise LocationOutsideCoverage(f"'{query}' is outside the covered area. {COVERAGE_HINT}", query=query)
            place = self.places.lookup(city, state)
            if place:
                return ResolvedLocation(query, place.label, place.lat, place.lng, "census")
            break
        return self._from_geocoder(query)

    def _from_coordinates(self, query: str, lat: float, lng: float) -> ResolvedLocation:
        valid = -90 <= lat <= 90 and -180 <= lng <= 180
        if valid:
            place, miles = self.places.nearest(lat, lng)
            if miles <= MAX_MILES_FROM_A_TOWN:
                label = place.label if miles < 2 else f"near {place.label}"
                return ResolvedLocation(query, label, lat, lng, "coordinates")
        swapped = -90 <= lng <= 90 and -180 <= lat <= 180 and self.places.nearest(lng, lat)[1] <= MAX_MILES_FROM_A_TOWN
        hint = " Latitude and longitude look swapped: use 'lat,lng'." if swapped else ""
        if not valid:
            raise LocationNotFound(f"'{query}' is not a valid 'lat,lng' pair.{hint}", query=query)
        raise LocationOutsideCoverage(f"{query} is outside the covered area. {COVERAGE_HINT}{hint}", query=query)

    def _from_geocoder(self, query: str) -> ResolvedLocation:
        not_found = LocationNotFound(
            f"Could not find '{query}'. Try 'City, ST' (e.g. 'Austin, TX') or 'lat,lng'.", query=query
        )
        if self.geocoder is None:
            raise not_found
        key = "geocode:v1:" + hashlib.sha256(query.lower().encode()).hexdigest()
        cached = cache.get(key)
        if cached is None:
            self.geocoding_calls += 1
            hit = self.geocoder.search(query)
            cached = (
                {"found": False}
                if hit is None
                else {"found": True, "lat": hit.lat, "lng": hit.lng, "label": hit.label, "state": hit.state}
            )
            cache.set(key, cached, timeout=settings.FUEL_PLANNER["GEOCODE_CACHE_TTL"])
        if not cached["found"]:
            raise not_found
        if cached["state"] not in CONTIGUOUS_STATES:
            raise LocationOutsideCoverage(f"'{query}' is outside the covered area. {COVERAGE_HINT}", query=query)
        return ResolvedLocation(query, cached["label"], cached["lat"], cached["lng"], "nominatim")


def _city_state_splits(query: str):
    """Candidate (city, state) readings: "Austin, TX", "Austin, Texas 78701", "Austin TX", "Austin Texas"."""
    if m := _CITY_COMMA_STATE.match(query):
        yield m["city"], m["state"].strip()
        return
    words = _ZIP_SUFFIX.sub("", query).split()
    for n in (3, 2, 1):  # "District of Columbia", "New York", "Texas" / "TX"
        if len(words) > n:
            yield " ".join(words[:-n]), " ".join(words[-n:])
