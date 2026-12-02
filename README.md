# Fuel Route Planner

A Django REST API that takes a start and finish anywhere in the contiguous United States and returns:

- the driving route, as GeoJSON and as a link to an interactive map;
- where to buy fuel along it, and how much at each stop, using the supplied price list;
- the total spent on fuel, for a vehicle with a 500-mile range at 10 miles per gallon.

Each new trip makes **one** call to a free routing API, and a repeated trip makes none. A new route takes about 1 s, nearly all of it the routing call. A cached route takes under 25 ms.

```http
POST /api/v1/route-plans/
{"start": "New York, NY", "finish": "Los Angeles, CA"}
```

| New York → Los Angeles (2,810 mi) | Stops | Fuel cost |
|---|---|---|
| Default plan (`stop_penalty_usd: 10`) | 6 | **$714.12** |
| Absolute cheapest (`stop_penalty_usd: 0`) | 10 | $711.47 |

Both plans include the fuel for driving from the route to each station and back.

The full response is in [docs/sample_response.json](docs/sample_response.json).

## Quick start

Requires Python 3.12 or newer, which Django 6.1 needs.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py load_stations      # 6,626 stations from data/stations_geocoded.csv, takes about 1 s
python manage.py runserver
```

Then:

- **Swagger UI:** http://127.0.0.1:8000/api/docs/
- **Postman:** import [docs/postman_collection.json](docs/postman_collection.json). It covers the main trip, a cached repeat, options, an address, the map, and each error case.
- **curl:**

  ```bash
  curl -s localhost:8000/api/v1/route-plans/ -H 'Content-Type: application/json' \
    -d '{"start": "Chicago, IL", "finish": "Houston, TX", "include_geometry": false}'
  ```

The response's `map_url` opens a Leaflet map of the route and stops.

You don't need an API key, and setup makes no network calls. Station coordinates are prepared in advance and committed to the repository (see [Data preparation](#data-preparation)).

With Docker: `docker build -t fuel-route-planner . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=change-me fuel-route-planner`. The image builds the database during the build and serves the app with gunicorn.

## API

### `POST /api/v1/route-plans/`

| Field | Default | Meaning |
|---|---|---|
| `start`, `finish` | required | `"City, ST"` (`"Austin, TX"`, `"Austin Texas"`, `"St. Louis, Missouri"`), `"lat,lng"` (`"30.2672,-97.7431"`), or a street address |
| `start_fuel_pct` | `100` | How full the tank is at the start |
| `corridor_miles` | `10` | Consider stations up to this far from the route (1–30) |
| `stop_penalty_usd` | `10` | Planning weight per stop; see [Choosing the stops](#choosing-the-stops). `0` gives the absolute cheapest plan. |
| `include_geometry` | `true` | Include the route line (about 3,000 points) in the response |

A successful request returns `201 Created` with a `Location` header. The body contains:

- **`summary`:** distance, detour miles, driving time, stop count, gallons bought, `total_fuel_cost`, average price, fuel used, starting fuel and fuel left at the finish.
- **`fuel_stops[]`:** for each stop, in route order:
  - `mile` (distance from the start) and `off_route_miles`;
  - `station` (OPIS id, name, address, city, state, coordinates);
  - `price_per_gallon`, `gallons`, `cost`, and `fuel_on_arrival_gallons` (in the tank on reaching the station, after the detour).
- **`assumptions`:** the vehicle and options used, plus plain-language notes.
- **`meta`:**
  - `routing_api_calls`, `route_cache_hit` and `geocoding_api_calls`;
  - `stations_in_corridor`, the number of candidate stations considered;
  - `timings_ms`, broken down by step.
- **`route.geometry`:** a GeoJSON `LineString`.
- **`url`** and **`map_url`:** links to the stored plan and its map.

Every stop's `cost` is rounded to the cent, and `total_fuel_cost` is their exact sum.

### `GET /api/v1/route-plans/{id}/` and `GET /api/v1/route-plans/{id}/map/`

These return a stored plan as JSON or as an HTML map. Neither one calls the routing API, because the route is stored with the plan.

### Errors

Every error uses the same format: `{"error": {"code", "message", "details"}}`.

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | The request body fails validation (`details` lists the fields) |
| 400 | `location_not_found` | A location can't be resolved |
| 400 | `location_outside_coverage` | A location is outside the lower 48 + DC, e.g. `"Toronto, ON"`, `"Anchorage, AK"`, or a point at sea |
| 400 | `same_location` | Start and finish resolve to the same place, e.g. `"Austin, TX"` and `"Austin Texas"` |
| 422 | `fuel_gap` | Part of the route has no station within reach. `details` gives the gap and the stations on either side. |
| 422 | `no_route` | OSRM finds no drivable route |
| 429 | `throttled` | More than 60 requests a minute from one client |
| 502 | `routing_unavailable`, `geocoder_unavailable` | Both routing servers, or the geocoder, failed or returned something unreadable |

For example, Seattle → Los Angeles returns 422. The price list has only 8 stations in California, all in the Imperial Valley, so after Halsey, OR there is no fuel for 876 miles.

## How it works

```
start, finish ──► resolve locations ──► one OSRM call ──► stations near the route ──► choose stops ──► store + respond
                  (offline Census       (cached; second    (KD-tree over the route     (greedy / DP)
                   list; Nominatim       server as          resampled to 1-mile
                   only for addresses)   fallback)          points: a few ms)
