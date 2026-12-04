import json
import re

import numpy as np
import pytest
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle

from planner.api.views import RoutePlanCreateView
from planner.models import RoutePlan
from planner.services.places import get_place_index

from .conftest import FALLBACK_ROUTE_URL, PRIMARY_ROUTE_URL, osrm_body

pytestmark = pytest.mark.django_db
URL = "/api/v1/route-plans/"


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def chicago_houston(mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, json=osrm_body(fixture="osrm_chicago_houston.json"))
    return mocked_http


def post(api, **body):
    return api.post(URL, body, format="json")


def test_plan_chicago_to_houston(api, chicago_houston):
    response = post(api, start="Chicago, IL", finish="Houston, TX")
    assert response.status_code == 201, response.json()
    body = response.json()
    assert response["Location"] == body["url"]
    assert body["start"]["label"] == "Chicago, IL" and body["finish"]["label"] == "Houston, TX"

    summary, stops = body["summary"], body["fuel_stops"]
    assert summary["distance_miles"] == pytest.approx(1083.1, abs=0.1)
    assert summary["fuel_stops"] == len(stops) >= 2  # 1,083 miles on a 500-mile tank
    assert summary["total_fuel_cost"] == pytest.approx(sum(s["cost"] for s in stops), abs=0.005)
    assert summary["gallons_purchased"] == pytest.approx(sum(s["gallons"] for s in stops), abs=0.001)
    # Starts full (50 gal) and buys exactly the rest of the 108.3 gallons the trip burns.
    assert summary["gallons_purchased"] == pytest.approx(summary["fuel_used_gallons"] - 50, abs=0.01)
    assert summary["fuel_left_at_finish_gallons"] == pytest.approx(0, abs=0.01)

    miles = [s["mile"] for s in stops]
    assert miles == sorted(miles)
    assert all(0 < s["gallons"] <= 50 and s["off_route_miles"] <= 10 for s in stops)
    assert [s["seq"] for s in stops] == list(range(1, len(stops) + 1))

    assert body["meta"]["routing_api_calls"] == 1
    assert body["meta"]["route_cache_hit"] is False
    assert body["route"]["geometry"]["type"] == "LineString"
    assert len(chicago_houston.calls) == 1
    assert RoutePlan.objects.count() == 1


def test_repeat_request_makes_no_routing_call(api, chicago_houston):
    first = post(api, start="Chicago, IL", finish="Houston, TX").json()
    second = post(api, start="chicago, il", finish="Houston, Texas").json()
    assert second["meta"]["routing_api_calls"] == 0
    assert second["meta"]["route_cache_hit"] is True
    assert second["summary"] == first["summary"]
    assert len(chicago_houston.calls) == 1


def test_stop_penalty_zero_is_cheapest(api, chicago_houston):
    default = post(api, start="Chicago, IL", finish="Houston, TX").json()["summary"]
    cheapest = post(api, start="Chicago, IL", finish="Houston, TX", stop_penalty_usd=0).json()["summary"]
    assert cheapest["total_fuel_cost"] <= default["total_fuel_cost"]
    assert cheapest["fuel_stops"] >= default["fuel_stops"]


def test_start_fuel_pct_changes_what_is_bought(api, chicago_houston):
    half = post(api, start="Chicago, IL", finish="Houston, TX", start_fuel_pct=50).json()["summary"]
    assert half["starting_fuel_gallons"] == 25
    assert half["gallons_purchased"] == pytest.approx(half["fuel_used_gallons"] - 25, abs=0.01)


def test_without_geometry_then_fetch_and_map(api, chicago_houston):
    body = post(api, start="Chicago, IL", finish="Houston, TX", include_geometry=False).json()
    assert "route" not in body

    stored = api.get(body["url"]).json()
    assert stored["id"] == body["id"]
    assert stored["route"]["geometry"]["coordinates"]

    page = api.get(body["map_url"])
    assert page.status_code == 200
    html = page.content.decode()
    embedded = json.loads(re.search(r'<script id="plan-data" type="application/json">(.*?)</script>', html, re.S)[1])
    assert "leaflet" in html
    # OpenStreetMap blocks tile requests from browsers that send no Referer (403 "Access blocked").
    assert 'referrerPolicy: "strict-origin-when-cross-origin"' in html
    assert embedded["fuel_stops"] == body["fuel_stops"]
    assert len(chicago_houston.calls) == 1  # fetching and mapping never re-route


