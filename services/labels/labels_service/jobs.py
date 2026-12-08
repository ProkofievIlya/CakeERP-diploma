"""Черга перевірок: задача пишеться в базу, виконується у фоновому потоці, стан і прогрес — у таблиці job.

Розпізнавання макета триває від кількох секунд до кількох хвилин, тож HTTP-запит лише ставить задачу
(202), а фронтенд опитує GET /jobs/<id>. Потоків стільки, скільки LABELS_WORKERS (за замовчуванням 1:
Tesseract і OpenCV їдять пам'ять, а сервер має 2 ГБ на все). Після перезапуску задачі в черзі
ставляться знову, а ті, що виконувались, позначаються як перервані.
"""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from label_audit.vector_formats import convert, converted_name, is_vector

from . import checks
from .config import get_settings
from .db import get_sessionmaker
from .models import Decision, Job, JobFile, JobKind, JobStatus, now

log = logging.getLogger("labels_service")

_EXECUTOR: ThreadPoolExecutor | None = None
_EXECUTOR_LOCK = threading.Lock()
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
INPUT_ROLES = ("layout", "reference", "before", "after", "new_reference", "input", "text_layer")


def safe_name(name: str) -> str:
    """Назва файлу без шляху й небезпечних знаків; розширення зберігається (за ним рушій розпізнає тип)."""
    base = _UNSAFE.sub("_", Path(name or "файл").name).strip(" .") or "файл"
    if len(base) > 120:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 110 - len(ext)] + dot + ext) if dot else base[:120]
    return base


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    """Відбиток великого файлу частинами, без читання в пам'ять цілком."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stored_path(item: JobFile) -> Path:
    """Де на диску лежить великий файл задачі."""
    return get_settings().files_dir / item.path


def content(item: JobFile) -> bytes | Path:
    """Вміст файлу задачі: байти з бази або шлях до файлу на диску."""
    return item.data if item.data is not None else stored_path(item)


def add_file(
    db: Session,
    job: Job,
    role: str,
    name: str,
    data: bytes | Path,
    content_type: str = "",
    *,
    move: bool = False,
    digest: str = "",
) -> JobFile:
    """Файл задачі: невеликий — у базу (PostgreSQL bytea, після перезапуску контейнера не губиться),
    більший за LABELS_KEEP_IN_DB_MB — на диск сервісу (data_dir/files), у базі лише шлях.

    data — байти або шлях до файлу; move=True — це щойно завантажений тимчасовий файл, його можна забрати.
    """
    settings = get_settings()
    item = JobFile(
        job=job,
        role=role,
        name=safe_name(name),
        content_type=content_type or "application/octet-stream",
    )
    if isinstance(data, bytes):
        item.data, item.size, item.sha256 = data, len(data), sha256(data)
    else:
        item.size = data.stat().st_size
        item.sha256 = digest or file_sha256(data)
        if item.size <= settings.keep_in_db_bytes:
            item.data = data.read_bytes()
            if move:
                data.unlink(missing_ok=True)
        else:
            files_dir = settings.files_dir.resolve()
            source = data.resolve()
            if move or source.parent == files_dir:
                target = source
                if move:
                    target = files_dir / f"{uuid.uuid4().hex}{Path(item.name).suffix.lower()}"
                    source.replace(target)
            else:
                target = files_dir / f"{uuid.uuid4().hex}{Path(item.name).suffix.lower()}"
                shutil.copyfile(source, target)
            item.path = target.name
    db.add(item)
    return item


def _executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(max_workers=max(1, get_settings().workers), thread_name_prefix="labels-job")
        return _EXECUTOR


def submit(job_id: int) -> None:
    """Ставить задачу у виконання (у тестах — одразу в цьому ж потоці)."""
    if get_settings().inline_jobs:
        execute(job_id)
    else:
        _executor().submit(execute, job_id)


def release_memory() -> None:
    """Після задачі повернути системі звільнену пам'ять: glibc тримає її в купі, і на сервері з 512 МБ наступна
    задача стартувала б уже з сотнями «зайнятих» мегабайтів."""
    import contextlib
    import ctypes
    import gc

    gc.collect()
    with contextlib.suppress(OSError, AttributeError):  # не Linux/glibc (Windows, macOS, musl)
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def recover() -> None:
    """Старт сервісу: перервані задачі — помилка, задачі в черзі — знову у виконання;
    недозавантажені тимчасові файли (обірване з'єднання) прибираються."""
    files_dir = get_settings().files_dir
    files_dir.mkdir(parents=True, exist_ok=True)
    for leftover in files_dir.glob("upload-*"):
        leftover.unlink(missing_ok=True)
    with get_sessionmaker()() as db:
        for job in db.scalars(select(Job).where(Job.status == JobStatus.RUNNING)):
            job.status = JobStatus.FAILED
            job.error = "Перевірку перервав перезапуск сервісу. Запустіть її ще раз."
            job.finished_at = now()
        db.commit()
        queued = list(db.scalars(select(Job.id).where(Job.status == JobStatus.QUEUED, Job.parent_id.is_(None))))
    for job_id in queued:
        submit(job_id)


def shutdown() -> None:
    """Зупинка сервісу: нові задачі не приймаються, поточна дочитується."""
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is not None:
            _EXECUTOR.shutdown(wait=False, cancel_futures=True)
            _EXECUTOR = None


class _Progress:
    """Прогрес задачі в базу, не частіше разу на секунду (рушій повідомляє про кожен крок)."""

    def __init__(self, db: Session, job: Job, start: float = 0.0, span: float = 1.0) -> None:
        self.db, self.job, self.start, self.span = db, job, start, span
        self._last = 0.0

    def __call__(self, fraction: float, message: str) -> None:
        self.job.progress = round(min(0.99, self.start + max(0.0, min(1.0, fraction)) * self.span), 3)
        self.job.stage = message[:255]
        if time.monotonic() - self._last >= 1.0:
            self._last = time.monotonic()
            self.db.commit()


def _materialize(job: Job, workdir: Path) -> dict[str, list[Path]]:
    """Вхідні файли задачі на диск: <робоча папка>/in/<роль>/<назва>; AI, EPS і SVG — одразу PDF."""
    paths: dict[str, list[Path]] = {}
    for item in job.files:
        if item.role not in INPUT_ROLES:
            continue
        folder = workdir / "in" / item.role
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / item.name
        vector = is_vector(item.name)
        if vector:
            # оригінал AI/EPS/SVG — окремо, у папці ролі лише PDF (пакет шукає пари за назвами файлів)
            source = workdir / "src" / item.role
            source.mkdir(parents=True, exist_ok=True)
            path = source / item.name
        if item.data is not None:
            path.write_bytes(item.data)
        else:
            stored = stored_path(item)
            if not stored.is_file():
                raise FileNotFoundError(
                    f"Файл «{item.name}» не знайдено на сервері (сервіс перезапускався?). Завантажте його ще раз."
                )
            try:
                path.symlink_to(stored.resolve())
            except OSError:
                shutil.copyfile(stored, path)
        if vector:
            path = convert(path, folder)
        paths.setdefault(item.role, []).append(path)
    return paths


def decisions_for(db: Session, reference_sha: str) -> list[checks.DecisionIn]:
    """Рішення перевіряльника для еталона з таким відбитком."""
    rows = db.scalars(select(Decision).where(Decision.reference_sha == reference_sha, Decision.revoked_at.is_(None)))
    return [checks.DecisionIn(r.fingerprint, r.action, r.reason, r.created_by_name) for r in rows]


def _audit_options(options: dict[str, Any]) -> dict[str, Any]:
    region = options.get("region")
    turns = options.get("quarter_turns")
    return {
        "check_bold": bool(options.get("check_bold", True)),
        "quarter_turns": int(turns) if turns is not None else None,
        "region": tuple(float(v) for v in region) if region else None,
    }


def _run(db: Session, job: Job, workdir: Path) -> checks.Output:
    settings = get_settings()
    progress = _Progress(db, job)
    inputs = _materialize(job, workdir)
    if job.kind == JobKind.AUDIT:
        layout, reference = inputs["layout"][0], inputs["reference"][0]
        return checks.run_audit(
            layout,
            reference,
            workdir,
            checked_by=job.created_by_name,
            decisions=decisions_for(db, sha256(reference.read_bytes())),
            preview_side=settings.preview_side,
            progress=progress,
            text_layer=next(iter(inputs.get("text_layer", [])), None),
            **_audit_options(job.options),
        )
    if job.kind == JobKind.LAYOUT:
        notes: list[str] = []
        if "before" in inputs:
            pairs = [(inputs["before"][0], inputs["after"][0])]
        elif job.options.get("pairs"):
            files = inputs.get("input", [])
            pairs = [(files[int(a)], files[int(b)]) for a, b in job.options["pairs"]]
        else:
            pairs, notes = checks.layout_pairs(inputs.get("input", []))
        if not pairs:
            raise ValueError("Не знайдено жодної пари «оригінал → новий макет». " + " ".join(notes))
        return checks.run_layouts(
            pairs,
            workdir,
            checked_by=job.created_by_name,
            notes=notes,
            preview_side=settings.preview_side,
            progress=progress,
        )
    if job.kind == JobKind.REFERENCE:
        new = inputs.get("new_reference")
        return checks.run_reference(
            inputs["reference"][0],
            workdir,
            checked_by=job.created_by_name,
            new_reference=new[0] if new else None,
            progress=progress,
        )
    if job.kind == JobKind.TRANSLATE:
        return checks.run_translate(
            inputs["layout"][0],
            workdir,
            checked_by=job.created_by_name,
            language=str(job.options.get("language") or "auto"),
            progress=progress,
            machine=_deepl_machine,
        )
    if job.kind == JobKind.BATCH:
        return _run_batch(db, job, workdir, inputs.get("input", []))
    raise ValueError(f"Невідомий вид перевірки: {job.kind}")


def _deepl_machine(source: str) -> Any:
    """DeepL для мов, які він знає, якщо задано ключ; інакше None — офлайн-моделі.

    Якщо є й офлайн-моделі цієї мови, вони — запасні: DeepL вичерпав ліміт чи недоступний — переклад не падає.
    """
    from . import deepl

    key = get_settings().deepl_api_key
    if not key or source not in deepl.SOURCES:
        return None
    machine = deepl.DeepLMachine(source, key, get_sessionmaker())
    try:
        from label_audit.translator import MachineTranslator, translation_chain

        translation_chain(source)
    except Exception:  # офлайн-моделей цієї мови немає: лише DeepL
        return machine
    return deepl.FallbackMachine(machine, lambda: MachineTranslator(source))


def _run_batch(db: Session, job: Job, workdir: Path, files: list[Path]) -> checks.Output:
    """Пакет: пари «макет + еталон» за назвами або pairs.json; кожна пара — окрема дочірня звірка."""
    folder = files[0].parent if files else workdir / "in" / "input"
    pairs, notes = checks.batch_pairs(folder)
    if not pairs:
        raise ValueError("Не знайдено жодної пари «макет + еталон». " + " ".join(notes))
    by_name = {item.name: item for item in job.files if item.role == "input"}
    # AI/EPS/SVG у папці пакета вже PDF: пара знаходить свій оригінал за новою назвою
    by_name.update({converted_name(n): i for n, i in list(by_name.items()) if is_vector(n)})
    layers = {item.name: item for item in job.files if item.role == "text_layer"}
    layer_paths = {path.name: path for path in workdir.glob("in/text_layer/*")}
    lines: list[dict[str, Any]] = []
    for index, (image, reference) in enumerate(pairs):
        child = Job(
            kind=JobKind.AUDIT,
            status=JobStatus.RUNNING,
            title=f"{image.name} ↔ {reference.name}",
            options=dict(job.options),
            parent_id=job.id,
            created_by_id=job.created_by_id,
            created_by_name=job.created_by_name,
            started_at=now(),
        )
        db.add(child)
        for role, source in (("layout", image), ("reference", reference)):
            stored = by_name[source.name]
            add_file(db, child, role, source.name, content(stored), stored.content_type, digest=stored.sha256)
        layer = layers.get(image.name + ".layer.json")
        if layer is not None:
            add_file(db, child, "text_layer", layer.name, content(layer), layer.content_type, digest=layer.sha256)
        job.stage = f"Пара {index + 1} з {len(pairs)}: {image.name}"[:255]
        db.commit()
        child_dir = workdir / f"pair-{index}"
        child_dir.mkdir()
        line: dict[str, Any] = {"job": child.id, "name": image.stem, "layout": image.name, "reference": reference.name}
        try:
            out = checks.run_audit(
                image,
                reference,
                child_dir,
                checked_by=job.created_by_name,
                decisions=decisions_for(db, sha256(reference.read_bytes())),
                preview_side=get_settings().preview_side,
                progress=_Progress(db, job, index / len(pairs), 1 / len(pairs)),
                text_layer=layer_paths.get(image.name + ".layer.json"),
                **_audit_options(job.options),
            )
            _finish(db, child, out)
            stats = out.result["stats"]
            line.update(
                verdict=out.verdict,
                verdict_title=out.result["verdict_title"],
                critical=stats["critical"],
                warning=stats["warning"],
                match_ratio=stats["match_ratio"],
            )
        except Exception as exc:
            log.exception("Пара %s не перевірена", image.name)
            child.status, child.error, child.finished_at = (
                JobStatus.FAILED,
                str(exc)[:2000] or type(exc).__name__,
                now(),
            )
            line.update(
                verdict="error", verdict_title=f"помилка: {exc}"[:200], critical=None, warning=None, match_ratio=None
            )
        db.commit()
        lines.append(line)
    lines.sort(key=lambda r: checks.batch_line_rank(str(r["verdict_title"]), int(r["warning"] or 0), str(r["name"])))
    verdicts = {line["verdict"] for line in lines}
    verdict = next((v for v in ("error", "fail", "review", "ok") if v in verdicts), "")
    return checks.Output({"lines": lines, "notes": notes}, verdict, [])


def _finish(db: Session, job: Job, out: checks.Output) -> None:
    for item in out.files:
        add_file(db, job, item.role, item.name, item.data, item.content_type)
    job.result = out.result
    job.verdict = out.verdict
    job.status = JobStatus.DONE
    job.progress = 1.0
    job.stage = "Готово"
    job.finished_at = now()


def execute(job_id: int) -> None:
    """Виконує задачу: файли на диск → рушій → результат і файли в базу. Помилка пишеться в задачу."""
    settings = get_settings()
    root = Path(settings.data_dir) / "jobs"
    root.mkdir(parents=True, exist_ok=True)
    with get_sessionmaker()() as db:
        job = db.get(Job, job_id)
        if job is None or job.status != JobStatus.QUEUED:
            return
        job.status = JobStatus.RUNNING
        job.started_at = now()
        job.stage = "Починаю"
        db.commit()
        workdir = Path(tempfile.mkdtemp(prefix=f"job-{job_id}-", dir=root))
        try:
            out = _run(db, job, workdir)
            _finish(db, job, out)
        except Exception as exc:
            log.exception("Задача %s не виконана", job_id)
            db.rollback()
            job = db.get(Job, job_id)
            assert job is not None
            job.status = JobStatus.FAILED
            job.error = (str(exc) or type(exc).__name__)[:2000]
            job.finished_at = now()
        finally:
            db.commit()
            shutil.rmtree(workdir, ignore_errors=True)
            release_memory()