```

**Routing.** The route comes from the public [OSRM](https://project-osrm.org/) demo server. It needs no API key and returns distance, duration and full geometry in a single response. If that server fails, the same request goes to the FOSSGIS OSRM server. Routes are cached for 7 days in Django's file cache, keyed by coordinates, so a repeated trip makes no external calls. A response is decoded and checked before it is cached, and an unreadable one counts as a failure and goes to the fallback server. A test asserts exactly one HTTP call for a new trip and none for a repeat.

**Locations.** `"City, ST"` and `"lat,lng"` input is resolved in process from the Census town list, about 46,000 towns, with no network call. Only free-text addresses go to Nominatim, and its answers are cached for 30 days. A file lock keeps all worker processes on a host to one Nominatim request per second. Coordinates must be within 20 miles of a town in the lower 48, which rejects points in Canada or at sea. Swapped `lng,lat` input gets a hint in the error message.

**Stations near the route.** The route is resampled to evenly spaced points, about 3,000 of them (1 mile apart on long routes, closer on short ones). A KD-tree then finds the nearest route point to every station within `corridor_miles`. That point gives the station's mile marker and its distance off the route. New York → Los Angeles has 459 candidate stations within 10 miles.

### Choosing the stops

The tank holds 50 gallons, and the vehicle can buy any amount at a stop. A station `d` miles off the route costs a `2d`-mile round trip, but only if the truck stops there.

- **Exact gallons for a chosen set of stops (greedy).** Adding each chosen station's round trip to the distance turns the trip into a straight line. On that line the classic greedy rule is provably optimal:
  - at each stop, if a cheaper stop or the destination is within range, buy just enough to reach the first one;
  - otherwise, fill the tank.

  It runs in O(n) using a monotonic stack.
- **Which stations to stop at (dynamic programming).** This minimises fuel cost, detour fuel included, plus `stop_penalty_usd` × number of stops.
  - The state is each station and the fuel on reaching its point on the route, in whole miles from 0 to 500. A stop is allowed only if the truck can reach the station and the fuel fits in the tank.
  - A running minimum makes each station O(500), so a coast-to-coast trip takes about 10 ms with numpy.
  - The stops it chooses are then run through the greedy rule, so gallons are exact rather than rounded to a mile.
  - The DP rounds to whole miles, but it never rules out a feasible plan, and every plan is re-checked in exact miles. If a leg is within a fraction of a mile of the limit, it retries at a quarter mile, then falls back to the cheapest of a few plans that are guaranteed feasible.
- **Why the stop penalty.** The absolute cheapest plan makes several small top-ups. For New York → Los Angeles it stops 10 times to save $2.65 over the 6-stop default.
- **How it's verified.**
  - Hypothesis property tests check that every plan never runs dry (including on the way to a station), never overfills, and buys exactly what the route plus detours burn.
  - A brute-force test compares the DP's plan with every subset of stations on random small instances, detours included.

### Data preparation

The price list has no coordinates. Each station is placed at the centre of its town:

| Step | Result |
|---|---|
| Drop Canadian rows | 8,151 rows → 7,531 US rows |
| Merge repeated OPIS ids, keeping the lowest price | 6,626 stations; 568 ids appeared more than once, median price difference $0.07 |
| Match the town against the [Census 2025 Gazetteer](https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html) | 6,439 stations (97.2%) |
| Look up the remaining 141 towns with Nominatim (one-off, cached in [data/geocode_cache.json](data/geocode_cache.json)) | 187 stations |

Matching towns to Census names requires a few rules:

- **Abbreviations:** "ST LOUIS" is matched to "St. Louis city", and "Mc Kinney" to "McKinney".
- **Consolidated cities:** "Macon" is matched to "Macon-Bibb County".
- **Unusual official names:** "Pecos" is matched to "Town of Pecos city".

For the Nominatim lookups:

- A settlement whose name matches is preferred over a county or a road.
- When several towns share a name, the one nearest the other stations on the same fuel rack wins. This puts "Knoxville, AL" at I-20/59 exit 52 rather than at the other Knoxville, AL, 120 miles away.

To rebuild the data:

```bash
python manage.py build_places       # downloads the Census files (~2.5 MB) and writes data/us_places.csv
python manage.py geocode_stations   # writes data/stations_geocoded.csv; add --offline to use only the cache
python manage.py load_stations
```

## Performance

These are measured locally with the Django dev server. The first two rows include the single OSRM call.

| Request | Time |
|---|---|
| New trip, Miami → Seattle (3,304 mi) | 1.10 s (OSRM 1.08 s; everything else 20 ms) |
| New trip, Dallas → Atlanta (779 mi) | 0.67 s (OSRM 0.65 s) |
| Cached trip, New York → Los Angeles (2,810 mi) | 21–24 ms |
| Cached trip, Dallas → Atlanta | 12 ms |

The town list and station index load when the process starts, in about 1 s. After that, a request spends:

- about 0.1 ms resolving locations;
- 1–8 ms finding stations near the route;
- 3–10 ms choosing stops;
- a few ms saving the plan.

## Assumptions and limitations

- **Starting fuel.** The vehicle starts with a full tank by default (`start_fuel_pct`). `total_fuel_cost` is the money spent at stops, so fuel already in the tank isn't charged.
- **Station locations.** Stations sit at their town's centre, so `mile` and `off_route_miles` are approximate.
  - A 10-mile corridor allows for this, since a highway truck stop is usually within a few miles of the town's centre.
  - Detours are measured as straight lines to the town centre. That tends to overstate them for stations at highway exits, which errs on the side of not running dry.
- **No reserve.** A plan may reach a station with an empty tank, because that is cheapest. A real fleet would plan with a reserve, which would mean planning with a slightly shorter range.
- **Prices and coverage.** Each station's price is its lowest listed price. Coverage follows the price list: very few stations in California, Oregon and New England, so some trips there return `fuel_gap`.
- **Public services.** The OSRM and Nominatim public servers have no service guarantee. The API caches results, stays within their usage policies (an identifying User-Agent and at most 1 Nominatim request per second), and limits each client to 60 requests per minute. For production, run your own OSRM, or set `OSRM_BASE_URLS` to a paid provider with an OSRM-compatible API.
- **Stored plans.** Plans are kept so they can be fetched and mapped. They contain the start and finish text, and anyone with a plan's unguessable id can read it. `python manage.py prune_route_plans` deletes plans older than `ROUTE_PLAN_RETENTION_DAYS` (default 30); run it daily.
- **Deployment.** Behind a proxy, set `NUM_PROXIES` so rate limiting uses the real client IP. With a forged `X-Forwarded-For` header, a client can't get around the limit. Set `USE_X_FORWARDED_PROTO` behind a TLS proxy so links are `https`.

## Development

```bash
pip install -r requirements-dev.txt
pytest                 # 133 tests, about 6 s, no network (HTTP is mocked with a recorded OSRM response)
ruff check . && ruff format --check .
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs ruff, Django's system and migration checks, OpenAPI schema validation, and the tests. All settings come from environment variables; see [.env.example](.env.example).

```
config/                       settings, urls, wsgi (loads the indexes at startup)
planner/
  api/                        DRF views, serializers, error format
  services/
    planner.py                runs the request: locations → route → stations near the route → stops → response
    optimizer.py              stop-penalty DP with detours, exact greedy for a chosen set of stops
    routing.py                OSRM client: one call, fallback server, cache
    station_index.py          stations as numpy arrays + KD-tree search along the route
    locations.py, places.py   parsing "City, ST" / "lat,lng" / addresses, Census town lookup
    geo.py                    vectorised polyline decoding, haversine, resampling
    geocoding.py, text.py     Nominatim client, place-name normalisation
  management/commands/        build_places, geocode_stations, load_stations, prune_route_plans
  templates/planner/map.html  Leaflet map
  tests/
data/                         price list (as supplied) and derived, committed data
docs/                         Postman collection, sample response
```

## Credits

- **Routing:** [OSRM](https://project-osrm.org/) public servers (project-osrm.org and FOSSGIS).
- **Map data and geocoding:** © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL), via Nominatim and map tiles.
- **Town locations:** U.S. Census Bureau Gazetteer files (public domain).
- **Map display:** [Leaflet](https://leafletjs.com/).
