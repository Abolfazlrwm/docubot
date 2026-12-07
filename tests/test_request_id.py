"""X-Request-ID correlation: header in/out, log stamping, streaming, Celery."""

import logging
import re
from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.common import request_id
from apps.common.request_id import (
    REQUEST_ID_HEADER,
    RequestIDLogFilter,
    attach_request_id_to_task,
    bind_request_id_for_task,
    clear_request_id_after_task,
    get_request_id,
)

pytestmark = pytest.mark.django_db

HEALTH_URL = reverse("health")
GENERATED = re.compile(r"^[0-9a-f]{32}$")


def test_every_response_gets_a_generated_id(api):
    response = api.get(HEALTH_URL)

    assert GENERATED.match(response[REQUEST_ID_HEADER])


def test_ids_differ_between_requests(api):
    assert api.get(HEALTH_URL)[REQUEST_ID_HEADER] != api.get(HEALTH_URL)[REQUEST_ID_HEADER]


def test_a_well_formed_incoming_id_is_kept(api):
    response = api.get(HEALTH_URL, HTTP_X_REQUEST_ID="edge-proxy.42_abc")

    assert response[REQUEST_ID_HEADER] == "edge-proxy.42_abc"


@pytest.mark.parametrize(
    "hostile",
    ["short", "x" * 65, "abc def ghi", "id\nFAKE LOG LINE", "<script>alert(1)</script>"],
)
def test_malformed_incoming_ids_are_replaced(api, hostile):
    """Ids end up in log lines, so anything that could forge a line is dropped."""
    response = api.get(HEALTH_URL, HTTP_X_REQUEST_ID=hostile)

    assert GENERATED.match(response[REQUEST_ID_HEADER])


def test_error_responses_carry_the_id_too(api):
    response = api.get(reverse("documents:document-list"))  # 401

    assert response.status_code == 401
    assert GENERATED.match(response[REQUEST_ID_HEADER])


def test_log_records_inside_a_request_carry_its_id(api, monkeypatch):
    seen = []

    def spy_view_probe():
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)
        RequestIDLogFilter().filter(record)
        seen.append(record.request_id)
        return "ok"

    from apps.common import views as health_views

    monkeypatch.setattr(health_views, "_check_database", spy_view_probe)

    response = api.get(HEALTH_URL, HTTP_X_REQUEST_ID="trace-0000-1111")

    assert seen == ["trace-0000-1111"]
    assert response[REQUEST_ID_HEADER] == "trace-0000-1111"


def test_outside_a_request_the_id_is_a_dash():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)

    RequestIDLogFilter().filter(record)

    assert record.request_id == "-" == get_request_id()


def test_streaming_bodies_keep_the_id_while_iterating(rf):
    from django.http import StreamingHttpResponse

    from apps.common.request_id import RequestIDMiddleware

    def view(request):
        return StreamingHttpResponse(get_request_id() for _ in range(2))

    request = rf.get("/", HTTP_X_REQUEST_ID="stream-trace-01")
    response = RequestIDMiddleware(view)(request)

    assert b"".join(response.streaming_content) == b"stream-trace-01stream-trace-01"
    assert get_request_id() == "-"


class TestCeleryPropagation:
    def test_publish_copies_the_current_id_into_headers(self):
        token = request_id._current_request_id.set("upload-req-1234")
        try:
            headers = {}
            attach_request_id_to_task(headers=headers)
        finally:
            request_id._current_request_id.reset(token)

        assert headers == {"request_id": "upload-req-1234"}

    def test_publish_outside_a_request_adds_nothing(self):
        headers = {}

        attach_request_id_to_task(headers=headers)

        assert headers == {}

    def test_worker_binds_and_clears_the_id(self):
        task = SimpleNamespace(request=SimpleNamespace(request_id="upload-req-1234"))

        bind_request_id_for_task(task=task)
        assert get_request_id() == "upload-req-1234"
        clear_request_id_after_task(task=task)

        assert get_request_id() == "-"

    def test_worker_reads_the_id_from_message_headers(self):
        task = SimpleNamespace(request=SimpleNamespace(headers={"request_id": "hdr-req-98765"}))

        bind_request_id_for_task(task=task)
        try:
            assert get_request_id() == "hdr-req-98765"
        finally:
            clear_request_id_after_task(task=task)

    def test_eager_task_without_header_keeps_the_request_id(self):
        token = request_id._current_request_id.set("http-req-5555")
        try:
            task = SimpleNamespace(request=SimpleNamespace())
            bind_request_id_for_task(task=task)
            clear_request_id_after_task(task=task)
            assert get_request_id() == "http-req-5555"
        finally:
            request_id._current_request_id.reset(token)

    def test_hostile_header_is_ignored(self):
        task = SimpleNamespace(request=SimpleNamespace(request_id="bad id\nforged"))

        bind_request_id_for_task(task=task)

        assert get_request_id() == "-"
