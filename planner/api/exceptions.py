"""One error envelope for every failure: {"error": {"code", "message", "details"?}}."""

from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from planner.services.errors import PlannerError


def exception_handler(exc, context):
    if isinstance(exc, PlannerError):
        error = {"code": exc.code, "message": exc.message}
        if exc.details:
            error["details"] = exc.details
        return Response({"error": error}, status=exc.status_code)

    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, exceptions.ValidationError):
        error = {"code": "invalid_request", "message": "The request body is invalid.", "details": response.data}
    else:  # DRF has already turned Http404/PermissionDenied/throttling into {"detail": ErrorDetail}
        detail = response.data.get("detail", "") if isinstance(response.data, dict) else ""
        error = {"code": getattr(detail, "code", None) or "error", "message": str(detail)}
    response.data = {"error": error}
    return response
