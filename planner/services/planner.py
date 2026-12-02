"""Plan a trip: resolve the two locations, fetch one route, find the stations along it, choose stops."""

import time
from dataclasses import dataclass

import numpy as np
from django.conf import settings

from .errors import FuelGap, SameLocation
from .geo import haversine_miles, resample
from .geocoding import NominatimGeocoder
from .locations import LocationResolver
from .optimizer import FuelPlan, NoFeasiblePlan, Vehicle, plan_with_stop_penalty
from .places import PlaceIndex, get_place_index
from .routing import Route, get_route
from .station_index import Corridor, StationIndex, get_station_index

# Route geometry is resampled to evenly spaced points: about 3,000 for a long trip (also the
# resolution of mile markers and off-route distances), and down to every 0.1 mile for a short one.
_MAX_ROUTE_POINTS = 3000
_MIN_STEP_MILES = 0.1
_MAX_STEP_MILES = 1.0


@dataclass(frozen=True)
class PlanOptions:
    start_fuel_pct: float
    corridor_miles: float
    stop_penalty_usd: float

    @classmethod
    def defaults(cls, **overrides) -> "PlanOptions":
        conf = settings.FUEL_PLANNER
        values = {
            "start_fuel_pct": conf["DEFAULT_START_FUEL_PCT"],
            "corridor_miles": conf["DEFAULT_CORRIDOR_MILES"],
            "stop_penalty_usd": conf["DEFAULT_STOP_PENALTY_USD"],
        }
        return cls(**(values | {k: v for k, v in overrides.items() if v is not None}))


class _Stopwatch:
    def __init__(self):
        self.started = self.last = time.perf_counter()
        self.laps: dict[str, float] = {}

    def lap(self, name: str) -> None:
        now = time.perf_counter()
        self.laps[name] = round((now - self.last) * 1000, 1)
        self.last = now

    def total(self) -> float:
        return round((time.perf_counter() - self.started) * 1000, 1)


def plan_trip(start: str, finish: str, options: PlanOptions) -> dict:
    """Compute a plan and return the response body (without the id/links added by the API layer)."""
    clock = _Stopwatch()
    conf = settings.FUEL_PLANNER
    vehicle = Vehicle(conf["TANK_RANGE_MILES"], conf["MILES_PER_GALLON"])
    places = get_place_index()
    geocoder = NominatimGeocoder.from_settings() if conf["GEOCODER_FALLBACK"] else None
    resolver = LocationResolver(places, geocoder)
    origin, destination = resolver.resolve(start), resolver.resolve(finish)
    if haversine_miles(*origin.point, *destination.point) < 0.1:
        raise SameLocation(f"'{start}' and '{finish}' are the same place.", start=origin.label)
    clock.lap("locations")

    stations = get_station_index()  # before routing: a missing-data error shouldn't cost a routing call
    lookup = get_route(origin.point, destination.point)
    route = lookup.route
    clock.lap("routing")

    step = min(max(route.distance_miles / _MAX_ROUTE_POINTS, _MIN_STEP_MILES), _MAX_STEP_MILES)
    points, miles = resample(route.geometry, step, route.distance_miles)
    corridor = stations.along_route(points, miles, options.corridor_miles)
    clock.lap("corridor_search")

    start_range = vehicle.range_miles * options.start_fuel_pct / 100.0
    prices = stations.price[corridor.station]
    try:
        plan = plan_with_stop_penalty(
            corridor.mile,
            prices,
            route.distance_miles,
            vehicle,
            start_range,
            options.stop_penalty_usd,
            offsets=corridor.off_route,
        )
    except NoFeasiblePlan as exc:
        raise _fuel_gap_error(exc, corridor, stations, points, miles, places, vehicle, start_range) from None
    clock.lap("optimizer")

    stops = _stops(plan, corridor, stations)
    return {
        "start": origin.as_dict(),
        "finish": destination.as_dict(),
        "summary": _summary(stops, plan, route, vehicle, start_range),
        "fuel_stops": stops,
        "assumptions": _assumptions(vehicle, options),
        "meta": {
            "routing_api_calls": lookup.api_calls,
            "route_cache_hit": lookup.cache_hit,
            "geocoding_api_calls": resolver.geocoding_calls,
            "routing_server": route.source,
            "stations_in_corridor": len(corridor),
            "timings_ms": clock.laps | {"total": clock.total()},
        },
        "route": {"geometry": _geojson(points)},
    }


