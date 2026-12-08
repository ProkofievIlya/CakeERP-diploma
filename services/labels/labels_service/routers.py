"""HTTP-шар сервісу: розбір запиту, права, відповідь. Правила — у services.py, рушій — у checks.py."""

from __future__ import annotations

import json
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import __version__, checks, jobs, services, translation_models
from .auth import PERM_AUDIT, Auditor, Viewer
from .db import get_db
from .i18n import tr
from .models import Job
from .schemas import (
    DecisionIn,
    HealthOut,
    JobBrief,
    JobDetail,
    JobFileOut,
    JobPage,
    LanguageOut,
    LayoutDecisionIn,
    MarksIn,
    MetaOut,
    RerunIn,
)

router = APIRouter()
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
INLINE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/tiff", "image/bmp", "application/pdf"}
Db = Annotated[Session, Depends(get_db)]


def _region(value: str | None) -> list[float] | None:
    """Область «читати тільки тут»: «x,y,w,h» частками макета (0…1)."""
    if not value:
        return None
    try:
        parts = [float(v) for v in value.split(",")]
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=tr("Область задано неправильно.")) from exc
    if len(parts) != 4 or not all(0 <= v <= 1 for v in parts) or parts[2] <= 0 or parts[3] <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=tr("Область задано неправильно."))
    return parts


def _pairs(value: str | None, count: int) -> list[list[int]] | None:
    """Пари «оригінал → новий», які людина бачила на екрані: номери файлів запиту."""
    if not value:
        return None
    try:
        raw = json.loads(value)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=tr("Пари файлів задано неправильно.")) from exc
    ok = isinstance(raw, list) and 0 < len(raw) <= count
    pairs: list[list[int]] = []
    for item in raw if ok else []:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v < count for v in item)
            or item[0] == item[1]
        ):
            ok = False
            break
        pairs.append([int(item[0]), int(item[1])])
    if not ok:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=tr("Пари файлів задано неправильно."))
    return pairs


def _detail(db: Session, job: Job) -> JobDetail:
    out = JobDetail.model_validate(job)
    out.files = [JobFileOut.model_validate(f) for f in job.files]
    out.children = [JobBrief.model_validate(c) for c in services.children(db, job)]
    return out


# ------------------------------------------------------------------------------------- стан


@router.get("/health", response_model=HealthOut, tags=["Стан"], summary="Стан сервісу (без входу)")
def health(db: Db) -> HealthOut:
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        database = "error"
    engine = "ok" if not checks.readiness() else "error"
    return HealthOut(status="ok" if database == engine == "ok" else "degraded", database=database, engine=engine)


@router.get("/meta", response_model=MetaOut, tags=["Стан"], summary="Що вміє сервіс на цьому сервері")
def meta(user: Viewer) -> MetaOut:
    from .config import get_settings

    problems = checks.readiness()
    state = translation_models.status()
    languages = checks.translation_languages()
    return MetaOut(
        version=__version__,
        engine_ok=not problems,
        problems=problems,
        translation=bool(languages),
        translation_languages=[LanguageOut(**lang) for lang in languages],
        translation_engine=checks.translation_engine(),
        translation_preparing=state["preparing"],
        translation_problems=state["failed"],
        max_upload_mb=get_settings().max_upload_mb,
        raster_megapixels=get_settings().raster_megapixels,
        can_audit=user.can(PERM_AUDIT),
    )


# ------------------------------------------------------------------------------------- нові перевірки


@router.post(
    "/audits", response_model=JobDetail, status_code=202, tags=["Перевірки"], summary="Звірка макета з еталоном"
)
async def create_audit(
    db: Db,
    user: Auditor,
    layout: Annotated[UploadFile, File(description="Макет: JPG, PNG, TIFF, BMP, WebP або PDF")],
    reference: Annotated[
        UploadFile | None, File(description="Еталон: Word, RTF, ODT, HTML, текст, PDF чи скан")
    ] = None,
    recipe_id: Annotated[int | None, Form(description="Замість файлу: етикетка рецептури CakeERP")] = None,
    check_bold: Annotated[bool, Form()] = True,
    quarter_turns: Annotated[
        int | None, Form(ge=0, le=3, description="Поворот макета чвертями; порожньо — сам")
    ] = None,
    region: Annotated[str | None, Form(description="Читати тільки область «x,y,w,h» (частки макета)")] = None,
    text_layer: Annotated[
        UploadFile | None,
        File(description="Текстовий шар PDF (JSON), коли браузер сам розтрював великий PDF у картинку"),
    ] = None,
) -> JobDetail:
    options = {"check_bold": check_bold, "quarter_turns": quarter_turns, "region": _region(region)}
    job = await services.create_audit(db, user, layout, reference, recipe_id, options, text_layer)
    return _detail(db, job)


