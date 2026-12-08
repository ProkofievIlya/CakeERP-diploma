"""Налаштування CakeERP. Усі значення, що залежать від середовища, беруться зі змінних оточення (див. .env.example)."""

import os
from datetime import timedelta
from decimal import Decimal
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me-in-production-0123456789")
DEBUG = env("DJANGO_DEBUG", "1") == "1"
# localhost is always allowed: container health checks call the API from inside
ALLOWED_HOSTS = [h for h in env("DJANGO_ALLOWED_HOSTS", "*").split(",") if h] + ["localhost"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    # refresh tokens: every refresh gives a new one and blacklists the old; signing out blacklists it at once
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "corsheaders",
    "drf_spectacular",
    "channels",
    "apps.core",
    "apps.catalog",
    "apps.recipes",
    "apps.trials",
    "apps.analytics",
    "apps.integration_1c",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # static files of the admin from STATIC_ROOT (collectstatic in entrypoint.sh): for hosts without Nginx for /static/
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.RequestLogMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Accept-Language picks the language of API messages (uk by default, en as the second language)
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # server HTML pages (admin, workshop, password reset) speak the language from the user's profile
    "apps.core.middleware.UserLanguageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# Developer tools, never in production: django-debug-toolbar (panel on HTML pages: admin, workshop pages, DRF
# browsable API) and django-silk (/silk/: every request with its SQL queries and timings). They need DEBUG=1,
# DEV_TOOLS=1 and the packages from requirements-dev.txt (docker-compose.yml builds the dev image with them).
DEV_TOOLS = DEBUG and env("DEV_TOOLS", "0") == "1" and all(find_spec(m) for m in ("debug_toolbar", "silk"))
if DEV_TOOLS:
    INSTALLED_APPS += ["debug_toolbar", "silk"]
    # the toolbar as early as possible; silk right after it, so that it times the whole request
    MIDDLEWARE.insert(1, "debug_toolbar.middleware.DebugToolbarMiddleware")
    MIDDLEWARE.insert(2, "silk.middleware.SilkyMiddleware")
    # in Docker the browser is not 127.0.0.1 for Django, so INTERNAL_IPS does not fit: DEBUG alone decides
    DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK": "apps.core.devtools.show_toolbar"}
    SILKY_AUTHENTICATION = True  # /silk/ for signed-in staff only (admin session)
    SILKY_AUTHORISATION = True
    SILKY_MAX_RECORDED_REQUESTS = 10_000
    SILKY_MAX_RECORDED_REQUESTS_CHECK_PERCENT = 10
    SILKY_IGNORE_PATHS = ["/api/health/", "/api/metrics/"]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
# The server runs ASGI (gunicorn + uvicorn worker, entrypoint.sh): HTTP goes to Django, /ws/ to Channels
ASGI_APPLICATION = "config.asgi.application"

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
            ]
        },
    }
]