def test_fuel_gap_returns_422(api, mocked_http):
    # A coastal California route: the price list has no stations in coastal California.
    places = get_place_index()
    san_diego, eureka = places.lookup("San Diego", "CA"), places.lookup("Eureka", "CA")
    line = np.linspace([san_diego.lat, san_diego.lng], [eureka.lat, eureka.lng], 51)
    mocked_http.get(PRIMARY_ROUTE_URL, json=osrm_body(line, distance_m=700 * 1609.344))
    response = post(api, start="San Diego, CA", finish="Eureka, CA")
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "fuel_gap"
    assert error["details"]["gap_from_mile"] == 0 and error["details"]["gap_miles"] == pytest.approx(700, abs=1)
    assert "San Diego" in error["message"]
    assert RoutePlan.objects.count() == 0


def test_no_route_returns_422(api, mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, json={"code": "NoRoute"}, status=400)
    response = post(api, start="Chicago, IL", finish="Houston, TX")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_route"


def test_routing_down_returns_502(api, mocked_http):
    mocked_http.get(PRIMARY_ROUTE_URL, status=500)
    mocked_http.get(FALLBACK_ROUTE_URL, status=503)
    response = post(api, start="Chicago, IL", finish="Houston, TX")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "routing_unavailable"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"start": "Chicago, IL"}, "finish"),
        ({"start": "Chicago, IL", "finish": "Houston, TX", "corridor_miles": 100}, "corridor_miles"),
        ({"start": "Chicago, IL", "finish": "Houston, TX", "start_fuel_pct": 150}, "start_fuel_pct"),
        ({"start": "Chicago, IL", "finish": " chicago,  il"}, "finish"),
    ],
)
def test_validation_errors(api, mocked_http, body, field):
    response = api.post(URL, body, format="json")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request" and field in error["details"]
    assert len(mocked_http.calls) == 0


@pytest.mark.parametrize(
    ("start", "code"),
    [("Nowhereville, TX", "location_not_found"), ("Toronto, ON", "location_outside_coverage")],
)
def test_location_errors_make_no_routing_call(api, mocked_http, start, code):
    response = post(api, start=start, finish="Boston, MA")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code
    assert len(mocked_http.calls) == 0


def test_unknown_plan_returns_404_envelope(api):
    response = api.get(reverse("route-plan-detail", args=["00000000-0000-0000-0000-000000000000"]))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_openapi_schema_and_docs(api):
    assert api.get("/api/schema/").status_code == 200
    assert api.get("/api/docs/").status_code == 200


@pytest.mark.parametrize("path", ["/api/v1/route-plans/not-a-uuid/", "/api/v1/nope/"])
def test_unknown_api_path_returns_json_404(client, settings, path):
    settings.DEBUG = False
    response = client.get(path)
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not found."}}


def test_same_place_spelled_differently_is_rejected_before_routing(api, mocked_http):
    response = post(api, start="Austin, TX", finish="Austin Texas")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "same_location"
    assert len(mocked_http.calls) == 0


def test_rate_limit_cannot_be_dodged_with_a_forged_forwarded_for_header(api, monkeypatch, mocked_http):
    # DRF binds throttle settings when the view class is created, so patch the classes directly.
    monkeypatch.setattr(AnonRateThrottle, "rate", "2/min", raising=False)
    monkeypatch.setattr(RoutePlanCreateView, "throttle_classes", [AnonRateThrottle])
    statuses = [
        api.post(
            URL,
            {"start": "Nowhereville, TX", "finish": "Boston, MA"},
            format="json",
            HTTP_X_FORWARDED_FOR=f"10.0.0.{i}",
        ).status_code
        for i in range(4)
    ]
    assert statuses == [400, 400, 429, 429]
