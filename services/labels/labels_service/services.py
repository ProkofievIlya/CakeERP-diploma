"""Правила й запис: створення задач із завантажених файлів, рішення перевіряльника, приховування задач.

Обробники HTTP (routers) лише розбирають запит і викликають ці функції.
"""

from __future__ import annotations

import hashlib
import mimetypes
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

from label_audit.vector_formats import VECTOR_EXTENSIONS

from . import checks, jobs
from .auth import User
from .config import get_settings
from .i18n import tr
from .models import Decision, Job, JobFile, JobKind, JobStatus, now
from .recipe_reference import fetch_label, label_html, reference_file_name

LAYOUT_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".pdf"} | VECTOR_EXTENSIONS
REFERENCE_EXT = {".docx", ".rtf", ".odt", ".html", ".htm", ".txt"} | LAYOUT_EXT
BATCH_EXT = REFERENCE_EXT | {".json"}
LAYER_EXT = {".json"}
LAYER_SUFFIX = ".layer.json"
MAX_BATCH_FILES = 60
CHUNK = 1 << 20
# хто бачить і ховає чужі перевірки
MANAGER_ROLES = {"ADMIN", "HEAD_TECHNOLOGIST"}
PRESENT_REASON = "На макеті є"
ABSENT_REASON = "На макеті немає"


def _bad(message: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail=message)


@dataclass
class Upload:
    """Завантажений файл, уже записаний на диск сервісу (data_dir/files/upload-…)."""

    name: str
    path: Path
    content_type: str
    sha256: str


async def read_upload(upload: UploadFile, allowed: set[str]) -> Upload:
    """Файл із запиту — потоком на диск частинами по 1 МБ, з перевіркою розширення й розміру.

    Макет буває на сотні мегабайтів: у пам'яті одночасно лише одна частина.
    """
    name = jobs.safe_name(upload.filename or "")
    ext = Path(name).suffix.lower()
    if ext not in allowed:
        raise _bad(tr("Файл «{name}»: такий формат не підтримується.", name=name))
    settings = get_settings()
    settings.files_dir.mkdir(parents=True, exist_ok=True)
    target = settings.files_dir / f"upload-{uuid.uuid4().hex}{ext}"
    digest = hashlib.sha256()
    size = 0
    try:
        with target.open("wb") as handle:
            while chunk := await upload.read(CHUNK):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise _bad(tr("Файл «{name}» більший за {mb} МБ.", name=name, mb=settings.max_upload_mb))
                digest.update(chunk)
                handle.write(chunk)
        if not size:
            raise _bad(tr("Файл «{name}» порожній.", name=name))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return Upload(name, target, content_type(name), digest.hexdigest())


def content_type(name: str) -> str:
    """Тип файлу — за розширенням, а не за тим, що назвав браузер: інакше файл «x.png» з типом text/html
    або image/svg+xml сервіс потім віддав би як сторінку."""
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


async def _read_all(items: Sequence[tuple[UploadFile, set[str]]]) -> list[Upload]:
    """Кілька файлів запиту; якщо один не підійшов, уже записані прибираються з диска."""
    done: list[Upload] = []
    try:
        for upload, allowed in items:
            done.append(await read_upload(upload, allowed))
    except BaseException:
        for item in done:
            item.path.unlink(missing_ok=True)
        raise
    return done


def _check_layer(uploads: list[Upload]) -> None:
    """Текстовий шар має бути коректним JSON зі словами, інакше звірка впала б уже у фоні."""
    try:
        checks.read_text_layer(uploads[-1].path)
    except ValueError as exc:
        for item in uploads:
            item.path.unlink(missing_ok=True)
        raise _bad(tr("Текстовий шар PDF пошкоджений: {error}", error=str(exc))) from exc


def _attach(db: Session, job: Job, role: str, item: Upload, name: str | None = None) -> None:
    jobs.add_file(db, job, role, name or item.name, item.path, item.content_type, move=True, digest=item.sha256)


def _new_job(
    db: Session, user: User, kind: str, title: str, options: dict[str, Any] | None = None, recipe_id: int | None = None
) -> Job:
    job = Job(
        kind=kind,
        status=JobStatus.QUEUED,
        title=title[:255],
        options=options or {},
        recipe_id=recipe_id,
        created_by_id=user.id,
        created_by_name=user.name,
    )
    db.add(job)
    return job


