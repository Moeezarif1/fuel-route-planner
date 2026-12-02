"""Settings for the test suite: in-memory cache, no throttling, no live geocoder."""

from .settings import *  # noqa: F403

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_CLASSES": []}  # noqa: F405
FUEL_PLANNER = {
    **FUEL_PLANNER,  # noqa: F405
    "GEOCODER_FALLBACK": False,
    "OSRM_BASE_URLS": ["https://osrm-primary.test", "https://osrm-fallback.test/routed-car"],
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
