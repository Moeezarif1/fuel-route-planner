"""Clean the raw fuel price list and give every US station coordinates.

    python manage.py geocode_stations            # Census lookup, then Nominatim for the remaining towns
    python manage.py geocode_stations --offline  # Census lookup + cached Nominatim answers only

Steps:
  1. Tidy text (whitespace, mis-decoded characters) and drop Canadian stations.
  2. Merge the rows that repeat an OPIS station id, keeping the lowest price.
  3. Locate each station's town in the Census gazetteer (~97% of stations).
  4. Look up the remaining ~140 towns with Nominatim (one request per second). Every raw answer is
     cached in data/geocode_cache.json, which is committed, so re-runs need no network.
     Among the candidates, a settlement whose name matches wins over a county or a road; when several
     towns share the name, the one nearest the other stations on the same fuel rack (supply terminal) wins.
"""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from planner.services.errors import GeocoderUnavailable
from planner.services.geo import haversine_miles
from planner.services.geocoding import GeocodeResult, NominatimGeocoder
from planner.services.places import PlaceIndex
from planner.services.text import CONTIGUOUS_STATES, clean, normalize

STATION_CSV_FIELDS = [
    "opis_id",
    "name",
    "address",
    "city",
    "state",
    "rack_id",
    "price",
    "price_rows",
    "lat",
    "lng",
    "geo_source",
]
_IGNORED_WORDS = {"of", "the", "county"}


def merge_station_rows(rows: list[dict]) -> dict:
    """One station from all rows sharing an OPIS id (they differ only in price and name spelling)."""
    names = Counter(row["name"] for row in rows)
    name = max(names, key=lambda n: (names[n], len(n)))  # most common spelling, then the most descriptive
    first = rows[0]
    return {
        "opis_id": first["opis_id"],
        "name": name,
        "address": first["address"],
        "city": first["city"],
        "state": first["state"],
        "rack_id": first["rack_id"],
        "price": min(row["price"] for row in rows),
        "price_rows": len(rows),
    }


def read_stations(path: Path) -> tuple[list[dict], Counter]:
    skipped: Counter = Counter()
    by_id: dict[int, list[dict]] = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            row = {
                "opis_id": int(raw["OPIS Truckstop ID"]),
                "name": clean(raw["Truckstop Name"]),
                "address": clean(raw["Address"]),
                "city": clean(raw["City"]),
                "state": clean(raw["State"]).upper(),
                "rack_id": int(raw["Rack ID"]),
                "price": float(raw["Retail Price"]),
            }
            if row["state"] not in CONTIGUOUS_STATES:
                skipped[f"outside the lower 48 ({row['state']})"] += 1
                continue
            if not row["price"] > 0:
                skipped["no price"] += 1
                continue
            by_id[row["opis_id"]].append(row)
    return [merge_station_rows(rows) for _, rows in sorted(by_id.items())], skipped


def names_match(town: str, candidate: str) -> bool:
    a = set(normalize(town).split()) - _IGNORED_WORDS
    b = set(normalize(candidate).split()) - _IGNORED_WORDS
    return bool(a) and bool(b) and (a <= b or b <= a)  # "Pryor" ~ "Pryor Creek", "Pueblo Of Acoma" ~ "Acoma Pueblo"


def choose_candidate(
    candidates: list[GeocodeResult], town: str, state: str, near: tuple[float, float] | None
) -> GeocodeResult | None:
    """Best Nominatim answer for a station town, or None if nothing credible was found."""
    scored = []
    for c in candidates:
        if c.state != state:
            continue
        matches = names_match(town, c.name)
        rank = 0 if (c.is_settlement and matches) else 1 if matches else None
        if rank is None:
            continue
        distance = float(haversine_miles(c.lat, c.lng, *near)) if near else 0.0
        scored.append((rank, distance, c))
    return min(scored, key=lambda s: s[:2])[2] if scored else None