def _queue(db: Session, job: Job) -> Job:
    db.commit()
    jobs.submit(job.id)
    db.refresh(job)
    return job


def _recipe_reference(db: Session, job: Job, user: User, recipe_id: int, role: str = "reference") -> None:
    label = fetch_label(recipe_id, user.token)
    jobs.add_file(db, job, role, reference_file_name(label), label_html(label).encode("utf-8"), "text/html")
    job.options = {**job.options, "recipe_name": label.get("name", "")}


async def create_audit(
    db: Session,
    user: User,
    layout: UploadFile,
    reference: UploadFile | None,
    recipe_id: int | None,
    options: dict[str, Any],
    text_layer: UploadFile | None = None,
) -> Job:
    """Звірка макета з еталоном: файл еталона або етикетка рецептури CakeERP.

    text_layer — текстовий шар PDF (JSON), коли браузер сам розтрював великий PDF у картинку.
    """
    if reference is None and recipe_id is None:
        raise _bad(tr("Додайте еталон: файл або рецептуру CakeERP."))
    uploads = await _read_all(
        [(layout, LAYOUT_EXT)]
        + ([(reference, REFERENCE_EXT)] if reference else [])
        + ([(text_layer, LAYER_EXT)] if text_layer else [])
    )
    name = uploads[0].name
    if text_layer is not None:
        _check_layer(uploads)
    job = _new_job(db, user, JobKind.AUDIT, name, options, recipe_id)
    _attach(db, job, "layout", uploads[0])
    if reference is not None:
        _attach(db, job, "reference", uploads[1])
        job.title = f"{name} ↔ {uploads[1].name}"[:255]
    else:
        assert recipe_id is not None
        _recipe_reference(db, job, user, recipe_id)
        job.title = f"{name} ↔ {job.options.get('recipe_name', recipe_id)}"[:255]
    if text_layer is not None:
        _attach(db, job, "text_layer", uploads[-1], name + LAYER_SUFFIX)
    return _queue(db, job)


async def create_batch(
    db: Session,
    user: User,
    files: Sequence[UploadFile],
    options: dict[str, Any],
    layers: Sequence[UploadFile] = (),
) -> Job:
    """Пакет: багато макетів і еталонів одразу; пари — за назвами або pairs.json.

    layers — текстові шари PDF, які браузер розтрював у картинки («<назва картинки>.layer.json»).
    """
    if len(files) < 2:
        raise _bad(tr("Для пакета потрібні щонайменше два файли."))
    if len(files) > MAX_BATCH_FILES:
        raise _bad(tr("У пакеті не більше {n} файлів.", n=MAX_BATCH_FILES))
    uploads = await _read_all([(upload, BATCH_EXT) for upload in files])
    names = [item.name for item in uploads]
    twice = next((name for name in names if names.count(name) > 1), None)
    if twice:
        for item in uploads:
            item.path.unlink(missing_ok=True)
        raise _bad(tr("Файл «{name}» додано двічі.", name=twice))
    layer_uploads = await _read_all([(upload, LAYER_EXT) for upload in layers])
    images = set(names)
    for layer in layer_uploads:
        if layer.name.removesuffix(LAYER_SUFFIX) not in images:
            for item in uploads + layer_uploads:
                item.path.unlink(missing_ok=True)
            raise _bad(tr("Текстовий шар «{name}» не має свого макета в пакеті.", name=layer.name))
    job = _new_job(db, user, JobKind.BATCH, f"Пакет: {len(files)} файлів", options)
    for item in uploads:
        _attach(db, job, "input", item)
    for layer in layer_uploads:
        _attach(db, job, "text_layer", layer)
    return _queue(db, job)


async def create_layout(db: Session, user: User, before: UploadFile, after: UploadFile) -> Job:
    """«Макет у макет»: затверджений (оригінал) і новий."""
    old, new = await _read_all([(before, LAYOUT_EXT), (after, LAYOUT_EXT)])
    a_name = "новий_" + new.name if old.name == new.name else new.name
    job = _new_job(db, user, JobKind.LAYOUT, f"{old.name} → {a_name}")
    _attach(db, job, "before", old)
    _attach(db, job, "after", new, a_name)
    return _queue(db, job)


