from django.contrib import admin

from .models import FuelStation, RoutePlan


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("opis_id", "name", "city", "state", "price", "geo_source")
    list_filter = ("state", "geo_source")
    search_fields = ("name", "city", "address", "opis_id")


@admin.register(RoutePlan)
class RoutePlanAdmin(admin.ModelAdmin):
    list_display = ("id", "start_query", "finish_query", "distance_miles", "total_fuel_cost", "created_at")
    readonly_fields = ("result",)
