"""Shared settings for every environment. Environment-specific values live in dev.py / prod.py."""

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY", "dev-only-insecure-secret-key-with-sufficient-length-for-hmac"
)

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "django.contrib.postgres",  # tsvector column + GIN index on chunks need it
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    # Local
    "apps.users",
    "apps.documents",
    "apps.chat",
    "apps.apikeys",
]

MIDDLEWARE = [
    # First, so every response (redirects and errors included) carries the id.
    "apps.common.request_id.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # X-RateLimit-* headers on API-key responses (see apps.apikeys.middleware).
    "apps.apikeys.middleware.APIKeyRateLimitHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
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
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "docubot"),
        "USER": os.environ.get("POSTGRES_USER", "docubot"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "docubot"),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ.get("REDIS_URL", "redis://redis:6379/0"),
    }
}

AUTH_USER_MODEL = "users.User"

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

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Project-level static assets (the /demo/ page) live in the root static/ dir.
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Maximum accepted upload size in bytes (10 MB). Enforced in apps.documents.validators.
MAX_UPLOAD_SIZE = int(os.environ.get("MAX_UPLOAD_SIZE", 10 * 1024 * 1024))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        # JWT first (unchanged challenge behaviour); the API-key authenticator
        # only engages when the request carries an X-API-Key header.
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "apps.apikeys.authentication.APIKeyAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        # Enforces API-key scopes; a no-op for every other authentication method.
        "apps.apikeys.permissions.HasAPIKeyScope",
        "rest_framework.permissions.IsAuthenticated",
    ),
    # Per-key rate limiting: engages only for X-API-Key traffic. Views with
    # explicit throttle_classes list it alongside their scoped throttle.
    "DEFAULT_THROTTLE_CLASSES": ("apps.apikeys.throttling.APIKeyRateThrottle",),
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.DefaultPagination",
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Maps embedding/LLM provider failures to 503/502 instead of a bare 500.
    "EXCEPTION_HANDLER": "apps.common.exception_handler.api_exception_handler",
    # Scoped rate limits (see apps/common/throttling.py). Views opt in with a
    # throttle_scope; rates are env-tunable for load tests and big instances.
    "DEFAULT_THROTTLE_RATES": {
        "auth": os.environ.get("THROTTLE_AUTH", "30/min"),
        "chat": os.environ.get("THROTTLE_CHAT", "60/min"),
        "search": os.environ.get("THROTTLE_SEARCH", "60/min"),
        "upload": os.environ.get("THROTTLE_UPLOAD", "60/hour"),
    },
}

# Logging: one line per record, stamped with the request id (see
# apps.common.request_id) so a request can be followed through web and worker.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "apps.common.request_id.RequestIDLogFilter"}},
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_id"],
            "formatter": "standard",
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
    },
}

# Default per-minute budget for personal API keys (each key can override it
# with its own rate_limit; JWT traffic is never metered by it).
APIKEY_RATE_LIMIT = int(os.environ.get("APIKEY_RATE_LIMIT", "120"))

# The public health endpoint caches its Celery broadcast ping this long, so
# probe floods cannot turn into broker traffic (0 disables the cache).
HEALTH_CELERY_CACHE_SECONDS = int(os.environ.get("HEALTH_CELERY_CACHE_SECONDS", "15"))

SPECTACULAR_SETTINGS = {
    "TITLE": "DocuBot API",
    "DESCRIPTION": "RAG knowledge-base API: upload documents, then search and chat over them.",
    "VERSION": "1.9.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "TAGS": [
        {"name": "auth", "description": "Registration, login and the current user."},
        {"name": "documents", "description": "Upload, list, inspect and delete documents."},
        {"name": "search", "description": "Semantic search over ready documents."},
        {"name": "chat", "description": "Conversations and RAG answers (JSON and SSE streaming)."},
        {"name": "keys", "description": "Personal API keys for programmatic access."},
        {"name": "stats", "description": "Admin-only usage analytics."},
        {"name": "health", "description": "Service health for load balancers and orchestrators."},
    ],
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_ACKS_LATE = True
CELERY_BEAT_SCHEDULE = {
    "recover-documents": {
        "task": "apps.documents.tasks.recover_documents",
        "schedule": 60.0,
        "options": {"expires": 60},
    },
}
# Let the Django LOGGING config (request-id format) apply inside workers too.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Hard wall-clock limit for one processing task run. The soft limit and the
# stale-claim threshold below derive from it, so tune all three together.
CELERY_TASK_TIME_LIMIT = int(os.environ.get("CELERY_TASK_TIME_LIMIT", "300"))
CELERY_TASK_SOFT_TIME_LIMIT = CELERY_TASK_TIME_LIMIT - 30
CELERY_TASK_ALWAYS_EAGER = _env_bool("CELERY_TASK_ALWAYS_EAGER", default=False)

# A document claimed for longer than this is considered abandoned by a dead
# worker and may be re-claimed (defaults to the Celery time limit plus slack).
PROCESSING_STALE_AFTER_SECONDS = int(
    os.environ.get("PROCESSING_STALE_AFTER_SECONDS", str(CELERY_TASK_TIME_LIMIT + 60))
)

# Vector dimensions of the configured embedding model.
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSIONS", "384"))

# Text chunking for embedding. The default model reads the first 128 tokens of a
# chunk, about 550 characters of English or Persian. The rest would not be searchable
# by meaning.
CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE", "550"))
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "100"))

