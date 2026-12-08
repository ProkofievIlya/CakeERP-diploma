"""Застосунок FastAPI сервісу етикеток.

Запуск: uvicorn labels_service.main:app --port 8100. Фронтенд CakeERP звертається до нього за адресою
/labels-api/… (проксі Vite або Nginx), тому документація OpenAPI — /labels-api/docs.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response

from . import __version__, jobs, translation_models
from .config import get_settings
from .i18n import pick_language, set_language
from .routers import router

log = logging.getLogger("labels_service")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Старт: папка даних, кеш рушія в ній, перезапуск задач із черги. Зупинка — без нових задач."""
    settings = get_settings()
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    # кеш читання макетів і розпізнаних еталонів рушія — у папці даних сервісу
    os.environ.setdefault("LABEL_AUDIT_HOME", str(Path(settings.data_dir).resolve() / "engine"))
    if not settings.inline_jobs:
        jobs.recover()
        # власний сервер без DeepL: моделі перекладу докачуються у фоні (LABELS_TRANSLATION_DOWNLOAD)
        translation_models.start_background()
    yield
    jobs.shutdown()


def create_app() -> FastAPI:
    """Фабрика застосунку (тести створюють свій екземпляр)."""
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    docs = os.environ.get("LABELS_DOCS", "1") == "1"
    app = FastAPI(
        title="CakeERP — сервіс етикеток",
        version=__version__,
        description=(
            "Перевірка макетів етикеток (колишня програма Labels): звірка макета з еталоном (OCR, жирний шрифт, "
            "числа, штрихкод), «макет у макет», перевірка еталона, переклад. Вхід — JWT CakeERP."
        ),
        root_path=os.environ.get("LABELS_ROOT_PATH", ""),
        # опис API (/docs, /openapi.json) — для розробки; на сервері LABELS_DOCS=0 прибирає його з інтернету
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def language(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        set_language(pick_language(request.headers.get("accept-language")))
        return await call_next(request)

    app.include_router(router)
    return app


app = create_app()
