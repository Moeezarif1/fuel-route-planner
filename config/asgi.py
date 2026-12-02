"""ASGI config. Exposes ``application`` and warms the planner's in-memory indexes."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_asgi_application()

from planner.warmup import warm_up  # noqa: E402

warm_up()