class Command(BaseCommand):
    help = "Clean, de-duplicate and geocode the fuel price CSV into data/stations_geocoded.csv."

    def add_arguments(self, parser):
        data = Path(settings.DATA_DIR)
        parser.add_argument("--input", default=str(data / "fuel-prices.csv"))
        parser.add_argument("--output", default=str(settings.FUEL_PLANNER["STATIONS_CSV"]))
        parser.add_argument("--cache", default=str(data / "geocode_cache.json"))
        parser.add_argument("--offline", action="store_true", help="never call Nominatim; use the cache only")

    def handle(self, *args, **opts):
        stations, skipped = read_stations(Path(opts["input"]))
        places = PlaceIndex.from_csv(settings.FUEL_PLANNER["PLACES_CSV"])

        # Pass 1: the Census gazetteer.
        pending = []
        for station in stations:
            place = places.lookup(station["city"], station["state"])
            if place:
                station.update(lat=place.lat, lng=place.lng, geo_source=f"census_{place.kind}")
            else:
                pending.append(station)

        # Pass 2: Nominatim for the rest, disambiguated by where the same rack's other stations are.
        by_rack = defaultdict(list)
        for s in stations:
            if "lat" in s:
                by_rack[s["rack_id"]].append((s["lat"], s["lng"]))
        rack_centre = {rack: tuple(np.median(np.array(pts), axis=0)) for rack, pts in by_rack.items()}

        cache_path = Path(opts["cache"])
        cache: dict[str, list[dict]] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
        geocoder = None if opts["offline"] else NominatimGeocoder.from_settings()
        unresolved: Counter = Counter()
        try:
            for station in pending:
                town, state = station["city"], station["state"]
                near = rack_centre.get(station["rack_id"])
                key = f"{town}|{state}"
                if key not in cache and geocoder:
                    self.stdout.write(f"  Nominatim: {town}, {state}")
                    cache[key] = [_to_dict(r) for r in geocoder.search_all(f"{town}, {CONTIGUOUS_STATES[state]}")]
                candidates = [GeocodeResult(**c) for c in cache.get(key, [])]
                best = choose_candidate(candidates, town, state, near)
                if best is None or not best.is_settlement:
                    # Free-text search sometimes ranks the county above a hamlet of the same name;
                    # a structured city= search finds the hamlet ("Pendleton, KY" is in Henry County).
                    skey = f"{key}|structured"
                    if skey not in cache and geocoder:
                        self.stdout.write(f"  Nominatim (structured): {town}, {state}")
                        found = geocoder.search_all(city=town, state=CONTIGUOUS_STATES[state])
                        cache[skey] = [_to_dict(r) for r in found]
                    candidates += [GeocodeResult(**c) for c in cache.get(skey, [])]
                    best = choose_candidate(candidates, town, state, near)
                if best is None:
                    unresolved[f"{town}, {state}"] += 1
                    continue
                station.update(lat=best.lat, lng=best.lng, geo_source="nominatim")
        except GeocoderUnavailable as exc:
            raise CommandError(f"{exc} Progress is saved; re-run to continue, or use --offline.") from exc
        finally:
            cache_path.write_text(json.dumps(dict(sorted(cache.items())), indent=1) + "\n")

        located = [s for s in stations if "lat" in s]
        with open(opts["output"], "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=STATION_CSV_FIELDS)
            writer.writeheader()
            writer.writerows(located)

        for reason, count in sorted(skipped.items()):
            self.stdout.write(f"Skipped {count} rows: {reason}")
        if unresolved:
            towns = ", ".join(f"{town} ({n})" for town, n in unresolved.most_common())
            self.stdout.write(self.style.WARNING(f"No coordinates for {sum(unresolved.values())} stations: {towns}"))
        sources = Counter(s["geo_source"] for s in located)
        breakdown = ", ".join(f"{source} {n}" for source, n in sources.most_common())
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(located)} stations to {opts['output']} ({breakdown})"))


def _to_dict(result: GeocodeResult) -> dict:
    return {
        "lat": result.lat,
        "lng": result.lng,
        "label": result.label,
        "state": result.state,
        "name": result.name,
        "kind": result.kind,
    }
