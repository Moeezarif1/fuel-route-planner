import pytest

from planner.services.errors import GeocoderUnavailable, LocationNotFound, LocationOutsideCoverage
from planner.services.geocoding import GeocodeResult
from planner.services.locations import LocationResolver
from planner.services.places import get_place_index


class FakeGeocoder:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.queries = result, error, []

    def search(self, query):
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def resolver():
    return LocationResolver(get_place_index())


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Austin, TX", "Austin, TX"),
        ("austin,tx", "Austin, TX"),
        ("Dallas TX", "Dallas, TX"),
        ("Dallas, TX 75201", "Dallas, TX"),
        ("St. Louis, Missouri", "St. Louis, MO"),
        ("Washington, DC", "Washington, DC"),
        ("  New   York ,  NY ", "New York, NY"),
        ("Austin Texas", "Austin, TX"),
        ("Kansas City Missouri", "Kansas City, MO"),
        ("Albany New York 12207", "Albany, NY"),
        ("Washington District of Columbia", "Washington, DC"),
    ],
)
def test_city_state_resolves_offline(resolver, text, label):
    location = resolver.resolve(text)
    assert location.label == label
    assert location.source == "census"
    assert resolver.geocoding_calls == 0


def test_coordinates(resolver):
    location = resolver.resolve("30.2672, -97.7431")
    assert (location.lat, location.lng, location.source) == (30.2672, -97.7431, "coordinates")
    assert location.label.endswith(", TX")


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("43.6532,-79.3832", None),  # Toronto
        ("21.3069,-157.8583", None),  # Honolulu
        ("-74.0060,40.7128", "swapped"),  # New York with lng first: valid as a point in Antarctica
        ("Anchorage, AK", None),
        ("Toronto, ON", None),
    ],
)
def test_outside_coverage(resolver, text, hint):
    with pytest.raises(LocationOutsideCoverage) as exc:
        resolver.resolve(text)
    if hint:
        assert hint in exc.value.message


def test_swapped_coordinates_hint(resolver):
    with pytest.raises(LocationNotFound) as exc:
        resolver.resolve("-97.7431,30.2672")
    assert "swapped" in exc.value.message


@pytest.mark.parametrize("text", ["", "   ", "Nowhereville, TX", "91.0,10.0"])
def test_not_found_without_geocoder(resolver, text):
    with pytest.raises(LocationNotFound):
        resolver.resolve(text)


def test_free_text_uses_geocoder_once_then_cache():
    geocoder = FakeGeocoder(GeocodeResult(38.8977, -77.0365, "Washington, DC", "DC"))
    first = LocationResolver(get_place_index(), geocoder)
    location = first.resolve("1600 Pennsylvania Ave NW, Washington, DC 20500")
    assert (location.source, location.label, first.geocoding_calls) == ("nominatim", "Washington, DC", 1)

    second = LocationResolver(get_place_index(), geocoder)
    second.resolve("1600 Pennsylvania Ave NW, Washington, DC 20500")
    assert second.geocoding_calls == 0
    assert len(geocoder.queries) == 1


def test_geocoder_result_outside_coverage():
    geocoder = FakeGeocoder(GeocodeResult(61.2, -149.9, "Anchorage, AK", "AK"))
    with pytest.raises(LocationOutsideCoverage):
        LocationResolver(get_place_index(), geocoder).resolve("5th Avenue Mall, Anchorage")


def test_geocoder_no_result_and_failure():
    with pytest.raises(LocationNotFound):
        LocationResolver(get_place_index(), FakeGeocoder(None)).resolve("asdfghjkl")
    with pytest.raises(GeocoderUnavailable):
        LocationResolver(get_place_index(), FakeGeocoder(error=GeocoderUnavailable("down"))).resolve("qwerty st")
