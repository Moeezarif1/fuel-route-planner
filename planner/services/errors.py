"""Domain errors. Each one maps to an HTTP status and a stable machine-readable code."""


class PlannerError(Exception):
    status_code = 400
    code = "invalid_request"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details


class LocationNotFound(PlannerError):
    code = "location_not_found"


class LocationOutsideCoverage(PlannerError):
    code = "location_outside_coverage"


class SameLocation(PlannerError):
    code = "same_location"


class RouteNotFound(PlannerError):
    status_code = 422
    code = "no_route"


class FuelGap(PlannerError):
    """A stretch of the route longer than the vehicle's range has no listed fuel station."""

    status_code = 422
    code = "fuel_gap"


class RoutingUnavailable(PlannerError):
    status_code = 502
    code = "routing_unavailable"


class GeocoderUnavailable(PlannerError):
    status_code = 502
    code = "geocoder_unavailable"


class StationsNotLoaded(PlannerError):
    status_code = 503
    code = "stations_not_loaded"
