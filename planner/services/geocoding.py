"""Nominatim (OpenStreetMap) client.

Used only where the offline Census lookup cannot help: a one-off pass over ~145 small towns while
preparing station data, and free-text addresses ("1600 Pennsylvania Ave NW, Washington DC") at request
time. It follows the public server's usage policy: an identifying User-Agent, at most one request per
second, and caching of every answer.
"""

import threading
import time
from dataclasses import dataclass

import requests
from django.conf import settings

from .errors import GeocoderUnavailable

SETTLEMENT_TYPES = {
    "city",
    "town",
    "village",
    "hamlet",
    "suburb",
    "neighbourhood",
    "quarter",
    "locality",
    "isolated_dwelling",
    "borough",
    "city_district",
    "municipality",
}


@dataclass(frozen=True, slots=True)
class GeocodeResult:
    lat: float
    lng: float
    label: str
    state: str | None  # two-letter code, if the result is in a US state
    name: str = ""
    kind: str = ""  # Nominatim "addresstype": city, town, hamlet, county, road, ...

    @property
    def is_settlement(self) -> bool:
        return self.kind in SETTLEMENT_TYPES


class NominatimGeocoder:
    _lock = threading.Lock()  # one request per second per process, as the usage policy asks
    _last_request = 0.0

    def __init__(
        self,
        base_url: str,
        user_agent: str,
        timeout=(3.05, 10),
        min_interval: float = 1.0,
        session: requests.Session | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = user_agent

    @classmethod
    def from_settings(cls) -> "NominatimGeocoder":
        conf = settings.FUEL_PLANNER
        return cls(conf["NOMINATIM_URL"], conf["HTTP_USER_AGENT"], timeout=conf["HTTP_TIMEOUT"])

    def search(self, query: str) -> GeocodeResult | None:
        results = self.search_all(query, limit=1)
        return results[0] if results else None

    def search_all(self, query: str | None = None, limit: int = 10, **structured: str) -> list[GeocodeResult]:
        """Free-text search (`query`) or structured search (`city=..., state=...`)."""
        params = {"format": "jsonv2", "limit": limit, "countrycodes": "us", "addressdetails": 1}
        params.update({"q": query} if query else structured)
        with NominatimGeocoder._lock:
            wait = NominatimGeocoder._last_request + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                response = self.session.get(f"{self.base_url}/search", params=params, timeout=self.timeout)
                response.raise_for_status()
                results = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise GeocoderUnavailable("The geocoding service is unavailable; try 'City, ST' instead.") from exc
            finally:
                NominatimGeocoder._last_request = time.monotonic()
        return [self._parse(hit, query) for hit in results]

    @staticmethod
    def _parse(hit: dict, query: str) -> GeocodeResult:
        address = hit.get("address", {})
        iso = address.get("ISO3166-2-lvl4", "")
        state = iso[3:] if iso.startswith("US-") else None
        town = next((address[k] for k in ("city", "town", "village", "hamlet", "municipality") if k in address), None)
        label = f"{town}, {state}" if town and state else hit.get("display_name", query)
        return GeocodeResult(
            float(hit["lat"]), float(hit["lon"]), label, state, hit.get("name", ""), hit.get("addresstype", "")
        )
