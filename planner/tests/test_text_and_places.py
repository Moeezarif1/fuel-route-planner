import pytest

from planner.services.places import get_place_index
from planner.services.text import census_display_name, census_keys, fix_mojibake, normalize, state_code


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("St. Louis", "saint louis"),
        ("ST LOUIS", "saint louis"),
        ("Mc Calla", "mccalla"),
        ("N Little Rock", "north little rock"),
        ("Ft Worth", "fort worth"),
        ("Mt. Vernon", "mount vernon"),
        ("Winston-Salem", "winston salem"),
        ("Española", "espanola"),
        ("  Big   Cabin ", "big cabin"),
        ("W", "w"),  # a lone compass letter is not expanded
    ],
)
def test_normalize(raw, key):
    assert normalize(raw) == key


@pytest.mark.parametrize(
    ("census", "display"),
    [
        ("Los Angeles city", "Los Angeles"),
        ("Town of Pecos city", "Pecos"),
        ("Indianapolis city (balance)", "Indianapolis"),
        ("Athens-Clarke County unified government (balance)", "Athens-Clarke County"),
        ("Abanda CDP", "Abanda"),
        ("Georgetown town", "Georgetown"),
        ("Princeton", "Princeton"),
    ],
)
def test_census_display_name(census, display):
    assert census_display_name(census) == display


def test_census_keys_cover_common_spellings():
    assert "pecos" in dict(census_keys("Town of Pecos city", "25"))
    assert "macon" in dict(census_keys("Macon-Bibb County", "00"))
    assert "nashville" in dict(census_keys("Nashville-Davidson metropolitan government (balance)", "00"))
    assert "boise" in dict(census_keys("Boise City city", "25"))
    assert "deforest" in dict(census_keys("De Forest village", "47"))
    # A hyphenated ordinary city is not split.
    assert "winston" not in dict(census_keys("Winston-Salem city", "25"))


@pytest.mark.parametrize(
    ("text", "code"),
    [("TX", "TX"), ("tx", "TX"), ("Texas", "TX"), ("new york", "NY"), ("D.C.", "DC"), ("XX", None), ("Ontario", None)],
)
def test_state_code(text, code):
    assert state_code(text) == code


def test_fix_mojibake():
    assert fix_mojibake("Stuckeyâ€™s Travel Center") == "Stuckey's Travel Center"
    assert fix_mojibake("Plain name") == "Plain name"


@pytest.mark.parametrize(
    ("city", "state", "lat", "lng"),
    [
        ("St. Louis", "MO", 38.6, -90.2),
        ("Saint Louis", "MO", 38.6, -90.2),
        ("Pecos", "TX", 31.4, -103.5),
        ("Macon", "GA", 32.8, -83.7),
        ("Nashville", "TN", 36.2, -86.8),
        ("De Forest", "WI", 43.2, -89.3),
        ("DeForest", "WI", 43.2, -89.3),
        ("New York", "NY", 40.7, -73.9),
        ("Hanover", "NH", 43.7, -72.2),  # a New England town (county subdivision)
    ],
)
def test_place_lookup(city, state, lat, lng):
    place = get_place_index().lookup(city, state)
    assert place is not None
    assert place.state == state
    assert abs(place.lat - lat) < 0.25 and abs(place.lng - lng) < 0.25


def test_place_lookup_miss():
    assert get_place_index().lookup("Nowhereville", "TX") is None
    assert get_place_index().lookup("Austin", "XX") is None


def test_nearest_place():
    place, miles = get_place_index().nearest(30.2672, -97.7431)  # downtown Austin
    assert miles < 10
    assert place.state == "TX"
