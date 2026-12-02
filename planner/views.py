from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views import defaults
from django.views.decorators.http import require_GET

from .models import RoutePlan


@require_GET
def route_plan_map(request, pk):
    """Interactive Leaflet map of a stored plan (no routing call: the geometry is stored with the plan)."""
    plan = get_object_or_404(RoutePlan, pk=pk)
    return render(request, "planner/map.html", {"plan": plan})


def not_found(request, exception):
    """JSON 404 for API paths (used when DEBUG is off), Django's page elsewhere."""
    if request.path.startswith("/api/"):
        return JsonResponse({"error": {"code": "not_found", "message": "Not found."}}, status=404)
    return defaults.page_not_found(request, exception)


def server_error(request):
    if request.path.startswith("/api/"):
        return JsonResponse({"error": {"code": "server_error", "message": "Internal server error."}}, status=500)
    return defaults.server_error(request)
