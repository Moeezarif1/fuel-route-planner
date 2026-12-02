from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from .models import RoutePlan


@require_GET
def route_plan_map(request, pk):
    """Interactive Leaflet map of a stored plan (no routing call: the geometry is stored with the plan)."""
    plan = get_object_or_404(RoutePlan, pk=pk)
    return render(request, "planner/map.html", {"plan": plan})
