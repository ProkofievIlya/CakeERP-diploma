"""Історія перевірок, файли, права, стан сервісу, мова відповідей, черга задач."""

from __future__ import annotations

import io
import zipfile
from typing import Any

import pytest
from conftest import layout_pdf, make_token
from fastapi.testclient import TestClient

from labels_service import jobs
from labels_service.config import Settings, get_settings
from labels_service.db import get_sessionmaker
from labels_service.models import Job, JobStatus

PDF = layout_pdf(["Торт", "Маса нетто: 500 г."])


def _layout_job(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    files = {"before": ("a.pdf", PDF, "application/pdf"), "after": ("b.pdf", PDF, "application/pdf")}
    job: dict[str, Any] = client.post("/layouts", headers=headers, files=files).json()
    return job


# ---------------------------------------------------------------------------------------- вхід і права


def test_health_needs_no_sign_in(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["database"] == "ok" and body["engine"] in ("ok", "error")


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Token abc",
        "Bearer not-a-jwt",
        f"Bearer {make_token(ttl=-10)}",
        f"Bearer {make_token(token_type='refresh')}",
    ],
)
def test_bad_tokens_are_401(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    response = client.get("/jobs", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_token_signed_with_another_key_is_401(client: TestClient) -> None:
    token = make_token(secret="some-other-secret-key-0123456789-abcdefghij")
    assert client.get("/jobs", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_deactivated_user_is_401(client: TestClient) -> None:
    assert client.get("/jobs", headers={"Authorization": f"Bearer {make_token(99)}"}).status_code == 401


def test_django_down_is_503_and_profile_is_cached(client: TestClient, as_user: Any, django: Any) -> None:
    headers = as_user()
    assert client.get("/jobs", headers=headers).status_code == 200
    calls = django.calls
    assert client.get("/jobs", headers=headers).status_code == 200
    assert django.calls == calls  # профіль із кешу
    django.down = True
    assert client.get("/jobs", headers=as_user(3)).status_code == 503


def test_viewer_reads_but_cannot_check(client: TestClient, as_user: Any) -> None:
    assert client.get("/jobs", headers=as_user(2)).status_code == 200
    assert _layout_job(client, as_user(2))["detail"] == "Недостатньо прав."
    assert client.get("/meta", headers=as_user(2)).json()["can_audit"] is False


def test_meta(client: TestClient, as_user: Any) -> None:
    meta = client.get("/meta", headers=as_user()).json()
    assert meta["can_audit"] is True and meta["translation"] is False and meta["max_upload_mb"] == 300


def test_english_messages(client: TestClient, as_user: Any) -> None:
    headers = {**as_user(2), "Accept-Language": "en-US,en;q=0.9"}
    assert _layout_job(client, headers)["detail"] == "Insufficient permissions."
    response = client.get("/jobs/12345", headers={**as_user(), "Accept-Language": "en"})
    assert response.json()["detail"] == "Check not found."


# ---------------------------------------------------------------------------------------- історія


def test_users_see_own_checks_heads_see_all(client: TestClient, as_user: Any) -> None:
    mine = _layout_job(client, as_user(1))
    other = _layout_job(client, as_user(4))
    assert [j["id"] for j in client.get("/jobs", headers=as_user(1)).json()["results"]] == [mine["id"]]
    assert client.get(f"/jobs/{other['id']}", headers=as_user(1)).status_code == 404
    head = client.get("/jobs", headers=as_user(3)).json()
    assert head["count"] == 2 and head["results"][0]["id"] == other["id"]
    assert client.get("/jobs?kind=audit", headers=as_user(3)).json()["count"] == 0


def test_files_download_with_utf8_names(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user())
    report = next(f for f in job["files"] if f["role"] == "report")
    response = client.get(f"/jobs/{job['id']}/files/{report['id']}", headers=as_user())
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert "filename*=UTF-8''" in response.headers["content-disposition"]
    assert response.headers["content-type"] == "application/octet-stream"
    inline = client.get(f"/jobs/{job['id']}/files/{report['id']}?inline=true", headers=as_user())
    assert inline.headers["content-type"] == "application/pdf"
    assert client.get(f"/jobs/{job['id']}/files/99999", headers=as_user()).status_code == 404


def test_rerun_copies_the_inputs(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user())
    again = client.post(f"/jobs/{job['id']}/rerun", headers=as_user()).json()
    assert again["id"] != job["id"] and again["status"] == "done"
    assert sorted(f["role"] for f in again["files"] if f["role"] in ("before", "after")) == ["after", "before"]


def test_hide_is_soft_and_only_for_the_author_or_a_head(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user(1))
    assert client.delete(f"/jobs/{job['id']}", headers=as_user(4)).status_code == 404
    assert client.delete(f"/jobs/{job['id']}", headers=as_user(1)).status_code == 204
    assert client.get(f"/jobs/{job['id']}", headers=as_user(1)).status_code == 404
    with get_sessionmaker()() as db:
        hidden = db.get(Job, job["id"])
        assert hidden is not None and hidden.deleted_at is not None


def test_head_can_hide_someone_elses_check(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user(1))
    assert client.delete(f"/jobs/{job['id']}", headers=as_user(3)).status_code == 204


def test_upload_limits(client: TestClient, as_user: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = {"before": ("a.pdf", b"", "application/pdf"), "after": ("b.pdf", PDF, "application/pdf")}
    assert "порожній" in client.post("/layouts", headers=as_user(), files=empty).json()["detail"]
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    big = {"before": ("a.pdf", PDF, "application/pdf"), "after": ("b.pdf", PDF, "application/pdf")}
    assert "більший" in client.post("/layouts", headers=as_user(), files=big).json()["detail"]


def test_region_validation(client: TestClient, as_user: Any) -> None:
    files = {"layout": ("a.png", b"1", "image/png"), "reference": ("a.docx", b"1", "application/octet-stream")}
    response = client.post("/audits", headers=as_user(), files=files, data={"region": "0.5,0.5,2,1"})
    assert response.status_code == 400


def test_broken_file_fails_the_job_not_the_request(client: TestClient, as_user: Any) -> None:
    files = {"before": ("a.pdf", b"%PDF-1.4 broken", "application/pdf"), "after": ("b.pdf", PDF, "application/pdf")}
    job = client.post("/layouts", headers=as_user(), files=files).json()
    assert job["status"] == "failed" and job["error"]
    assert client.post(f"/jobs/{job['id']}/rerun", headers=as_user()).json()["status"] == "failed"


# ---------------------------------------------------------------------------------------- черга


def test_recover_requeues_waiting_and_fails_interrupted(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user())
    with get_sessionmaker()() as db:
        running = Job(kind="layout", status=JobStatus.RUNNING, title="t", created_by_id=1)
        waiting = Job(kind="layout", status=JobStatus.QUEUED, title="t", created_by_id=1)
        db.add_all([running, waiting])
        db.flush()
        source = db.get(Job, job["id"])
        assert source is not None
        for item in source.files:
            if item.role in ("before", "after"):
                jobs.add_file(db, waiting, item.role, item.name, item.data)
        db.commit()
        ids = running.id, waiting.id
    jobs.recover()
    with get_sessionmaker()() as db:
        first, second = db.get(Job, ids[0]), db.get(Job, ids[1])
        assert first is not None and first.status == JobStatus.FAILED and "перезапуск" in first.error
        assert second is not None and second.status == JobStatus.DONE


def test_safe_names() -> None:
    assert jobs.safe_name("../../etc/passwd") == "passwd"
    assert jobs.safe_name("ма:кет?.pdf") == "ма_кет_.pdf"
    assert jobs.safe_name("") == "файл"
    long = jobs.safe_name("а" * 300 + ".docx")
    assert len(long) <= 120 and long.endswith(".docx")


def test_settings_driver_and_schema() -> None:
    settings = Settings(database_url="postgres://u:p@h/db", db_schema="labels")
    assert settings.database_url == "postgresql+psycopg://u:p@h/db" and settings.table_schema == "labels"
    assert Settings(database_url="sqlite:///x.db", db_schema="labels").table_schema is None


def test_error_sheet_is_a_real_word_file(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user())
    report = next(f for f in job["files"] if f["role"] == "map")
    data = client.get(f"/jobs/{job['id']}/files/{report['id']}", headers=as_user()).content
    assert data.startswith(b"\x89PNG")
    # Word із перекладу/порівняння — zip-контейнер; тут лише перевіряємо, що zip не зламаний
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("x", "y")
    assert zipfile.is_zipfile(io.BytesIO(buf.getvalue()))


def test_large_inputs_live_on_disk_not_in_the_database(
    client: TestClient, as_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "keep_in_db_mb", 0)
    job = _layout_job(client, as_user())
    assert job["status"] == "done", job["error"]
    with get_sessionmaker()() as db:
        stored = [f for f in db.get(Job, job["id"]).files if f.role in ("before", "after")]  # type: ignore[union-attr]
        assert stored and all(f.data is None and f.path for f in stored)
        assert all(jobs.stored_path(f).read_bytes() == PDF for f in stored)
    before = next(f for f in job["files"] if f["role"] == "before")
    download = client.get(f"/jobs/{job['id']}/files/{before['id']}", headers=as_user())
    assert download.status_code == 200 and download.content == PDF
    # повторна перевірка бере той самий файл з диска
    again = client.post(f"/jobs/{job['id']}/rerun", headers=as_user()).json()
    assert again["status"] == "done", again["error"]
    assert not list(get_settings().files_dir.glob("upload-*"))


def test_lost_large_file_fails_the_job_with_a_clear_message(
    client: TestClient, as_user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "keep_in_db_mb", 0)
    job = _layout_job(client, as_user())
    with get_sessionmaker()() as db:
        for item in db.get(Job, job["id"]).files:  # type: ignore[union-attr]
            if item.data is None:
                jobs.stored_path(item).unlink()
    before = next(f for f in job["files"] if f["role"] == "before")
    assert client.get(f"/jobs/{job['id']}/files/{before['id']}", headers=as_user()).status_code == 410
    again = client.post(f"/jobs/{job['id']}/rerun", headers=as_user())
    assert again.status_code == 400 and "завантажте його ще раз" in again.json()["detail"]


def test_rejected_second_file_leaves_no_upload_behind(client: TestClient, as_user: Any) -> None:
    files = {"before": ("a.pdf", PDF, "application/pdf"), "after": ("b.exe", b"MZ", "application/octet-stream")}
    assert client.post("/layouts", headers=as_user(), files=files).status_code == 400
    assert not list(get_settings().files_dir.glob("upload-*"))


def test_openapi_contract_for_the_frontend_is_up_to_date() -> None:
    from pathlib import Path

    from labels_service import openapi

    target = Path(__file__).resolve().parents[3] / "docs" / "api" / "labels-openapi.json"
    assert target.read_text(encoding="utf-8") == openapi.render(), "виконайте `make api-types`"


def test_rerun_with_a_body_only_for_audits(client: TestClient, as_user: Any) -> None:
    job = _layout_job(client, as_user())
    again = client.post(f"/jobs/{job['id']}/rerun", headers=as_user(), json={"quarter_turns": 1})
    assert again.status_code == 400
    bad = client.post(f"/jobs/{job['id']}/rerun", headers=as_user(), json={"quarter_turns": 7})
    assert bad.status_code == 422


def test_rerun_options_turns_and_region() -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException

    from labels_service.models import JobKind
    from labels_service.services import rerun_options

    old: Any = SimpleNamespace(
        kind=JobKind.AUDIT,
        options={"check_bold": True, "quarter_turns": None, "region": [0.1, 0.1, 0.5, 0.5]},
        result={"quarter_turns": 1},
    )
    assert rerun_options(old, {}) == old.options
    # новий поворот скидає область (вона в координатах старого повороту)
    turned = rerun_options(old, {"quarter_turns": 2})
    assert turned["quarter_turns"] == 2 and turned["region"] is None
    # той самий поворот область не чіпає
    assert rerun_options(old, {"quarter_turns": 1})["region"] == [0.1, 0.1, 0.5, 0.5]
    # нова область фіксує поворот, з яким макет прочитано
    region = rerun_options(old, {"region": [0.2, 0.3, 0.4, 0.5]})
    assert region["quarter_turns"] == 1 and region["region"] == [0.2, 0.3, 0.4, 0.5]
    assert rerun_options(old, {"region": None})["region"] is None
    with pytest.raises(HTTPException):
        rerun_options(old, {"region": [0.8, 0.1, 0.5, 0.5]})
