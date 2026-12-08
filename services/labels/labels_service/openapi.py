"""OpenAPI-контракт сервісу етикеток у файл (docs/api/labels-openapi.json): з нього фронтенд генерує типи.

python -m labels_service.openapi ../../docs/api/labels-openapi.json
python -m labels_service.openapi --check ../../docs/api/labels-openapi.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def schema() -> dict[str, Any]:
    """Схема API так, як її бачить фронтенд за проксі /labels-api."""
    from .main import create_app

    data: dict[str, Any] = create_app().openapi()
    return data


def render() -> str:
    return json.dumps(schema(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    check = "--check" in argv
    paths = [a for a in argv if not a.startswith("--")]
    target = Path(paths[0] if paths else "../../docs/api/labels-openapi.json")
    text = render()
    if check:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            print(f"{target} застарів: виконайте `make api-types`.")
            return 1
        print("Контракт сервісу етикеток актуальний.")
        return 0
    target.write_text(text, encoding="utf-8")
    print(f"Записано {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