def _stops(plan: FuelPlan, corridor: Corridor, stations: StationIndex) -> list[dict]:
    stops = []
    for seq, purchase in enumerate(plan.purchases, start=1):
        record = stations.records[corridor.station[purchase.index]]
        gallons = round(purchase.gallons, 3)
        stops.append(
            {
                "seq": seq,
                "mile": round(purchase.mile, 1),
                "off_route_miles": round(float(corridor.off_route[purchase.index]), 1),
                "station": {
                    "opis_id": record["opis_id"],
                    "name": record["name"],
                    "address": record["address"],
                    "city": record["city"],
                    "state": record["state"],
                    "lat": round(record["lat"], 6),
                    "lng": round(record["lng"], 6),
                },
                "price_per_gallon": round(purchase.price, 4),
                "gallons": gallons,
                "cost": round(gallons * purchase.price, 2),
                "fuel_on_arrival_gallons": round(purchase.arrival_fuel_gallons, 2),
            }
        )
    return stops


def _summary(stops: list[dict], plan: FuelPlan, route: Route, vehicle: Vehicle, start_range: float) -> dict:
    gallons = round(sum(s["gallons"] for s in stops), 3)
    cost = round(sum(s["cost"] for s in stops), 2)  # what you'd pay, stop by stop
    used = (route.distance_miles + plan.detour_miles) / vehicle.mpg
    start_gallons = start_range / vehicle.mpg
    return {
        "distance_miles": round(route.distance_miles, 1),
        "detour_miles": round(plan.detour_miles, 1),
        "duration_hours": round(route.duration_seconds / 3600, 2),
        "fuel_stops": len(stops),
        "gallons_purchased": gallons,
        "total_fuel_cost": cost,
        "average_price_per_gallon": round(cost / gallons, 4) if gallons else None,
        "fuel_used_gallons": round(used, 2),
        "starting_fuel_gallons": round(start_gallons, 2),
        "fuel_left_at_finish_gallons": round(max(start_gallons + gallons - used, 0.0), 2),
    }


def _assumptions(vehicle: Vehicle, options: PlanOptions) -> dict:
    return {
        "vehicle_range_miles": vehicle.range_miles,
        "miles_per_gallon": vehicle.mpg,
        "tank_gallons": vehicle.tank_gallons,
        "start_fuel_pct": options.start_fuel_pct,
        "corridor_miles": options.corridor_miles,
        "stop_penalty_usd": options.stop_penalty_usd,
        "notes": [
            "Total fuel cost is the money spent at the fuel stops; "
            "fuel already in the tank at the start is not charged.",
            "Stations are placed at the centre of their town (the price list has no coordinates), "
            "so mile markers and off-route distances are approximate.",
            "Each stop includes the round trip from the route to the station and back (2 x off_route_miles): "
            "the plan never runs dry on the way to a station, and the fuel for detours is bought and counted.",
            "Each station's price is the lowest retail price listed for it in the supplied price file.",
            "stop_penalty_usd is a planning weight, not money spent: it trades a little fuel cost for fewer "
            "stops. Set it to 0 for the absolute cheapest plan.",
        ],
    }


def _geojson(points: np.ndarray) -> dict:
    return {"type": "LineString", "coordinates": np.round(points[:, ::-1], 5).tolist()}


def _fuel_gap_error(
    exc: NoFeasiblePlan,
    corridor: Corridor,
    stations: StationIndex,
    points: np.ndarray,
    miles: np.ndarray,
    places: PlaceIndex,
    vehicle: Vehicle,
    start_range: float,
) -> FuelGap:
    gap = exc.gap

    def where(mile: float) -> str:
        i = int(np.clip(np.searchsorted(miles, mile), 0, len(points) - 1))
        place, distance = places.nearest(*points[i])
        return place.label if distance < 10 else f"near {place.label}"

    def station(index: int | None) -> dict | None:
        if index is None:
            return None
        record = stations.records[corridor.station[index]]
        return {k: record[k] for k in ("opis_id", "name", "city", "state")} | {
            "mile": round(float(corridor.mile[index]), 1)
        }

    starts_at_origin = gap.from_index is None
    available = start_range if starts_at_origin else vehicle.range_miles
    message = (
        f"No fuel station within reach between mile {gap.from_mile:.0f} ({where(gap.from_mile)}) and mile "
        f"{gap.to_mile:.0f} ({where(gap.to_mile)}), {gap.miles:.0f} miles; "
        f"{available:.0f} miles of fuel are available there."
    )
    if starts_at_origin and start_range < vehicle.range_miles:
        message += " Try a higher start_fuel_pct."
    elif not starts_at_origin:
        message += " Try a wider corridor_miles, or a different route."
    return FuelGap(
        message,
        gap_from_mile=round(gap.from_mile, 1),
        gap_to_mile=round(gap.to_mile, 1),
        gap_miles=round(gap.miles, 1),
        last_station_before_gap=station(gap.from_index),
        first_station_after_gap=station(gap.to_index),
    )
