"""Рішення перевіряльника: «на макеті є», «на макеті немає», повернення — без повторного читання макета."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from label_audit.models import Issue, Stats
from labels_service import checks
from labels_service.db import get_sessionmaker
from labels_service.models import Decision, Job


def _done_audit(user_id: int = 1, reference_sha: str = "a" * 64) -> int:
    review = Issue("review", "warning", "Зберігати", "Зберігат", "Невпевнено прочитано.", (10, 10, 50, 20), 0, [(0, 0)])
    number = Issue("number", "critical", "500", "600", "Інше число.", (10, 40, 30, 20), 1, [(1, 2)])
    stats = Stats(ref_tokens=10, matched_tokens=9, critical=1, warning=1)
    result = {
        "stats": checks.stats_json(stats),
        "issues": [checks.issue_json(i, issue, issue) for i, issue in enumerate([review, number])],
        "reference_sha256": reference_sha,
        "verdict": "fail",
        "product": "Торт",
        "reference_kind": "docx",
        "reference": [
            {"index": 0, "source": "body", "tokens": [{"index": 0, "text": "Зберігати", "bold": False}]},
            {"index": 1, "source": "body", "tokens": [{"index": 2, "text": "500", "bold": True}]},
        ],
    }
    with get_sessionmaker()() as db:
        job = Job(kind="audit", status="done", title="т", result=result, created_by_id=user_id, created_by_name="Олена")
        db.add(job)
        db.commit()
        return job.id


def _decide(client: TestClient, headers: dict[str, str], job_id: int, index: int, action: str) -> Any:
    return client.post(f"/jobs/{job_id}/issues/{index}/decision", headers=headers, json={"action": action})


def test_present_hides_the_row_and_survives_the_next_check(client: TestClient, as_user: Any) -> None:
    job_id = _done_audit()
    response = _decide(client, as_user(), job_id, 0, "present")
    assert response.status_code == 200, response.text
    row = response.json()["result"]["issues"][0]
    assert row["dismissed"] and row["dismiss_reason"] == "На макеті є" and row["dismissed_by"] == "Олена Технолог"
    assert response.json()["result"]["stats"]["warning"] == 0
    # наступна звірка з тим самим еталоном бачить рішення
    from labels_service.jobs import decisions_for

    with get_sessionmaker()() as db:
        assert [d.action for d in decisions_for(db, "a" * 64)] == ["dismiss"]


def test_absent_turns_the_row_into_a_defect_and_revert_restores_it(client: TestClient, as_user: Any) -> None:
    job_id = _done_audit()
    data = _decide(client, as_user(), job_id, 0, "absent").json()
    row = data["result"]["issues"][0]
    assert row["kind"] == "missing" and row["severity"] == "critical" and row["decided"]
    assert data["result"]["stats"]["critical"] == 2 and data["verdict"] == "fail"
    data = _decide(client, as_user(), job_id, 0, "revert").json()
    row = data["result"]["issues"][0]
    assert row["kind"] == "review" and not row["dismissed"] and not row["decided"]
    with get_sessionmaker()() as db:
        decision = db.query(Decision).one()  # не видалено фізично
        assert decision.revoked_at is not None
    # повторне рішення відновлює той самий запис
    assert _decide(client, as_user(), job_id, 0, "present").status_code == 200
    with get_sessionmaker()() as db:
        assert db.query(Decision).one().revoked_at is None


def test_wrong_number_cannot_be_closed(client: TestClient, as_user: Any) -> None:
    job_id = _done_audit()
    response = _decide(client, as_user(), job_id, 1, "present")
    assert response.status_code == 400
    assert "Не помилка друку" in response.json()["detail"]


@pytest.mark.parametrize(("index", "action", "code"), [(5, "present", 404), (0, "revert", 400), (0, "maybe", 422)])
def test_bad_decisions(client: TestClient, as_user: Any, index: int, action: str, code: int) -> None:
    job_id = _done_audit()
    assert _decide(client, as_user(), job_id, index, action).status_code == code


def test_decisions_need_the_audit_permission(client: TestClient, as_user: Any) -> None:
    job_id = _done_audit(user_id=2)
    assert _decide(client, as_user(2), job_id, 0, "present").status_code == 403


def test_decisions_only_for_finished_audits(client: TestClient, as_user: Any) -> None:
    with get_sessionmaker()() as db:
        job = Job(kind="layout", status="done", title="т", result={}, created_by_id=1)
        db.add(job)
        db.commit()
        job_id = job.id
    assert _decide(client, as_user(), job_id, 0, "present").status_code == 400


def test_not_error_closes_any_row_but_needs_a_reason(client: TestClient, as_user: Any) -> None:
    job_id = _done_audit()
    url = f"/jobs/{job_id}/issues/1/decision"
    assert client.post(url, headers=as_user(), json={"action": "not_error"}).status_code == 400
    data = client.post(url, headers=as_user(), json={"action": "not_error", "reason": "Штамп типографії"}).json()
    row = data["result"]["issues"][1]
    assert row["dismissed"] and row["dismiss_reason"] == "Штамп типографії"
    assert data["result"]["stats"]["critical"] == 0


def test_marks_and_error_sheets(client: TestClient, as_user: Any) -> None:
    from io import BytesIO

    import docx

    job_id = _done_audit()
    sheet = client.get(f"/jobs/{job_id}/error-sheet?marked=true", headers=as_user())
    assert sheet.status_code == 400 and "зеленою" in sheet.json()["detail"]
    data = client.put(f"/jobs/{job_id}/marks", headers=as_user(), json={"indices": [1, 1]}).json()
    assert data["result"]["marked"] == [1]
    assert client.put(f"/jobs/{job_id}/marks", headers=as_user(), json={"indices": [9]}).status_code == 404
    sheet = client.get(f"/jobs/{job_id}/error-sheet?marked=true", headers=as_user())
    assert sheet.status_code == 200
    text = "\n".join(p.text for p in docx.Document(BytesIO(sheet.content)).paragraphs)
    assert "лише позначені" in text and "600" in text and "Зберігат." not in text
    text = "\n".join(
        p.text
        for p in docx.Document(BytesIO(client.get(f"/jobs/{job_id}/error-sheet", headers=as_user()).content)).paragraphs
    )
    assert "усі помилки" in text and "Зберігат" in text and "600" in text
    # рішення не губить позначки
    data = _decide(client, as_user(), job_id, 0, "present").json()
    assert data["result"]["marked"] == [1]
