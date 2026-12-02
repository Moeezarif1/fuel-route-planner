"""Delete stored route plans older than the retention period (they include the start/finish text).

    python manage.py prune_route_plans            # uses ROUTE_PLAN_RETENTION_DAYS (default 30)
    python manage.py prune_route_plans --days 7

Run it daily from cron or a scheduler.
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from planner.models import RoutePlan


class Command(BaseCommand):
    help = "Delete route plans older than ROUTE_PLAN_RETENTION_DAYS."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=settings.FUEL_PLANNER["ROUTE_PLAN_RETENTION_DAYS"])

    def handle(self, *args, **opts):
        cutoff = timezone.now() - timedelta(days=opts["days"])
        deleted, _ = RoutePlan.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {deleted} route plans older than {opts['days']} days."))
