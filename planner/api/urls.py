from django.urls import path

from planner.views import route_plan_map

from .views import RoutePlanCreateView, RoutePlanDetailView

urlpatterns = [
    path("route-plans/", RoutePlanCreateView.as_view(), name="route-plan-create"),
    path("route-plans/<uuid:pk>/", RoutePlanDetailView.as_view(), name="route-plan-detail"),
    path("route-plans/<uuid:pk>/map/", route_plan_map, name="route-plan-map"),
]
