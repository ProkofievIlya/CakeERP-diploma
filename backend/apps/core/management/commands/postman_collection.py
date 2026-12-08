"""`manage.py postman_collection`: Postman-колекція з docs/api/openapi.yaml (див. apps/core/postman.py)."""

import json
from pathlib import Path
from typing import Any

import yaml
from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.postman import build

DOCS_API = Path(settings.BASE_DIR).parent / "docs" / "api"


class Command(BaseCommand):
    help = "Будує Postman-колекцію з OpenAPI-схеми (make api-types робить це сам)"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--schema", default=str(DOCS_API / "openapi.yaml"))
        parser.add_argument("--out", default=str(DOCS_API / "CakeERP.postman_collection.json"))

    def handle(self, *args: Any, **opts: Any) -> None:
        schema = yaml.safe_load(Path(opts["schema"]).read_text(encoding="utf-8"))
        collection = build(schema)
        text = json.dumps(collection, ensure_ascii=False, indent=2) + "\n"
        Path(opts["out"]).write_text(text, encoding="utf-8")
        count = sum(len(folder["item"]) for folder in collection["item"])
        self.stdout.write(f"{opts['out']}: {count} запитів")