# Retrieval / search.
RETRIEVAL_TOP_K = int(os.environ.get("RETRIEVAL_TOP_K", "5"))
RETRIEVAL_MAX_TOP_K = int(os.environ.get("RETRIEVAL_MAX_TOP_K", "20"))
# The cutoff applies only to vector hits, including the vector pool in hybrid search.
RETRIEVAL_MIN_SCORE = float(os.environ.get("RETRIEVAL_MIN_SCORE", "0.3"))
QUERY_MAX_LENGTH = int(os.environ.get("QUERY_MAX_LENGTH", "2000"))

# Passages the model gets in chat. Ten contain the answer more often than five, and the
# model ignores the rest. With the cross-encoder, the best RETRIEVAL_TOP_K are enough.
CHAT_TOP_K = int(os.environ.get("CHAT_TOP_K", "10"))
# Search and chat can be configured independently.
SEARCH_MODE = os.environ.get("SEARCH_MODE") or "hybrid"
RETRIEVAL_MODE = os.environ.get("RETRIEVAL_MODE") or "hybrid"
CHAT_RERANK_ENABLED = _env_bool("CHAT_RERANK_ENABLED", default=False)
# Hybrid hits the cross-encoder scores before chat keeps RETRIEVAL_TOP_K of them.
CHAT_RERANK_CANDIDATES = int(os.environ.get("CHAT_RERANK_CANDIDATES", "10"))
RERANKER_CACHE_DIR = os.environ.get("RERANKER_CACHE_DIR", "")
# Postgres text-search configuration. "simple" lowercases and splits but does
# not stem, which behaves uniformly across languages (English and Persian alike).
FTS_CONFIG = os.environ.get("FTS_CONFIG", "simple")
# Hybrid retrieval fetches this many candidates per signal before fusing.
HYBRID_CANDIDATE_MULTIPLIER = int(os.environ.get("HYBRID_CANDIDATE_MULTIPLIER", "3"))
# RRF constant: dampens the advantage of the very top ranks (standard 60).
HYBRID_RRF_K = int(os.environ.get("HYBRID_RRF_K", "60"))

# Vector search compares every chunk it may return. Beyond this many it uses the
# HNSW index, which is faster but can miss close chunks.
EXACT_SEARCH_CHUNKS = int(os.environ.get("EXACT_SEARCH_CHUNKS", "20000"))
# pgvector HNSW tuning. A longer candidate list (up to 1000) misses fewer chunks and
# takes longer. On pgvector >= 0.8.0 iterative scans are enabled as well, so owner
# filters can still return enough rows.
HNSW_EF_SEARCH = int(os.environ.get("HNSW_EF_SEARCH", "800"))
HNSW_ITERATIVE_SCAN = os.environ.get("HNSW_ITERATIVE_SCAN", "relaxed_order")
HNSW_MAX_SCAN_TUPLES = int(os.environ.get("HNSW_MAX_SCAN_TUPLES", "20000"))

# LLM: "fake" (default, offline), "openai" (any OpenAI-compatible base URL),
# "anthropic". Model names come from env only — nothing is hardcoded.
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "fake")
# Empty base URL selects the provider's canonical default endpoint.
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")
LLM_TIMEOUT_SECONDS = float(os.environ.get("LLM_TIMEOUT_SECONDS", "60"))
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "1024"))

# RAG: how many previous conversation messages to include as history.
CHAT_HISTORY_MESSAGES = int(os.environ.get("CHAT_HISTORY_MESSAGES", "6"))

# Rewrite a follow-up question into a standalone search query before retrieval
# ("and the second one?" -> "second quarter revenue 2025"). Best effort: any
# LLM failure falls back to the raw question, so answers never block on it.
QUERY_REWRITE_ENABLED = _env_bool("QUERY_REWRITE_ENABLED", default=True)
REWRITE_MAX_CHARS = int(os.environ.get("REWRITE_MAX_CHARS", "400"))
# How many recent messages the rewriter may look at to resolve pronouns.
QUERY_REWRITE_MAX_HISTORY = int(os.environ.get("QUERY_REWRITE_MAX_HISTORY", "6"))

# Streaming answers (Server-Sent Events): how often to flush the Fake provider's
# output and the idle timeout for the OpenAI-compatible stream reader.
STREAM_CHUNK_SIZE = int(os.environ.get("STREAM_CHUNK_SIZE", "24"))

# Embeddings: "local" (fastembed, default), "fake" (tests/dev), "openai" (HTTP).
EMBEDDING_PROVIDER = os.environ.get("EMBEDDING_PROVIDER", "local")
EMBEDDING_MODEL = os.environ.get(
    "EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)
EMBEDDING_BATCH_SIZE = int(os.environ.get("EMBEDDING_BATCH_SIZE", "32"))
# Where fastembed stores downloaded models. Empty = FASTEMBED_CACHE_PATH, which the
# image points at the model_cache volume. Without either it is a temporary directory.
EMBEDDING_CACHE_DIR = os.environ.get("EMBEDDING_CACHE_DIR", "")
EMBEDDING_TIMEOUT_SECONDS = float(os.environ.get("EMBEDDING_TIMEOUT_SECONDS", "30"))
# Only used when EMBEDDING_PROVIDER=openai.
EMBEDDING_API_BASE = os.environ.get("EMBEDDING_API_BASE", "")
EMBEDDING_API_KEY = os.environ.get("EMBEDDING_API_KEY", "")
EMBEDDING_API_MODEL = os.environ.get("EMBEDDING_API_MODEL", "")
