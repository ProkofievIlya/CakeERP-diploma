"""Моніторинг: JSON-журнал з request_id, метрики Prometheus і доступ до них за токеном."""

import json
import logging
from typing import Any

import pytest

from apps.core.monitoring import JsonFormatter, RequestIdFilter, request_id
from apps.integration_1c.models import ExchangeLog

pytestmark = pytest.mark.django_db(databases=["default", "analytics"])


def _format(record: logging.LogRecord) -> dict[str, Any]:
    RequestIdFilter().filter(record)
    return json.loads(JsonFormatter().format(record))


def test_json_log_line_has_request_fields_and_id() -> None:
    record = logging.LogRecord("apps.request", logging.INFO, __file__, 1, "GET %s", ("/api/me/",), None)
    record.status, record.ms = 200, 12
    token = request_id.set("abc-123")
    try:
        data = _format(record)
    finally:
        request_id.reset(token)
    assert data["msg"] == "GET /api/me/" and data["level"] == "INFO" and data["logger"] == "apps.request"
    assert data["request_id"] == "abc-123" and data["status"] == 200 and data["ms"] == 12
    assert data["ts"].endswith("+00:00")


def test_json_log_keeps_ukrainian_text_and_the_traceback() -> None:
    try:
        raise ValueError("немає ціни")
    except ValueError:
        import sys

        record = logging.LogRecord("apps", logging.ERROR, __file__, 1, "Помилка", (), sys.exc_info())
    data = _format(record)
    assert data["msg"] == "Помилка" and data["request_id"] == "-"
    assert "ValueError: немає ціни" in data["exc"]


def test_every_log_line_of_a_request_carries_its_id(make_client: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="apps.request"):
        make_client("VIEWER").get("/api/me/", HTTP_X_REQUEST_ID="req-42")
    record = caplog.records[-1]
    RequestIdFilter().filter(record)
    assert record.request_id == "req-42" and record.status == 200 and record.path == "/api/me/"
    assert request_id.get() == "-"  # reset after the request


def test_metrics_need_the_token(client: Any, settings: Any) -> None:
    settings.DEBUG, settings.METRICS_TOKEN = False, ""
    assert client.get("/api/metrics/").status_code == 404
    settings.METRICS_TOKEN = "s3cret"
    assert client.get("/api/metrics/").status_code == 404
    assert client.get("/api/metrics/", HTTP_AUTHORIZATION="Bearer wrong").status_code == 404
    assert client.get("/api/metrics/", HTTP_AUTHORIZATION="Bearer s3cret").status_code == 200


def test_metrics_count_requests_by_route_and_report_dependencies(make_client: Any, settings: Any) -> None:
    settings.METRICS_TOKEN = "t"
    c = make_client("VIEWER")
    c.get("/api/me/")
    c.get("/api/recipes/999999/")
    ExchangeLog.objects.create(direction="IMPORT", status="PARTIAL", source="PUSH")
    r = c.get("/api/metrics/", HTTP_AUTHORIZATION="Bearer t")
    body = r.content.decode()
    assert r["Content-Type"].startswith("text/plain")
    assert 'cakeerp_http_requests_total{method="GET",route="me",status="2xx"}' in body
    assert 'route="recipe-detail",status="4xx"' in body
    assert 'cakeerp_http_request_duration_seconds_bucket{le="0.25",method="GET",route="me"}' in body
    assert 'cakeerp_dependency_up{dependency="postgres"} 1.0' in body
    assert 'cakeerp_dependency_up{dependency="analytics"} 1.0' in body
    assert "cakeerp_1c_last_import_ok 0.0" in body
    assert "cakeerp_1c_last_import_age_seconds" in body and "cakeerp_build_info" in body
    assert 'route="metrics"' not in body  # the scrape itself is not counted


def test_no_1c_import_yet_is_reported_as_minus_one(client: Any, settings: Any) -> None:
    settings.METRICS_TOKEN = "t"
    body = client.get("/api/metrics/", HTTP_AUTHORIZATION="Bearer t").content.decode()
    assert "cakeerp_1c_last_import_age_seconds -1.0" in body
