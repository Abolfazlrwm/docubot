import os
from uuid import uuid4

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from tests.factories import PASSWORD, UserFactory


@pytest.fixture(autouse=True)
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture(autouse=True)
def isolated_cache(settings):
    # RedisCache.clear() flushes the entire database, including unrelated keys.
    settings.CACHES = {
        "default": {
            **settings.CACHES["default"],
            "LOCATION": os.environ.get("TEST_REDIS_URL", "redis://redis:6379/15"),
            "KEY_PREFIX": f"pytest:{uuid4().hex}",
        }
    }


@pytest.fixture(autouse=True)
def restore_throttle_rates():
    """Undo in-place edits of REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"].

    Tests lower a scope's rate by mutating that dict, which DRF's throttle
    classes share by reference. pytest-django's settings fixture only restores
    top-level attributes, so without this a "2/min" set by one test leaked into
    every later test and results depended on test order.
    """
    from django.conf import settings as django_settings

    rates = django_settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    snapshot = dict(rates)
    yield
    rates.clear()
    rates.update(snapshot)


@pytest.fixture(autouse=True)
def fast_processing(settings):
    """Hermetic processing for every test: eager Celery + fake embeddings.

    Celery reads its configuration lazily from Django settings, so overrides
    must go through the settings fixture followed by a forced config reload
    (mutating celery_app.conf directly does not stick in celery 5.6).
    """
    settings.EMBEDDING_PROVIDER = "fake"
    settings.EMBEDDING_DIMENSIONS = 384
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_TASK_EAGER_PROPAGATES = True
    from config.celery import app as celery_app

    celery_app.config_from_object("django.conf:settings", namespace="CELERY", force=True)
    yield


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def user(db):
    return UserFactory()


@pytest.fixture
def auth_api(api, user):
    """An APIClient authenticated with a real JWT obtained from the login endpoint."""
    response = api.post(
        reverse("users:login"),
        {"username": user.username, "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 200, response.data
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
    return api