async def create_layout_batch(
    db: Session, user: User, files: Sequence[UploadFile], pairs: list[list[int]] | None = None
) -> Job:
    """«Макет у макет» пакетом: готові пари з екрана або пари за артикулом у назві файлу."""
    if len(files) < 2:
        raise _bad(tr("Для пакета потрібні щонайменше два файли."))
    if len(files) > MAX_BATCH_FILES:
        raise _bad(tr("У пакеті не більше {n} файлів.", n=MAX_BATCH_FILES))
    uploads = await _read_all([(upload, LAYOUT_EXT) for upload in files])
    if pairs:
        job = _new_job(db, user, JobKind.LAYOUT, f"Макет у макет: {len(pairs)} пар", {"pairs": pairs})
    else:
        job = _new_job(db, user, JobKind.LAYOUT, f"Макет у макет: {len(files)} файлів")
    for item in uploads:
        _attach(db, job, "input", item)
    return _queue(db, job)


async def create_reference(
    db: Session,
    user: User,
    reference: UploadFile | None,
    recipe_id: int | None,
    new_reference: UploadFile | None,
) -> Job:
    """Перевірка еталона; з другим файлом — ще й «що змінилося» між старим і новим."""
    if reference is None and recipe_id is None:
        raise _bad(tr("Додайте еталон: файл або рецептуру CakeERP."))
    wanted = [upload for upload in (reference, new_reference) if upload is not None]
    uploads = await _read_all([(upload, REFERENCE_EXT) for upload in wanted])
    job = _new_job(db, user, JobKind.REFERENCE, "", recipe_id=recipe_id)
    if reference is not None:
        _attach(db, job, "reference", uploads[0])
        job.title = uploads[0].name
    else:
        assert recipe_id is not None
        _recipe_reference(db, job, user, recipe_id)
        job.title = str(job.options.get("recipe_name") or recipe_id)
    if new_reference is not None:
        _attach(db, job, "new_reference", uploads[-1])
        job.title = f"{job.title} → {uploads[-1].name}"[:255]
    return _queue(db, job)


async def create_translation(db: Session, user: User, layout: UploadFile, language: str) -> Job:
    """Переклад тексту макета українською; без моделей перекладу — 409 із поясненням."""
    languages = checks.translation_languages()
    if not languages:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=tr(
                "На цьому сервері перекладу немає: задайте ключ DEEPL_API_KEY або встановіть офлайн-моделі "
                "(docs/LABELS.md)."
            ),
        )
    if language != "auto" and language not in {lang["code"] for lang in languages}:
        raise _bad(tr("З цієї мови перекладу немає."))
    item = await read_upload(layout, LAYOUT_EXT)
    job = _new_job(db, user, JobKind.TRANSLATE, item.name, {"language": language})
    _attach(db, job, "layout", item)
    return _queue(db, job)


# ----------------------------------------------------------------------------------------- читання


def visible_jobs(user: User) -> Select[Job]:
    """Задачі, які бачить користувач: свої; керівники — усі. Приховані — ні."""
    query = select(Job).where(Job.deleted_at.is_(None))
    if user.role not in MANAGER_ROLES:
        query = query.where(Job.created_by_id == user.id)
    return query