@router.post(
    "/batches", response_model=JobDetail, status_code=202, tags=["Перевірки"], summary="Пакет пар «макет + еталон»"
)
async def create_batch(
    db: Db,
    user: Auditor,
    files: Annotated[list[UploadFile], File(description="Макети й еталони; пари — за назвою або pairs.json")],
    check_bold: Annotated[bool, Form()] = True,
    layers: Annotated[
        list[UploadFile] | None,
        File(description="Текстові шари розтрованих PDF: «<назва картинки>.layer.json»"),
    ] = None,
) -> JobDetail:
    job = await services.create_batch(db, user, files, {"check_bold": check_bold}, layers or [])
    return _detail(db, job)


@router.post("/layouts", response_model=JobDetail, status_code=202, tags=["Перевірки"], summary="Макет у макет")
async def create_layout(
    db: Db,
    user: Auditor,
    before: Annotated[UploadFile, File(description="Затверджений макет (оригінал)")],
    after: Annotated[UploadFile, File(description="Новий макет")],
) -> JobDetail:
    return _detail(db, await services.create_layout(db, user, before, after))


@router.post(
    "/layouts/batch", response_model=JobDetail, status_code=202, tags=["Перевірки"], summary="Макет у макет пакетом"
)
async def create_layout_batch(
    db: Db,
    user: Auditor,
    files: Annotated[list[UploadFile], File(description="Оригінали й нові макети; пари — за артикулом у назві")],
    pairs: Annotated[
        str | None,
        Form(
            description="Готові пари, JSON [[оригінал, новий], …] — номери файлів у files (з 0). "
            "Без поля пари складає сервер за артикулом у назві"
        ),
    ] = None,
) -> JobDetail:
    return _detail(db, await services.create_layout_batch(db, user, files, _pairs(pairs, len(files))))


@router.post("/references", response_model=JobDetail, status_code=202, tags=["Перевірки"], summary="Перевірка еталона")
async def create_reference(
    db: Db,
    user: Auditor,
    reference: Annotated[UploadFile | None, File(description="Еталон (Word, PDF, скан…)")] = None,
    recipe_id: Annotated[int | None, Form(description="Замість файлу: етикетка рецептури CakeERP")] = None,
    new_reference: Annotated[UploadFile | None, File(description="Новий еталон: показати, що змінилося")] = None,
) -> JobDetail:
    return _detail(db, await services.create_reference(db, user, reference, recipe_id, new_reference))


@router.post(
    "/translations",
    response_model=JobDetail,
    status_code=202,
    tags=["Перевірки"],
    summary="Переклад макета українською",
)
async def create_translation(
    db: Db,
    user: Auditor,
    layout: Annotated[UploadFile, File(description="Макет іноземною мовою")],
    language: Annotated[str, Form(description="Код мови або auto")] = "auto",
) -> JobDetail:
    return _detail(db, await services.create_translation(db, user, layout, language))


# ------------------------------------------------------------------------------------- історія