# DB 1: PostgreSQL (OLTP). Without POSTGRES_DB a local SQLite file is used (quick tests only).
DATABASES: dict[str, dict[str, Any]]
if env("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("POSTGRES_DB"),
            "USER": env("POSTGRES_USER", "cakeerp"),
            "PASSWORD": env("POSTGRES_PASSWORD", ""),
            "HOST": env("POSTGRES_HOST", "localhost"),
            "PORT": env("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(BASE_DIR / "dev.sqlite3")}}

# DB 2: SQLite (analytics): price history and daily cost snapshots, filled by Celery from the outbox.
# It is a rebuildable copy of PostgreSQL data (`rebuild_analytics`), so an ephemeral disk is fine.
DATABASES["analytics"] = {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": env("ANALYTICS_DB_PATH", str(BASE_DIR / "analytics.sqlite3")),
    # WAL: the API reads while the Celery worker writes; timeout waits for the writer instead of failing
    "OPTIONS": {"timeout": 20, "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
}
DATABASE_ROUTERS = ["apps.analytics.routers.AnalyticsRouter"]

CELERY_BROKER_URL = env("REDIS_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_TASK_ALWAYS_EAGER = env("CELERY_EAGER", "0") == "1"
# without a Celery worker (CELERY_EAGER=1) reports bring the analytics up to date themselves: in production — in a
# background thread, because with real data from 1C it takes longer than a request may last
ANALYTICS_BACKGROUND_CATCH_UP = (
    env("ANALYTICS_BACKGROUND_CATCH_UP", "1" if CELERY_TASK_ALWAYS_EAGER and not DEBUG else "0") == "1"
)

# Live events over WebSockets (apps/core/live.py): the channel layer delivers an event from any process (a web
# worker, Celery) to every connection of the group. With Redis present it is shared by all processes; without it
# (development, tests) it lives in one process's memory.
CHANNEL_LAYERS = {
    "default": (
        {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            # redis-py 8 waits for a reply 5 s by default, exactly as long as channels_redis waits for a message
            # (BZPOPMIN 5 s): the read timed out, the ASGI app fell and the WebSocket closed every 5–10 s
            "CONFIG": {
                "hosts": [{"address": env("REDIS_URL"), "socket_timeout": 15}],
                "prefix": "cakeerp-ws",
                "capacity": 200,
                "expiry": 30,
            },
        }
        if env("REDIS_URL")
        else {"BACKEND": "channels.layers.InMemoryChannelLayer"}
    )
}

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "uk"
LANGUAGES = [("uk", "Українська"), ("en", "English")]
# Source strings are Ukrainian; locale/en holds the English translation (python manage.py translations check)
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = env("TZ", "Europe/Kyiv")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Django forms (password reset) are posted through the site's proxy: the site's address must be trusted.
# In development that is the Vite server; in production set CSRF_TRUSTED_ORIGINS (docs/DEPLOY.md)
CSRF_TRUSTED_ORIGINS = [
    o
    for o in env("CSRF_TRUSTED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173" if DEBUG else "").split(",")
    if o
]

CORS_ALLOWED_ORIGINS = [o for o in env("CORS_ORIGINS", "http://localhost:5173").split(",") if o]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["apps.core.permissions.RolePermission"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "apps.core.filters.SearchFilter",  # related fields without a correlated EXISTS
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.Pagination",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "COERCE_DECIMAL_TO_STRING": True,
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    # the client address skips our proxies (TRUSTED_PROXIES), apps/core/throttling.py
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.core.throttling.AnonThrottle",
        "apps.core.throttling.UserThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", "30/min"),
        "user": env("THROTTLE_USER", "600/min"),
        # sign-in attempts from one client address (apps/core/throttling.py)
        "login": env("THROTTLE_LOGIN", "10/min"),
    },
}

# Proxies in front of the API whose addresses are skipped in X-Forwarded-For (read from the right): the first address
# that is not ours is the client. Comma-separated CIDRs and the groups `private` and `cloudflare` (for a site behind
# Cloudflare). Never everything: the client writes the left part of the header itself
TRUSTED_PROXIES = env("TRUSTED_PROXIES", "private")

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "TOKEN_OBTAIN_SERIALIZER": "apps.core.auth.LoginSerializer",
    # the "Last sign-in" column of the Users page
    "UPDATE_LAST_LOGIN": True,
    # a token carries a fingerprint of the password: a new password (own change, an admin's reset, the e-mail form)
    # ends every other session, including a stolen refresh token that would otherwise live for 7 days
    "CHECK_REVOKE_TOKEN": True,
    "TOKEN_REFRESH_SERIALIZER": "apps.core.auth.RefreshSerializer",
    # a used refresh token is dead: a copied one stops working after the next refresh, and «Вийти» ends it on the
    # server (POST /api/auth/logout/), not only in the browser
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "CakeERP API",
    "DESCRIPTION": "Робоче місце технолога кондитерського виробництва (поверх 1С)",
    "VERSION": "0.1.0",
    # the same choice set is used by every document: one enum in the schema (and in frontend types)
    "ENUM_NAME_OVERRIDES": {
        "DocumentStatusEnum": "apps.core.documents.DOC_STATUS_CHOICES",
        "RecipeLineUnitEnum": "apps.recipes.models.LINE_UNIT_CHOICES",
        "PriceStabilityLevelEnum": "apps.analytics.serializers.STABILITY_LEVELS",
    },
    "COMPONENT_SPLIT_REQUEST": True,
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "apps.core.schema.complete_responses",
    ],
}

