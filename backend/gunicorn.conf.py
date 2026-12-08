"""Налаштування gunicorn, які не передаються прапорцями: збір метрик з усіх воркерів (воркери uvicorn, ASGI).

gunicorn читає цей файл сам (він лежить у робочому каталозі). Метрики Prometheus кожен воркер пише у файли
`PROMETHEUS_MULTIPROC_DIR`, а `/api/metrics/` зводить їх; каталог очищується при старті, щоб не тягнути
лічильники попереднього запуску (docs/MONITORING.md).
"""

import os
import shutil
from typing import Any

_dir = os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/cakeerp-metrics")  # noqa: S108 per-container
shutil.rmtree(_dir, ignore_errors=True)
os.makedirs(_dir, exist_ok=True)


def child_exit(server: Any, worker: Any) -> None:
    """Воркер завершився: його показники-«живі» значення більше не враховуються."""
    from prometheus_client import multiprocess

    multiprocess.mark_process_dead(worker.pid)
