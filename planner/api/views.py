import time

from django.shortcuts import get_object_or_404
from django.urls import reverse
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from planner.models import RoutePlan
from planner.services.planner import PlanOptions, plan_trip

from .serializers import ErrorSerializer, RoutePlanRequestSerializer, RoutePlanSerializer


def _representation(plan: RoutePlan, request, include_geometry: bool = True) -> dict:
    body = {
        "id": str(plan.id),
        "url": request.build_absolute_uri(reverse("route-plan-detail", args=[plan.id])),
        "map_url": request.build_absolute_uri(reverse("route-plan-map", args=[plan.id])),
        "created_at": plan.created_at.isoformat(),
        **plan.result,
    }
    if not include_geometry:
        body.pop("route", None)
    return body


_ERRORS = {
    400: OpenApiResponse(ErrorSerializer, description="Invalid input, unknown location, or outside the lower 48."),
    422: OpenApiResponse(ErrorSerializer, description="No drivable route, or a stretch with no fuel station."),
    429: OpenApiResponse(ErrorSerializer, description="Rate limited."),
    502: OpenApiResponse(ErrorSerializer, description="The routing or geocoding service is unavailable."),
}


class RoutePlanCreateView(APIView):
    @extend_schema(
        operation_id="create_route_plan",
        summary="Plan the cheapest fuel stops for a trip",
        request=RoutePlanRequestSerializer,
        responses={201: RoutePlanSerializer, **_ERRORS},
        examples=[
            OpenApiExample("Cities", value={"start": "New York, NY", "finish": "Los Angeles, CA"}, request_only=True),
            OpenApiExample(
                "Coordinates and options",
                value={
                    "start": "41.8781,-87.6298",
                    "finish": "Houston, TX",
                    "stop_penalty_usd": 0,
                    "start_fuel_pct": 50,
                    "include_geometry": False,
                },
                request_only=True,
            ),
        ],
    )
    def post(self, request):
        started = time.perf_counter()
        serializer = RoutePlanRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        options = PlanOptions(
            start_fuel_pct=data["start_fuel_pct"],
            corridor_miles=data["corridor_miles"],
            stop_penalty_usd=data["stop_penalty_usd"],
        )
        result = plan_trip(data["start"], data["finish"], options)
        plan = RoutePlan.objects.create(
            start_query=data["start"],
            finish_query=data["finish"],
            total_fuel_cost=result["summary"]["total_fuel_cost"],
            distance_miles=result["summary"]["distance_miles"],
            result=result,
        )
        body = _representation(plan, request, include_geometry=data["include_geometry"])
        body["meta"]["timings_ms"]["request_total"] = round((time.perf_counter() - started) * 1000, 1)
        return Response(body, status=status.HTTP_201_CREATED, headers={"Location": body["url"]})


class RoutePlanDetailView(APIView):
    @extend_schema(
        operation_id="get_route_plan",
        summary="Fetch a previously computed plan",
        responses={200: RoutePlanSerializer, 404: OpenApiResponse(ErrorSerializer)},
    )
    def get(self, request, pk):
        plan = get_object_or_404(RoutePlan, pk=pk)
        return Response(_representation(plan, request))
