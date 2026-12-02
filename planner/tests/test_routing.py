import pytest
import requests
from responses import matchers

from planner.services.errors import RouteNotFound, RoutingUnavailable
from planner.services.routing import OSRMClient, get_route

from .conftest import FALLBACK_ROUTE_URL, PRIMARY_ROUTE_URL, osrm_body

CHICAGO, HOUSTON = (41.8375, -87.6866), (29.7860, -95.3885)


def test_fetches_route_with_one_call(mocked_http):
    mocked_http.get(
        PRIMARY_ROUTE_URL,
        json=osrm_body(fixture="osrm_chicago_houston.json"),
        match=[matchers.query_param_matcher({"overview": "full", "geometries": "polyline6"}, strict_match=False)],
    )
    lookup = get_route(CHICAGO, HOUSTON)
    assert len(mocked_http.calls) == 1
    assert lookup.api_calls == 1 and not lookup.cache_hit
    assert lookup.route.distance_miles == pytest.approx(1083.1, abs=0.1)
    assert lookup.route.geometry.shape[1] == 2
    assert lookup.route.source == "osrm-primary.test"
    assert mocked_http.calls[0].request.headers["User-Agent"].startswith("fuel-route-planner")
    # OSRM wants lng,lat order in the URL.
    assert "/-87.686600,41.837500;-95.388500,29.786000" in mocked_http.calls[0].request.url


def test_second_lookup_is_served_from_cache(mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, json=osrm_body(fixture="osrm_chicago_houston.json"))
    get_route(CHICAGO, HOUSTON)
    again = get_route(CHICAGO, HOUSTON)
    assert again.cache_hit and again.api_calls == 0
    assert len(mocked_http.calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        {"status": 503, "body": "busy"},
        {"status": 429, "json": {"message": "Too Many Requests"}},
        {"body": requests.ConnectionError("refused")},
        {"body": requests.Timeout("slow")},
    ],
)
def test_falls_back_to_the_second_server(mocked_http, failure):
    mocked_http.get(PRIMARY_ROUTE_URL, **failure)
    mocked_http.get(FALLBACK_ROUTE_URL, json=osrm_body(fixture="osrm_chicago_houston.json"))
    lookup = get_route(CHICAGO, HOUSTON)
    assert lookup.api_calls == 2
    assert lookup.route.source == "osrm-fallback.test"


@pytest.mark.parametrize(
    "bad",
    [
        {"json": ["not", "an", "object"]},
        {"json": {"code": "Ok", "routes": []}},
        {"json": {"code": "Ok", "routes": [{"distance": 1, "duration": 1, "geometry": "_p~iF~ps|U_"}]}},
        {"body": "<html>gateway error</html>", "status": 200},
    ],
)
def test_unreadable_response_falls_back_and_is_never_cached(mocked_http, bad):
    mocked_http.get(PRIMARY_ROUTE_URL, **bad)
    mocked_http.get(FALLBACK_ROUTE_URL, json=osrm_body(fixture="osrm_chicago_houston.json"))
    first = get_route(CHICAGO, HOUSTON)
    assert first.api_calls == 2 and first.route.source == "osrm-fallback.test"
    assert get_route(CHICAGO, HOUSTON).cache_hit  # the good route was cached, not the bad one


def test_unreadable_response_from_every_server(mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, json={"code": "Ok", "routes": [{"distance": 1}]})
    mocked_http.get(FALLBACK_ROUTE_URL, json={"code": "Ok"})
    with pytest.raises(RoutingUnavailable):
        get_route(CHICAGO, HOUSTON)
    with pytest.raises(RoutingUnavailable):  # nothing was cached: it tries again
        get_route(CHICAGO, HOUSTON)
    assert len(mocked_http.calls) == 4


def test_no_route_is_not_retried(mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, json={"code": "NoRoute", "message": "Impossible route"}, status=400)
    with pytest.raises(RouteNotFound):
        get_route(CHICAGO, HOUSTON)
    assert len(mocked_http.calls) == 1


def test_all_servers_down(mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, status=502)
    mocked_http.get(FALLBACK_ROUTE_URL, body=requests.ConnectionError("down"))
    with pytest.raises(RoutingUnavailable) as exc:
        get_route(CHICAGO, HOUSTON)
    assert len(exc.value.details["attempts"]) == 2


def test_client_requires_a_server():
    with pytest.raises(ValueError):
        OSRMClient([])
