import uuid

from django.db import models


class FuelStation(models.Model):
    class GeoSource(models.TextChoices):
        CENSUS_PLACE = "census_place", "Census place (town centre)"
        CENSUS_COUSUB = "census_cousub", "Census county subdivision"
        NOMINATIM = "nominatim", "OpenStreetMap Nominatim"

    opis_id = models.PositiveIntegerField(unique=True, help_text="OPIS truck stop id")
    name = models.CharField(max_length=128)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=64)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.PositiveIntegerField(help_text="OPIS rack (supply terminal) id")
    price = models.DecimalField(max_digits=8, decimal_places=5, help_text="Lowest listed retail price, USD/gal")
    price_rows = models.PositiveSmallIntegerField(default=1, help_text="Rows for this station in the source CSV")
    lat = models.FloatField()
    lng = models.FloatField()
    geo_source = models.CharField(max_length=16, choices=GeoSource.choices)

    class Meta:
        ordering = ["opis_id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state})"


class RoutePlan(models.Model):
    """A computed plan, kept so it can be fetched again or drawn on a map without re-routing."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    start_query = models.CharField(max_length=200)
    finish_query = models.CharField(max_length=200)
    total_fuel_cost = models.DecimalField(max_digits=10, decimal_places=2)
    distance_miles = models.FloatField()
    result = models.JSONField()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.start_query} -> {self.finish_query} (${self.total_fuel_cost})"
