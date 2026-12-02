"""Driving routes from OSRM: one HTTP call per new route, none for a repeated one.

The public OSRM servers need no API key and return the distance, duration and full geometry of the
route in a single response. If the first server is down or overloaded, the next one is tried.
"""

import logging
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .errors import RouteNotFound, RoutingUnavailable
from .geo import decode_polyline

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344
_NO_ROUTE_CODES = {"NoRoute", "NoSegment", "NoMatch", "NoTrips"}


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_seconds: float
    geometry: np.ndarray  # (n, 2) [lat, lng]
    source: str  # host that computed the route

    @classmethod
    def from_payload(cls, payload: dict) -> "Route":
        return cls(
            distance_miles=payload["distance_m"] / METERS_PER_MILE,
            duration_seconds=payload["duration_s"],
            geometry=decode_polyline(payload["polyline6"], precision=6),
            source=payload["source"],
        )


@dataclass(frozen=True)
class RouteLookup:
    route: Route
    api_calls: int  # HTTP requests made to routing servers for this lookup
    cache_hit: bool


class OSRMClient:
    def __init__(
        self,
        base_urls: list[str],
        profile: str = "driving",
        user_agent: str = "fuel-route-planner",
        timeout=(3.05, 15),
        session: requests.Session | None = None,
    ):
        if not base_urls:
            raise ValueError("at least one OSRM base URL is required")
        self.base_urls = [url.rstrip("/") for url in base_urls]
        self.profile = profile
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = user_agent

    @classmethod
    def from_settings(cls) -> "OSRMClient":
        conf = settings.FUEL_PLANNER
        return cls(conf["OSRM_BASE_URLS"], conf["OSRM_PROFILE"], conf["HTTP_USER_AGENT"], conf["HTTP_TIMEOUT"])

    def fetch(self, start: tuple[float, float], finish: tuple[float, float]) -> tuple[Route, dict, int]:
        """Route between two (lat, lng) points: the route, a cacheable payload, and the number of HTTP calls.

        A server that is down, overloaded, or returns something unreadable is skipped in favour of the next.
        """
        coords = f"{start[1]:.6f},{start[0]:.6f};{finish[1]:.6f},{finish[0]:.6f}"
        params = {"overview": "full", "geometries": "polyline6", "steps": "false", "alternatives": "false"}
        calls, failures = 0, []
        for base in self.base_urls:
            host = urlsplit(base).netloc
            calls += 1
            try:
                response = self.session.get(
                    f"{base}/route/v1/{self.profile}/{coords}", params=params, timeout=self.timeout
                )
                body = response.json()
            except (requests.RequestException, ValueError) as exc:
                failures.append(f"{host}: {type(exc).__name__}")
                logger.warning("OSRM server %s failed: %s", host, exc)
                continue
            code = body.get("code") if isinstance(body, dict) else None
            if code in _NO_ROUTE_CODES:
                raise RouteNotFound("No drivable route connects these locations.", provider_code=code, provider=host)
            if code == "Ok":
                try:
                    best = body["routes"][0]
                    payload = {
                        "distance_m": float(best["distance"]),
                        "duration_s": float(best["duration"]),
                        "polyline6": best["geometry"],
                        "source": host,
                    }
                    route = Route.from_payload(payload)
                    if len(route.geometry) == 0 or route.distance_miles < 0:
                        raise ValueError("empty route")
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    failures.append(f"{host}: unreadable route ({type(exc).__name__})")
                    logger.warning("OSRM server %s returned an unreadable route: %s", host, exc)
                    continue
                return route, payload, calls
            failures.append(f"{host}: HTTP {response.status_code} {code or ''}".strip())
            logger.warning("OSRM server %s answered %s: %.200s", host, response.status_code, response.text)
        raise RoutingUnavailable("The routing service is unavailable. Please retry shortly.", attempts=failures)


_local = threading.local()


def get_routing_client() -> OSRMClient:
    """One client per thread, so HTTP connections to the routing server are reused across requests."""
    conf = settings.FUEL_PLANNER
    key = (tuple(conf["OSRM_BASE_URLS"]), conf["OSRM_PROFILE"], conf["HTTP_USER_AGENT"], conf["HTTP_TIMEOUT"])
    if getattr(_local, "key", None) != key:
        _local.client, _local.key = OSRMClient.from_settings(), key
    return _local.client


def get_route(start: tuple[float, float], finish: tuple[float, float], client: OSRMClient | None = None) -> RouteLookup:
    """Cached route lookup. Keys use coordinates rounded to ~1 m, so resolving the same input twice hits.
    Only routes that decoded successfully are cached."""
    key = "route:v1:{}:{:.5f},{:.5f};{:.5f},{:.5f}".format(settings.FUEL_PLANNER["OSRM_PROFILE"], *start, *finish)
    payload = cache.get(key)
    if payload is not None:
        try:
            return RouteLookup(Route.from_payload(payload), api_calls=0, cache_hit=True)
        except (KeyError, TypeError, ValueError):
            cache.delete(key)
    route, payload, calls = (client or get_routing_client()).fetch(start, finish)
    cache.set(key, payload, timeout=settings.FUEL_PLANNER["ROUTE_CACHE_TTL"])
    return RouteLookup(route, api_calls=calls, cache_hit=False)