SLOW_REQUEST_MS = int(env("SLOW_REQUEST_MS", "1000"))

# E-mail copies of important notifications (apps.core.tasks.email_notifications). Without EMAIL_HOST
# letters are printed to the console (development) instead of being sent.
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if env("EMAIL_HOST")
    else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "CakeERP <noreply@localhost>")
LOGIN_URL = "workshop:login"  # server-rendered pages (apps/recipes/workshop.py); the React app signs in with JWT
LOGIN_REDIRECT_URL = "workshop:recipes"
SITE_URL = env("SITE_URL", "")  # https://erp.example.com: makes links in letters clickable

# Production: the OpenAPI schema and Swagger for signed-in users only (an admin session of /admin/ is enough)
if not DEBUG:
    SPECTACULAR_SETTINGS["SERVE_PERMISSIONS"] = ["rest_framework.permissions.IsAuthenticated"]

# Production hardening (DJANGO_DEBUG=0)
SILENCED_SYSTEM_CHECKS = ["security.W004", "security.W008"]  # configured via env, see below
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    # HTTPS is terminated by the reverse proxy; enable these once the site is HTTPS-only
    SECURE_SSL_REDIRECT = env("SECURE_SSL_REDIRECT", "0") == "1"
    SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", "0"))
    SECURE_REDIRECT_EXEMPT = [r"^api/health/$"]
    if SECRET_KEY.startswith("dev-") or SECRET_KEY in {"change-me", "changeme"} or len(SECRET_KEY) < 40:
        raise RuntimeError("Set a random DJANGO_SECRET_KEY of 40+ characters in production")

# The cache must be shared by every web and worker process (versioned invalidation, apps/core/cache.py),
# so with Redis present it is used even when REDIS_CACHE_URL is not set; in-process memory is for development
REDIS_CACHE_URL = env("REDIS_CACHE_URL") or env("REDIS_URL")
CACHES = {
    "default": (
        {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_CACHE_URL,
            "KEY_PREFIX": "cache",  # the database may be shared with the Celery broker
        }
        if REDIS_CACHE_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    )
}

LOG_LEVEL = env("LOG_LEVEL", "INFO")
# json: one object per line for Docker / Loki (docs/MONITORING.md); plain text is easier to read in development
LOG_FORMAT = env("LOG_FORMAT") or ("plain" if DEBUG else "json")
LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "apps.core.monitoring.RequestIdFilter"}},
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
        "json": {"()": "apps.core.monitoring.JsonFormatter"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": LOG_FORMAT, "filters": ["request_id"]},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Django's own handlers print every warning a second time in DEBUG: one handler, one line
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        "django.db.backends": {"level": "WARNING"},
        "apps": {"level": LOG_LEVEL, "propagate": True},
    },
}

# /api/metrics/ for Prometheus or Grafana Cloud: Authorization: Bearer <METRICS_TOKEN>; without it only in DEBUG
METRICS_TOKEN = env("METRICS_TOKEN")

# Optional log file (rotated): LOG_FILE=/var/log/cakeerp/app.log; containers normally log to stdout only
if env("LOG_FILE"):
    LOGGING["handlers"]["file"] = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": env("LOG_FILE"),
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 5,
        "formatter": LOG_FORMAT,
        "filters": ["request_id"],
        "encoding": "utf-8",
    }
    LOGGING["root"]["handlers"].append("file")
    LOGGING["loggers"]["django"]["handlers"].append("file")

