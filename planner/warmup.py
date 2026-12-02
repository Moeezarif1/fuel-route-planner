"""Load the in-memory indexes at process start, so the first request doesn't pay for it (~1 s)."""

import logging

from django.db import DatabaseError

logger = logging.getLogger(__name__)


def warm_up() -> None:
    from planner.services.errors import StationsNotLoaded
    from planner.services.places import get_place_index
    from planner.services.station_index import get_station_index

    get_place_index()
    try:
        get_station_index()
    except (StationsNotLoaded, DatabaseError) as exc:  # not migrated/loaded yet: the API will say so
        logger.warning("Station index not warmed: %s", exc)
