"""Tests for the public health endpoint."""

import pytest
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status

pytestmark = pytest.mark.django_db

HEALTH_URL = reverse("health")


def test_cache_does_not_use_the_broker_or_result_database(settings):
    location = settings.CACHES["default"]["LOCATION"]
    assert location not in (settings.CELERY_BROKER_URL, settings.CELERY_RESULT_BACKEND)
    assert cache.make_key("probe").startswith("pytest:")


def test_health_is_public(api):
    """Probes carry no JWT; the endpoint must not require authentication."""
    response = api.get(HEALTH_URL)
    assert response.status_code == status.HTTP_200_OK


def test_health_reports_ok_on_live_database_and_cache(api):
    response = api.get(HEALTH_URL)

    body = response.json()
    assert body["status"] == "ok"
    assert body["components"]["database"] == "ok"
    assert body["components"]["cache"] == "ok"
    assert "celery" in body["components"]  # ok / degraded / eager, never fatal


def test_health_hides_the_django_version_from_anonymous_callers(api):
    """The endpoint is public: an exact framework version only helps attackers."""
    assert "django" not in api.get(HEALTH_URL).json()


def test_health_reports_the_django_version_to_staff(api, user):
    import django

    user.is_staff = True
    user.save(update_fields=["is_staff"])
    api.force_authenticate(user)

    assert api.get(HEALTH_URL).json()["django"] == django.get_version()


def test_health_returns_503_when_database_reports_error(api, monkeypatch):
    from apps.common import views as health_views

    monkeypatch.setattr(health_views, "_check_database", lambda: "error")

    response = api.get(HEALTH_URL)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json()["status"] == "error"
    assert response.json()["components"]["database"] == "error"


def test_health_swallows_probe_exceptions_as_error(api, monkeypatch):
    """An unexpected exception inside a probe must produce a 503, not a 500."""
    from apps.common import views as health_views

    def broken_probe(*args, **kwargs):
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(health_views.connection, "cursor", broken_probe)

    response = api.get(HEALTH_URL)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json()["components"]["database"] == "error"


def test_health_returns_503_when_cache_is_down(api, monkeypatch):
    from apps.common import views as health_views

    monkeypatch.setattr(health_views, "_check_cache", lambda: "error")

    response = api.get(HEALTH_URL)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json()["components"]["cache"] == "error"


def test_health_reports_degraded_celery_as_ok(api, monkeypatch):
    """A missing worker must degrade the report, not fail the probe."""
    from apps.common import views as health_views

    monkeypatch.setattr(health_views, "_check_celery", lambda: "degraded")

    response = api.get(HEALTH_URL)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["components"]["celery"] == "degraded"


class TestCeleryProbeCache:
    """The broadcast ping is cached so a flood of public probes stays cheap."""

    @pytest.fixture
    def ping_counter(self, monkeypatch):
        from types import SimpleNamespace

        from apps.common import views as health_views

        # A non-eager stand-in app: the real one runs eagerly under the tests.
        stub_app = SimpleNamespace(conf=SimpleNamespace(task_always_eager=False))
        monkeypatch.setattr(health_views, "celery_app", stub_app)
        calls = []

        def fake_ping():
            calls.append(1)
            return "ok"

        monkeypatch.setattr(health_views, "_ping_celery", fake_ping)
        return calls

    def test_repeated_probes_ping_the_broker_once_per_window(self, api, ping_counter, settings):
        settings.HEALTH_CELERY_CACHE_SECONDS = 30

        for _ in range(5):
            assert api.get(HEALTH_URL).json()["components"]["celery"] == "ok"

        assert len(ping_counter) == 1

    def test_zero_ttl_disables_the_cache(self, api, ping_counter, settings):
        settings.HEALTH_CELERY_CACHE_SECONDS = 0

        api.get(HEALTH_URL)
        api.get(HEALTH_URL)

        assert len(ping_counter) == 2

    def test_ping_failure_reports_degraded(self, monkeypatch):
        from apps.common import views as health_views

        def broken_inspect(**kwargs):
            raise OSError("broker unreachable")

        monkeypatch.setattr(health_views.celery_app.control, "inspect", broken_inspect)

        assert health_views._ping_celery() == "degraded"
