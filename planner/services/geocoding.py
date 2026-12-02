"""Nominatim (OpenStreetMap) client.

Used only where the offline Census lookup cannot help: a one-off pass over ~145 small towns while
preparing station data, and free-text addresses ("1600 Pennsylvania Ave NW, Washington DC") at request
time. It follows the public server's usage policy: an identifying User-Agent, at most one request per
second, and caching of every answer.
"""

import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import requests
from django.conf import settings

from .errors import GeocoderUnavailable

try:
    import fcntl
except ImportError:  # Windows: fall back to a per-process limit
    fcntl = None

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


class RateLimiter:
    """At most one call per `interval` seconds across every process on this machine (gunicorn workers
    included): the time of the last call is kept in a file that is locked while a call is in flight."""

    _thread_lock = threading.Lock()

    def __init__(self, path: Path, interval: float):
        self.path = path
        self.interval = interval
        self._last = 0.0  # used only without fcntl

    @contextmanager
    def slot(self):
        with RateLimiter._thread_lock:
            if fcntl is None:
                self._wait(self._last)
                try:
                    yield
                finally:
                    self._last = time.time()
                return
            with open(self.path, "a+") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                try:
                    f.seek(0)
                    text = f.read().strip()
                    self._wait(float(text) if text else 0.0)
                    yield
                finally:
                    f.seek(0)
                    f.truncate()
                    f.write(repr(time.time()))
                    f.flush()
                    fcntl.flock(f, fcntl.LOCK_UN)

    def _wait(self, last: float) -> None:
        wait = last + self.interval - time.time()
        if wait > 0:
            time.sleep(min(wait, self.interval))


NOMINATIM_RATE_LIMIT = RateLimiter(Path(tempfile.gettempdir()) / "fuel-route-planner-nominatim.lock", 1.0)


class NominatimGeocoder:
    def __init__(
        self,
        base_url: str,
        user_agent: str,
        timeout=(3.05, 10),
        rate_limit: RateLimiter = NOMINATIM_RATE_LIMIT,
        session: requests.Session | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.rate_limit = rate_limit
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
        with self.rate_limit.slot():
            try:
                response = self.session.get(f"{self.base_url}/search", params=params, timeout=self.timeout)
                response.raise_for_status()
                results = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise GeocoderUnavailable("The geocoding service is unavailable; try 'City, ST' instead.") from exc
        try:
            return [self._parse(hit, query) for hit in results]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise GeocoderUnavailable("The geocoding service returned an unexpected answer.") from exc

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
