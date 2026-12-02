"""Load data/stations_geocoded.csv into the FuelStation table (replaces existing rows).

python manage.py load_stations
"""

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from planner.models import FuelStation
from planner.services.station_index import invalidate_station_index


def load_stations(path: Path) -> int:
    with open(path, newline="", encoding="utf-8") as f:
        stations = [
            FuelStation(
                opis_id=int(row["opis_id"]),
                name=row["name"],
                address=row["address"],
                city=row["city"],
                state=row["state"],
                rack_id=int(row["rack_id"]),
                price=row["price"],
                price_rows=int(row["price_rows"]),
                lat=float(row["lat"]),
                lng=float(row["lng"]),
                geo_source=row["geo_source"],
            )
            for row in csv.DictReader(f)
        ]
    with transaction.atomic():
        FuelStation.objects.all().delete()
        FuelStation.objects.bulk_create(stations, batch_size=1000)
    invalidate_station_index()
    return len(stations)


class Command(BaseCommand):
    help = "Load geocoded fuel stations into the database."

    def add_arguments(self, parser):
        parser.add_argument("--path", default=str(settings.FUEL_PLANNER["STATIONS_CSV"]))

    def handle(self, *args, **opts):
        count = load_stations(Path(opts["path"]))
        self.stdout.write(self.style.SUCCESS(f"Loaded {count} fuel stations."))