def list_jobs(
    db: Session, user: User, kind: str | None, recipe_id: int | None, page: int, page_size: int, top_only: bool
) -> tuple[int, list[Job]]:
    query = visible_jobs(user)
    if kind:
        query = query.where(Job.kind == kind)
    if recipe_id is not None:
        query = query.where(Job.recipe_id == recipe_id)
    if top_only:
        query = query.where(Job.parent_id.is_(None))
    count = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(Job.created_at.desc(), Job.id.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return count, list(rows)


def get_job(db: Session, user: User, job_id: int) -> Job:
    """Задача з файлами (без N+1); чужа чи прихована — 404."""
    job: Job | None = db.scalar(visible_jobs(user).where(Job.id == job_id).options(selectinload(Job.files)))
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Перевірку не знайдено."))
    return job


def children(db: Session, job: Job) -> list[Job]:
    return list(db.scalars(select(Job).where(Job.parent_id == job.id, Job.deleted_at.is_(None)).order_by(Job.id)))


def get_file(db: Session, user: User, job_id: int, file_id: int) -> JobFile:
    job = get_job(db, user, job_id)
    item = next((f for f in job.files if f.id == file_id), None)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Файл не знайдено."))
    return item


# ----------------------------------------------------------------------------------------- зміни


def _valid_region(region: list[float]) -> list[float]:
    x, y, w, h = region
    if not all(0 <= v <= 1 for v in region) or w <= 0 or h <= 0 or x + w > 1.0001 or y + h > 1.0001:
        raise _bad(tr("Область задано неправильно."))
    return [round(v, 5) for v in region]


def rerun_options(old: Job, changes: dict[str, Any]) -> dict[str, Any]:
    """Параметри повторної перевірки: попередні + зміни повороту/області.

    Область задана в координатах повернутого макета, тому під час зміни повороту вона скидається,
    а під час зміни області поворот фіксується тим, з яким макет прочитано минулого разу.
    """
    options = dict(old.options or {})
    if not changes:
        return options
    if old.kind != JobKind.AUDIT:
        raise _bad(tr("Поворот і область є лише у звірці макета з еталоном."))
    previous_turns = (old.result or {}).get("quarter_turns", options.get("quarter_turns"))
    if "quarter_turns" in changes:
        turns = changes["quarter_turns"]
        if turns is not None and turns != previous_turns and "region" not in changes:
            options["region"] = None
        options["quarter_turns"] = turns
    elif "region" in changes and previous_turns is not None:
        options["quarter_turns"] = int(previous_turns)
    if "region" in changes:
        region = changes["region"]
        options["region"] = _valid_region(region) if region is not None else None
    return options


def rerun(db: Session, user: User, job_id: int, changes: dict[str, Any] | None = None) -> Job:
    """Та сама перевірка ще раз (після рішень перевіряльника, нової версії рушія, з іншим поворотом чи областю)."""
    old = get_job(db, user, job_id)
    if old.parent_id is not None or old.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        raise _bad(tr("Цю перевірку зараз не можна повторити."))
    options = rerun_options(old, changes or {})
    job = _new_job(db, user, old.kind, old.title, options, old.recipe_id)
    for item in old.files:
        if item.role in jobs.INPUT_ROLES and item.data is None and not jobs.stored_path(item).is_file():
            raise _bad(tr("Файл «{name}» більше не зберігається на сервері: завантажте його ще раз.", name=item.name))
    for item in old.files:
        if item.role in jobs.INPUT_ROLES:
            jobs.add_file(db, job, item.role, item.name, jobs.content(item), item.content_type, digest=item.sha256)
    return _queue(db, job)


def hide(db: Session, user: User, job_id: int) -> None:
    """Приховати перевірку (фізично не видаляється). Свою — автор, будь-яку — керівник."""
    job = get_job(db, user, job_id)
    if job.created_by_id != user.id and user.role not in MANAGER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=tr("Недостатньо прав."))
    job.deleted_at = now()
    for child in children(db, job):
        child.deleted_at = job.deleted_at
    db.commit()


def decide(db: Session, user: User, job_id: int, index: int, action: str, reason: str) -> Job:
    """Рішення за рядком звірки; діє на всі звірки з цим еталоном. Результат задачі перераховується."""
    job = get_job(db, user, job_id)
    if job.kind != JobKind.AUDIT or job.status != JobStatus.DONE or not job.result:
        raise _bad(tr("Рішення можна приймати лише в завершеній звірці макета."))
    rows: list[dict[str, Any]] = job.result.get("issues", [])
    if not 0 <= index < len(rows):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Рядок звірки не знайдено."))
    row = rows[index]
    reference_sha = str(job.result.get("reference_sha256") or "")
    fingerprint = str(row["fingerprint"])
    existing = db.scalar(
        select(Decision).where(Decision.reference_sha == reference_sha, Decision.fingerprint == fingerprint)
    )
    if action == "revert":
        if existing is None or existing.revoked_at is not None:
            raise _bad(tr("За цим рядком немає рішення."))
        existing.revoked_at = now()
    else:
        if action == "not_error":
            # як «Це не помилка друку» у десктопі: будь-який рядок, але лише з причиною
            if not reason.strip():
                raise _bad(tr("Напишіть, чому це не помилка друку."))
        elif not row.get("decidable"):
            raise _bad(tr("Цей рядок закривається лише як «Не помилка друку» з причиною або виправленням макета."))
        decision = existing or Decision(reference_sha=reference_sha, fingerprint=fingerprint)
        decision.action = "absent" if action == "absent" else "dismiss"
        decision.reason = reason.strip() or (ABSENT_REASON if action == "absent" else PRESENT_REASON)
        decision.source = dict(row.get("source") or {})
        decision.created_by_id = user.id
        decision.created_by_name = user.name
        decision.created_at = now()
        decision.revoked_at = None
        if existing is None:
            db.add(decision)
    db.flush()
    job.result = checks.reapply_decisions(job.result, jobs.decisions_for(db, reference_sha))
    job.verdict = str(job.result.get("verdict") or job.verdict)
    db.commit()
    return get_job(db, user, job_id)


