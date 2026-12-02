import csv
import io
import json
import zipfile

import pytest
from django.core.management import call_command

from planner.management.commands.geocode_stations import choose_candidate, names_match
from planner.models import FuelStation
from planner.services.geocoding import GeocodeResult
from planner.services.station_index import get_station_index

RAW_HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


def write_zip(path, name, text):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, text)


def test_build_places_filters_and_orders(tmp_path):
    header = "USPS|GEOID|GEOIDFQ|ANSICODE|NAME|LSAD|FUNCSTAT|ALAND|AWATER|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG\n"
    places = header + (
        "TX|1|x|x|Austin city|25|A|1|0|1|0|30.3|-97.75\n"
        "TX|2|x|x|Pflugerville CDP|57|S|1|0|1|0|30.4|-97.6\n"
        "AK|3|x|x|Anchorage municipality|37|A|1|0|1|0|61.2|-149.9\n"
    )
    cousub_header = "USPS|GEOID|GEOIDFQ|ANSICODE|NAME|FUNCSTAT|ALAND|AWATER|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG\n"
    cousubs = cousub_header + (
        "NH|4|x|x|Hanover town|A|5|0|1|0|43.7|-72.2\n"
        "TX|5|x|x|Pecos CCD|S|9|0|1|0|31.5|-103.7\n"  # statistical area: skipped
        "TX|6|x|x|Austin town|A|9|0|1|0|30.0|-97.0\n"  # same name as a place in the state: skipped
    )
    write_zip(tmp_path / "p.zip", "places.txt", places)
    write_zip(tmp_path / "c.zip", "cousubs.txt", cousubs)
    out = tmp_path / "places.csv"
    call_command(
        "build_places",
        place_zip=str(tmp_path / "p.zip"),
        cousub_zip=str(tmp_path / "c.zip"),
        output=str(out),
        stdout=io.StringIO(),
    )
    rows = list(csv.DictReader(out.open()))
    assert [(r["state"], r["name"], r["kind"]) for r in rows] == [
        ("TX", "Austin city", "place"),
        ("TX", "Pflugerville CDP", "place"),
        ("NH", "Hanover town", "cousub"),
    ]


def test_geocode_stations_offline(tmp_path):
    raw = tmp_path / "prices.csv"
    raw.write_text(
        RAW_HEADER
        + '1,PILOT TRAVEL CENTER #1,"I-35, EXIT 1",Austin ,TX,100,3.50\n'
        + '1,PILOT #1,"I-35, EXIT 1",Austin,TX,100,3.40\n'  # same station, cheaper row
        + "2,Stuckeyâ€™s,US-1,Mc Kinney,TX,100,3.10\n"
        + "3,ESSO,HWY 1,Toronto,ON,200,1.50\n"  # Canada: dropped
        + '4,HAMLET STOP,"I-71, EXIT 28",Pendleton,KY,415,3.70\n'  # resolved from the cache
        + "5,LOST STOP,US-9,Nowhereville,TX,100,3.00\n"  # unresolvable offline
    )
    cache = tmp_path / "cache.json"
    cache.write_text(
        json.dumps(
            {
                "Pendleton|KY": [
                    {
                        "lat": 38.69,
                        "lng": -84.37,
                        "label": "Pendleton County",
                        "state": "KY",
                        "name": "Pendleton County",
                        "kind": "county",
                    }
                ],
                "Pendleton|KY|structured": [
                    {
                        "lat": 38.46,
                        "lng": -85.30,
                        "label": "Pendleton, KY",
                        "state": "KY",
                        "name": "Pendleton",
                        "kind": "hamlet",
                    }
                ],
            }
        )
    )
    out = tmp_path / "stations.csv"
    stdout = io.StringIO()
    call_command("geocode_stations", input=str(raw), output=str(out), cache=str(cache), offline=True, stdout=stdout)

    rows = {int(r["opis_id"]): r for r in csv.DictReader(out.open())}
    assert set(rows) == {1, 2, 4}
    assert rows[1]["price"] == "3.4" and rows[1]["price_rows"] == "2" and rows[1]["city"] == "Austin"
    assert rows[1]["name"] == "PILOT TRAVEL CENTER #1"  # longest of the equally common spellings
    assert rows[2]["name"] == "Stuckey's" and rows[2]["geo_source"] == "census_place"
    assert (rows[4]["geo_source"], float(rows[4]["lat"])) == ("nominatim", 38.46)  # the hamlet, not the county
    assert "Nowhereville, TX (1)" in stdout.getvalue()
    assert "outside the lower 48 (ON)" in stdout.getvalue()


def test_names_match_and_choose_candidate():
    assert names_match("Pryor", "Pryor Creek") and names_match("Pueblo Of Acoma", "Acoma Pueblo")
    assert not names_match("Knoxville", "Oxford")
    near_greene_county = (33.0, -87.8)
    candidates = [
        GeocodeResult(33.59, -85.90, "Knoxville", "AL", "Knoxville", "hamlet"),  # wrong Knoxville
        GeocodeResult(32.99, -87.79, "Knoxville", "AL", "Knoxville", "hamlet"),
        GeocodeResult(33.00, -87.80, "Knoxville Rd", "AL", "Knoxville Road", "road"),
        GeocodeResult(35.96, -83.92, "Knoxville, TN", "TN", "Knoxville", "city"),  # wrong state
    ]
    assert choose_candidate(candidates, "Knoxville", "AL", near_greene_county).lat == 32.99
    assert choose_candidate(candidates[3:], "Knoxville", "AL", None) is None


@pytest.mark.django_db
def test_load_stations_replaces_rows_and_refreshes_index(tmp_path):
    path = tmp_path / "stations.csv"
    path.write_text(
        "opis_id,name,address,city,state,rack_id,price,price_rows,lat,lng,geo_source\n"
        "1,A,addr,Austin,TX,1,3.1234,1,30.3,-97.7,census_place\n"
        "2,B,addr,Dallas,TX,1,3.2,2,32.8,-96.8,census_place\n"
    )
    call_command("load_stations", path=str(path), stdout=io.StringIO())
    assert FuelStation.objects.count() == 2
    index = get_station_index()
    assert len(index) == 2 and index.price.tolist() == [3.1234, 3.2]


@pytest.mark.django_db
def test_prune_route_plans():
    from datetime import timedelta

    from django.utils import timezone

    from planner.models import RoutePlan

    old, new = (
        RoutePlan.objects.create(start_query="a", finish_query="b", total_fuel_cost=1, distance_miles=1, result={})
        for _ in range(2)
    )
    RoutePlan.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))
    call_command("prune_route_plans", stdout=io.StringIO())
    assert list(RoutePlan.objects.values_list("pk", flat=True)) == [new.pk]