# Error monitoring: set SENTRY_DSN to enable
if env("SENTRY_DSN"):
    import sentry_sdk

    # Django, Celery and Redis integrations switch on by themselves when their packages are installed;
    # SDK 3 sends no personal data (e-mails, IP addresses, cookies) unless asked to
    sentry_sdk.init(
        dsn=env("SENTRY_DSN"),
        environment=env("SENTRY_ENV", "dev" if DEBUG else "prod"),
        # SENTRY_RELEASE (e.g. the commit): an error is tied to the deployed version
        release=env("SENTRY_RELEASE") or None,
        traces_sample_rate=float(env("SENTRY_TRACES", "0.1")),
    )

# Periodic tasks (Celery Beat, a separate `beat` container; times in TIME_ZONE). Without Beat (CELERY_EAGER=1):
# reports catch up by themselves and the drafts review is computed on first open.
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "analytics-export": {"task": "apps.analytics.tasks.export_analytics", "schedule": 60},
    "email-notifications": {"task": "apps.core.tasks.email_notifications", "schedule": 60 * 10},
    # prices typed by hand; prices from 1C are checked right after each package
    "cost-rise": {"task": "apps.recipes.tasks.check_cost_rise_task", "schedule": 60 * 60},
    # nightly, before the working day: exchange with 1C, today's cost snapshot, then the drafts review on fresh data
    "pull-1c": {"task": "apps.integration_1c.tasks.pull_from_1c", "schedule": crontab(hour=4, minute=0)},
    "recipe-cost-snapshot": {
        "task": "apps.analytics.tasks.snapshot_recipe_costs",
        "schedule": crontab(hour=5, minute=0),
    },
    "warm-drafts-review": {"task": "apps.recipes.tasks.warm_drafts_review", "schedule": crontab(hour=5, minute=30)},
    # every refresh and sign-in writes a row of the token blacklist: expired ones are deleted nightly
    "flush-expired-tokens": {"task": "apps.core.tasks.flush_expired_tokens", "schedule": crontab(hour=3, minute=30)},
}

# Notify when the planned cost of 1 kg of a product grows by this many percent or more (apps/recipes/alerts.py)
COST_ALERT_PCT = Decimal(env("COST_ALERT_PCT", "5"))

# Name of the enterprise on printed documents (technological and costing cards)
COMPANY_NAME = env("COMPANY_NAME", "")

# Sign-in with Google (docs/DEPLOY.md, «Вхід через Google»): OAuth 2.0 client ID of the "Web application" type.
# Only users that already exist sign in this way (matched by e-mail); empty = the Google button is hidden
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", "")
# Password reset by e-mail (Django forms, apps/core/account.py): requests per address per hour
PASSWORD_RESET_PER_HOUR = int(env("PASSWORD_RESET_PER_HOUR", "5"))

# Exchange with 1C (docs/1C.md): HTTP service of 1C that returns the cakeerp-1c/1 JSON (read-only user)
ONEC_URL = env("ONEC_URL", "")
ONEC_USER = env("ONEC_USER", "")
ONEC_PASSWORD = env("ONEC_PASSWORD", "")
# 1C pushes packages itself (POST /api/integration/1c/push/, header "Authorization: Bearer <token>"); empty = off
ONEC_PUSH_TOKEN = env("ONEC_PUSH_TOKEN", "")
# purchase price types of the 1C "Prices" register to import, comma-separated; empty = all types
ONEC_PRICE_TYPES = env("ONEC_PRICE_TYPES", "")
# sale price types of finished goods, by priority, comma-separated: the first one a product has gives its margin;
# empty = the type that most products have (docs/calc-rules.md §28)
ONEC_SALE_PRICE_TYPES = env("ONEC_SALE_PRICE_TYPES", "")
# VAT rate taken out of sale prices whose price type includes VAT (margin is counted without VAT, like the cost)
ONEC_VAT_PCT = env("ONEC_VAT_PCT", "20")