def decide_layout(db: Session, user: User, job_id: int, pair: int, region: int, decision: str, reason: str) -> Job:
    """Рішення перевіряльника за місцем «макет у макет»: «помилка», «не помилка» або скасувати.

    Відсотки й вердикт пари та задачі перераховуються; рішення лишаються в історії й ідуть у протокол.
    """
    import copy

    job = get_job(db, user, job_id)
    if job.kind != JobKind.LAYOUT or job.status != JobStatus.DONE or not job.result:
        raise _bad(tr("Рішення можна приймати лише в завершеній перевірці «макет у макет»."))
    result = copy.deepcopy(job.result)
    pairs: list[dict[str, Any]] = result.get("pairs", [])
    if not 0 <= pair < len(pairs) or not 0 <= region < len(pairs[pair].get("regions", [])):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Місце не знайдено."))
    decisions: dict[str, Any] = pairs[pair].setdefault("decisions", {})
    if decision == "clear":
        decisions.pop(str(region), None)
    else:
        decisions[str(region)] = {
            "decision": decision,
            "reason": reason.strip(),
            "by": user.name,
            "at": now().isoformat(timespec="seconds"),
        }
    checks.apply_layout_decisions(pairs[pair])
    job.result = result
    job.verdict = checks.layouts_verdict(pairs)
    db.commit()
    return get_job(db, user, job_id)


def layout_sheet(db: Session, user: User, job_id: int) -> tuple[str, bytes]:
    """Word-протокол рішень «макет у макет» з місцями «було / стало»."""
    job = get_job(db, user, job_id)
    if job.kind != JobKind.LAYOUT or job.status != JobStatus.DONE or not job.result:
        raise _bad(tr("Протокол рішень є лише в завершеній перевірці «макет у макет»."))
    previews: dict[str, bytes] = {}
    for item in job.files:
        if item.role.startswith(("before_", "after_")):
            data = jobs.content(item)
            previews[item.role] = data if isinstance(data, bytes) else data.read_bytes()
    return checks.layout_sheet(job.result, previews, user.name)


def set_marks(db: Session, user: User, job_id: int, indices: list[int]) -> Job:
    """Зелені позначки «це помилка» за рядками звірки (для Word «Зберегти позначені»)."""
    job = _done_audit(db, user, job_id)
    count = len(job.result.get("issues", [])) if job.result else 0
    if any(not 0 <= i < count for i in indices):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Рядок звірки не знайдено."))
    job.result = {**(job.result or {}), "marked": sorted(set(indices))}
    db.commit()
    return get_job(db, user, job_id)


def error_sheet(db: Session, user: User, job_id: int, partial: bool) -> tuple[str, bytes]:
    """Word з помилками звірки: усі незакриті або лише позначені рядки."""
    job = _done_audit(db, user, job_id)
    try:
        return checks.error_sheet(job.result or {}, partial)
    except ValueError as exc:
        raise _bad(
            tr("Позначте хоча б один рядок зеленою галочкою.") if partial else tr("Немає помилок для збереження.")
        ) from exc


def _done_audit(db: Session, user: User, job_id: int) -> Job:
    job = get_job(db, user, job_id)
    if job.kind != JobKind.AUDIT or job.status != JobStatus.DONE or not job.result:
        raise _bad(tr("Рішення можна приймати лише в завершеній звірці макета."))
    return job
