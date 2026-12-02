"""Build data/us_places.csv from the US Census Gazetteer (public domain).

    python manage.py build_places                      # downloads the 2025 files (~2.5 MB)
    python manage.py build_places --place-zip a.zip --cousub-zip b.zip

The output is committed to the repository, so this only needs to run when refreshing the data.
"""

import csv
import io
import zipfile
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from planner.services.places import PLACES_CSV_FIELDS
from planner.services.text import CONTIGUOUS_STATES, census_keys

GAZETTEER = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/"
PLACE_ZIP = GAZETTEER + "2025_Gaz_place_national.zip"
COUSUB_ZIP = GAZETTEER + "2025_Gaz_cousubs_national.zip"
CDP_LSAD = "57"
# County subdivisions that are real towns (New England towns, townships, boroughs). Statistical
# areas such as "Pecos CCD" are skipped: their centre can be many miles from the town they're named after.
LOCAL_GOVERNMENT_WORDS = {"township", "town", "city", "borough", "village", "plantation", "municipality"}


def read_gazetteer(source: str) -> list[dict]:
    if source.startswith(("http://", "https://")):
        response = requests.get(source, timeout=60, headers={"User-Agent": settings.FUEL_PLANNER["HTTP_USER_AGENT"]})
        response.raise_for_status()
        payload = response.content
    else:
        payload = Path(source).read_bytes()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        (name,) = [n for n in archive.namelist() if n.endswith(".txt")]
        text = archive.read(name).decode("utf-8")
    rows = csv.DictReader(io.StringIO(text), delimiter="|")
    return [{k.strip(): (v or "").strip() for k, v in row.items()} for row in rows]


class Command(BaseCommand):
    help = "Build data/us_places.csv (towns of the lower 48 + DC with coordinates) from the Census Gazetteer."

    def add_arguments(self, parser):
        parser.add_argument("--place-zip", default=PLACE_ZIP, help="URL or path of the Gazetteer places zip")
        parser.add_argument("--cousub-zip", default=COUSUB_ZIP, help="URL or path of the county subdivisions zip")
        parser.add_argument("--output", default=str(settings.FUEL_PLANNER["PLACES_CSV"]))

    def handle(self, *args, **opts):
        places = [r for r in read_gazetteer(opts["place_zip"]) if r["USPS"] in CONTIGUOUS_STATES]
        cousubs = [r for r in read_gazetteer(opts["cousub_zip"]) if r["USPS"] in CONTIGUOUS_STATES]

        # Preference order matters when two entries share a lookup key: incorporated places,
        # then census-designated places, then the largest county subdivisions.
        places.sort(key=lambda r: r["LSAD"] == CDP_LSAD)
        place_keys = {(census_keys(r["NAME"], r["LSAD"])[0][0], r["USPS"]) for r in places}
        towns = [
            r
            for r in cousubs
            if r["NAME"].split()[-1].lower() in LOCAL_GOVERNMENT_WORDS
            and (census_keys(r["NAME"])[0][0], r["USPS"]) not in place_keys
        ]
        towns.sort(key=lambda r: (r["FUNCSTAT"] != "A", -float(r["ALAND"] or 0)))

        output = Path(opts["output"])
        with open(output, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(PLACES_CSV_FIELDS)
            for kind, rows in (("place", places), ("cousub", towns)):
                for r in rows:
                    writer.writerow([r["USPS"], r["NAME"], r.get("LSAD", ""), kind, r["INTPTLAT"], r["INTPTLONG"]])
        self.stdout.write(
            self.style.SUCCESS(f"Wrote {len(places)} places and {len(towns)} county subdivisions to {output}")
        )
