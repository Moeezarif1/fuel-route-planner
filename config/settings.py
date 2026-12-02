"""Django settings for the fuel route planner.

Everything environment-specific is read from environment variables (see `.env.example`);
the defaults are safe for local development.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: list[str]) -> list[str]:
    value = os.environ.get(name)
    return default if not value else [item.strip() for item in value.split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or ("django-insecure-local-development-only" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY when DJANGO_DEBUG is off.")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1", "[::1]"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("SQLITE_PATH", str(BASE_DIR / "db.sqlite3")),
    }
}

# Routes and geocoder answers are cached here so a repeated request makes no external calls,
# across processes and restarts.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": os.environ.get("CACHE_DIR", str(BASE_DIR / ".cache")),
        "TIMEOUT": 7 * 24 * 3600,
        "OPTIONS": {"MAX_ENTRIES": 5000},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Behind a TLS-terminating proxy that sets X-Forwarded-Proto, links in responses (url, map_url, Location)
# should be https: set USE_X_FORWARDED_PROTO=true (only when the proxy overwrites that header).
if env_bool("USE_X_FORWARDED_PROTO", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if not DEBUG:
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "0"))
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "planner.api.exceptions.exception_handler",
    # The public routing/geocoding servers we depend on are shared, free services: be a good citizen.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": os.environ.get("API_RATE_LIMIT", "60/min")},
    # Clients are identified by their socket address. Behind N trusted proxies, set NUM_PROXIES=N so the
    # client IP is read from X-Forwarded-For; otherwise a client could dodge the limit by forging that header.
    "NUM_PROXIES": int(os.environ.get("NUM_PROXIES", "0")),
    "UNAUTHENTICATED_USER": None,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Planner API",
    "DESCRIPTION": (
        "Plans the cheapest places to refuel along a driving route in the USA "
        "(500-mile range, 10 mpg) using one call to a free OSRM routing server."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

FUEL_PLANNER = {
    # Public OSRM servers, tried in order. Both need no API key.
    "OSRM_BASE_URLS": env_list(
        "OSRM_BASE_URLS",
        ["https://router.project-osrm.org", "https://routing.openstreetmap.de/routed-car"],
    ),
    "OSRM_PROFILE": os.environ.get("OSRM_PROFILE", "driving"),
    # Free-text addresses fall back to Nominatim; "City, ST" and "lat,lng" never leave the process.
    "NOMINATIM_URL": os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org"),
    "GEOCODER_FALLBACK": env_bool("GEOCODER_FALLBACK", True),
    "HTTP_USER_AGENT": os.environ.get("HTTP_USER_AGENT", "fuel-route-planner/1.0 (Django demo)"),
    "HTTP_TIMEOUT": (3.05, float(os.environ.get("HTTP_READ_TIMEOUT", "15"))),
    "ROUTE_CACHE_TTL": int(os.environ.get("ROUTE_CACHE_TTL", str(7 * 24 * 3600))),
    "GEOCODE_CACHE_TTL": int(os.environ.get("GEOCODE_CACHE_TTL", str(30 * 24 * 3600))),
    # Stored plans (they hold the start/finish text) are deleted after this many days by `prune_route_plans`.
    "ROUTE_PLAN_RETENTION_DAYS": int(os.environ.get("ROUTE_PLAN_RETENTION_DAYS", "30")),
    "PLACES_CSV": DATA_DIR / "us_places.csv",
    "STATIONS_CSV": DATA_DIR / "stations_geocoded.csv",
    # Vehicle and planning defaults (the last three can be overridden per request).
    "TANK_RANGE_MILES": 500.0,
    "MILES_PER_GALLON": 10.0,
    "DEFAULT_START_FUEL_PCT": 100.0,
    "DEFAULT_CORRIDOR_MILES": 10.0,
    "DEFAULT_STOP_PENALTY_USD": 10.0,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"planner": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")}},
}
