import json
import re
from pathlib import Path

import pytest
import responses
from django.conf import settings
from django.core.cache import cache

from planner.management.commands.load_stations import load_stations
from planner.services.geo import encode_polyline

FIXTURES = Path(__file__).parent / "fixtures"
PRIMARY, FALLBACK = settings.FUEL_PLANNER["OSRM_BASE_URLS"]
PRIMARY_ROUTE_URL = re.compile(re.escape(PRIMARY) + r"/route/v1/driving/.*")
FALLBACK_ROUTE_URL = re.compile(re.escape(FALLBACK) + r"/route/v1/driving/.*")


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Load the real station list once; each test then runs inside a rolled-back transaction."""
    with django_db_blocker.unblock():
        load_stations(settings.FUEL_PLANNER["STATIONS_CSV"])


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def mocked_http():
    """Fail any HTTP request a test didn't explicitly expect."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        yield rsps


def osrm_body(coords_latlng=None, distance_m=None, duration_s=3600.0, fixture=None) -> dict:
    """An OSRM /route response, from a recorded fixture or from a list of (lat, lng) points."""
    if fixture:
        return json.loads((FIXTURES / fixture).read_text())
    return {
        "code": "Ok",
        "routes": [{"distance": distance_m, "duration": duration_s, "geometry": encode_polyline(coords_latlng)}],
    }
