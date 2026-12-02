from django.conf import settings
from rest_framework import serializers

_DEFAULTS = settings.FUEL_PLANNER


class RoutePlanRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200,
        help_text='"City, ST" (e.g. "Austin, TX"), "lat,lng" (e.g. "30.2672,-97.7431"), or a US street address.',
    )
    finish = serializers.CharField(max_length=200, help_text="Same formats as start.")
    start_fuel_pct = serializers.FloatField(
        required=False,
        default=_DEFAULTS["DEFAULT_START_FUEL_PCT"],
        min_value=0,
        max_value=100,
        help_text="How full the tank is at the start, in percent. Default: full.",
    )
    corridor_miles = serializers.FloatField(
        required=False,
        default=_DEFAULTS["DEFAULT_CORRIDOR_MILES"],
        min_value=1,
        max_value=30,
        help_text="Consider stations up to this many miles from the route.",
    )
    stop_penalty_usd = serializers.FloatField(
        required=False,
        default=_DEFAULTS["DEFAULT_STOP_PENALTY_USD"],
        min_value=0,
        max_value=1000,
        help_text="Planning weight per stop: the plan may spend up to this much extra fuel money to save a stop. "
        "0 gives the absolute cheapest plan, which can include many small top-ups.",
    )
    include_geometry = serializers.BooleanField(
        required=False, default=True, help_text="Include the route line (GeoJSON) in the response."
    )

    def validate(self, attrs):
        if " ".join(attrs["start"].split()).lower() == " ".join(attrs["finish"].split()).lower():
            raise serializers.ValidationError({"finish": "Finish must be different from start."})
        return attrs


# --- Response shapes (used for the OpenAPI schema) ---


class LocationSerializer(serializers.Serializer):
    query = serializers.CharField()
    label = serializers.CharField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    source = serializers.ChoiceField(choices=["coordinates", "census", "nominatim"])


class StationSerializer(serializers.Serializer):
    opis_id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()


class FuelStopSerializer(serializers.Serializer):
    seq = serializers.IntegerField()
    mile = serializers.FloatField(help_text="Distance from the start along the route.")
    off_route_miles = serializers.FloatField(help_text="Approximate distance of the station from the route.")
    station = StationSerializer()
    price_per_gallon = serializers.FloatField()
    gallons = serializers.FloatField()
    cost = serializers.FloatField()
    fuel_on_arrival_gallons = serializers.FloatField()


class SummarySerializer(serializers.Serializer):
    distance_miles = serializers.FloatField()
    detour_miles = serializers.FloatField(help_text="Round trips from the route to the chosen stations.")
    duration_hours = serializers.FloatField()
    fuel_stops = serializers.IntegerField()
    gallons_purchased = serializers.FloatField()
    total_fuel_cost = serializers.FloatField(help_text="USD spent at the fuel stops.")
    average_price_per_gallon = serializers.FloatField(allow_null=True)
    fuel_used_gallons = serializers.FloatField(help_text="Route plus detours, at the vehicle's mpg.")
    starting_fuel_gallons = serializers.FloatField()
    fuel_left_at_finish_gallons = serializers.FloatField()


class AssumptionsSerializer(serializers.Serializer):
    vehicle_range_miles = serializers.FloatField()
    miles_per_gallon = serializers.FloatField()
    tank_gallons = serializers.FloatField()
    start_fuel_pct = serializers.FloatField()
    corridor_miles = serializers.FloatField()
    stop_penalty_usd = serializers.FloatField()
    notes = serializers.ListField(child=serializers.CharField())


class MetaSerializer(serializers.Serializer):
    routing_api_calls = serializers.IntegerField(help_text="HTTP calls made to the routing API for this request.")
    route_cache_hit = serializers.BooleanField()
    geocoding_api_calls = serializers.IntegerField()
    routing_server = serializers.CharField()
    stations_in_corridor = serializers.IntegerField()
    timings_ms = serializers.DictField(child=serializers.FloatField())


class RouteSerializer(serializers.Serializer):
    geometry = serializers.JSONField(help_text="GeoJSON LineString, [lng, lat] pairs.")


class RoutePlanSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    url = serializers.URLField()
    map_url = serializers.URLField(help_text="Interactive map of the route and fuel stops.")
    created_at = serializers.DateTimeField()
    start = LocationSerializer()
    finish = LocationSerializer()
    summary = SummarySerializer()
    fuel_stops = FuelStopSerializer(many=True)
    assumptions = AssumptionsSerializer()
    meta = MetaSerializer()
    route = RouteSerializer(required=False)


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(required=False)


class ErrorSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()
