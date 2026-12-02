import time

import pytest
import requests

from planner.services.errors import GeocoderUnavailable
from planner.services.geocoding import NominatimGeocoder, RateLimiter

NOMINATIM = "https://nominatim.test"


@pytest.fixture
def geocoder(tmp_path):
    return NominatimGeocoder(NOMINATIM, "test-agent", rate_limit=RateLimiter(tmp_path / "lock", 0.0))


def test_parses_the_best_match(mocked_http, geocoder):
    mocked_http.get(
        f"{NOMINATIM}/search",
        json=[
            {
                "lat": "38.4622879",
                "lon": "-85.3035678",
                "name": "Pendleton",
                "addresstype": "hamlet",
                "address": {"hamlet": "Pendleton", "county": "Henry County", "ISO3166-2-lvl4": "US-KY"},
            }
        ],
    )
    result = geocoder.search("Pendleton, Kentucky")
    assert (result.lat, result.lng, result.label, result.state) == (38.4622879, -85.3035678, "Pendleton, KY", "KY")
    assert result.is_settlement
    request = mocked_http.calls[0].request
    assert request.headers["User-Agent"] == "test-agent"
    assert "countrycodes=us" in request.url


@pytest.mark.parametrize(
    "answer",
    [{"status": 503}, {"body": requests.ConnectionError()}, {"json": {"error": "x"}}, {"json": [{"lat": "1"}]}],
)
def test_failures_become_geocoder_unavailable(mocked_http, geocoder, answer):
    mocked_http.get(f"{NOMINATIM}/search", **answer)
    with pytest.raises(GeocoderUnavailable):
        geocoder.search("anywhere")


def test_no_result(mocked_http, geocoder):
    mocked_http.get(f"{NOMINATIM}/search", json=[])
    assert geocoder.search("nowhere") is None


def test_rate_limit_is_shared_through_the_lock_file(tmp_path):
    # Two limiters on the same file behave like two worker processes.
    first, second = RateLimiter(tmp_path / "lock", 0.3), RateLimiter(tmp_path / "lock", 0.3)
    started = time.monotonic()
    for limiter in (first, second, first):
        with limiter.slot():
            pass
    assert time.monotonic() - started >= 0.55