@router.get("/jobs", response_model=JobPage, tags=["Історія"], summary="Перевірки: свої, керівникам — усі")
def list_jobs(
    db: Db,
    user: Viewer,
    kind: Annotated[Literal["audit", "batch", "layout", "reference", "translate"] | None, Query()] = None,
    recipe_id: Annotated[int | None, Query()] = None,
    top_only: Annotated[bool, Query(description="Без пар усередині пакета")] = True,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> JobPage:
    count, rows = services.list_jobs(db, user, kind, recipe_id, page, page_size, top_only)
    return JobPage(count=count, results=[JobBrief.model_validate(r) for r in rows])


@router.get("/jobs/{job_id}", response_model=JobDetail, tags=["Історія"], summary="Перевірка з результатом")
def get_job(db: Db, user: Viewer, job_id: int) -> JobDetail:
    return _detail(db, services.get_job(db, user, job_id))


@router.get(
    "/jobs/{job_id}/files/{file_id}",
    tags=["Історія"],
    summary="Файл перевірки (макет, протокол, Word, PDF, карта різниць)",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def get_file(db: Db, user: Viewer, job_id: int, file_id: int, inline: bool = False) -> Response:
    item = services.get_file(db, user, job_id, file_id)
    disposition = "inline" if inline else "attachment"
    ascii_name = item.name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    headers = {
        "Content-Disposition": f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(item.name)}",
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    }
    # у браузері відкриваються лише растрові картинки й PDF; HTML-протокол і SVG (у ньому бувають скрипти) —
    # тільки завантаженням. Тип — за розширенням: старі задачі зберегли тип, який назвав браузер.
    kind = services.content_type(item.name)
    media = kind if inline and kind in INLINE_TYPES else "application/octet-stream"
    if media != "application/pdf":  # вбудований переглядач PDF у Chrome не працює в пісочниці
        headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; sandbox"
    if item.data is None:
        path = jobs.stored_path(item)
        if not path.is_file():
            raise HTTPException(status.HTTP_410_GONE, detail=tr("Файл більше не зберігається на сервері."))
        return FileResponse(path, media_type=media, headers=headers)
    return Response(content=item.data, media_type=media, headers=headers)


@router.post(
    "/jobs/{job_id}/rerun", response_model=JobDetail, status_code=202, tags=["Історія"], summary="Перевірити ще раз"
)
def rerun(db: Db, user: Auditor, job_id: int, body: RerunIn | None = None) -> JobDetail:
    changes = body.model_dump(include=body.model_fields_set) if body else {}
    return _detail(db, services.rerun(db, user, job_id, changes))


@router.post(
    "/jobs/{job_id}/issues/{index}/decision",
    response_model=JobDetail,
    tags=["Історія"],
    summary="Рішення перевіряльника за рядком звірки",
)
def decide(db: Db, user: Auditor, job_id: int, index: int, body: DecisionIn) -> JobDetail:
    return _detail(db, services.decide(db, user, job_id, index, body.action, body.reason))


@router.put(
    "/jobs/{job_id}/layout/{pair}/regions/{region}",
    response_model=JobDetail,
    tags=["Історія"],
    summary="Рішення перевіряльника за місцем «макет у макет»",
)
def decide_layout(db: Db, user: Auditor, job_id: int, pair: int, region: int, body: LayoutDecisionIn) -> JobDetail:
    return _detail(db, services.decide_layout(db, user, job_id, pair, region, body.decision, body.reason))


@router.get(
    "/jobs/{job_id}/layout-sheet",
    tags=["Історія"],
    summary="Word-протокол рішень «макет у макет»: місця «було / стало»",
    response_class=Response,
    responses={200: {"content": {DOCX: {}}}},
)
def layout_sheet(db: Db, user: Viewer, job_id: int) -> Response:
    name, data = services.layout_sheet(db, user, job_id)
    return _docx(name, data)


@router.put(
    "/jobs/{job_id}/marks",
    response_model=JobDetail,
    tags=["Історія"],
    summary="Зелені позначки «це помилка» за рядками звірки",
)
def set_marks(db: Db, user: Auditor, job_id: int, body: MarksIn) -> JobDetail:
    return _detail(db, services.set_marks(db, user, job_id, body.indices))


@router.get(
    "/jobs/{job_id}/error-sheet",
    tags=["Історія"],
    summary="Word з помилками: усі незакриті або лише позначені",
    response_class=Response,
    responses={200: {"content": {DOCX: {}}}},
)
def error_sheet(
    db: Db,
    user: Viewer,
    job_id: int,
    marked: Annotated[bool, Query(description="Лише рядки з зеленою позначкою")] = False,
) -> Response:
    name, data = services.error_sheet(db, user, job_id, marked)
    return _docx(name, data)


def _docx(name: str, data: bytes) -> Response:
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    headers = {"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"}
    return Response(content=data, media_type=DOCX, headers=headers)


@router.delete("/jobs/{job_id}", status_code=204, tags=["Історія"], summary="Приховати перевірку (не видаляється)")
def hide(db: Db, user: Auditor, job_id: int) -> Response:
    services.hide(db, user, job_id)
    return Response(status_code=204)
