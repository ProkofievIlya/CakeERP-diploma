"""Доопрацювання OpenAPI-схеми (drf-spectacular), з якої генеруються типи фронтенду.

Схема — контракт між бекендом і `frontend/src/api/schema.d.ts`, тому відповіді описано точно:
поле, яке сервер завжди повертає, позначено обов'язковим, а приховані ціни — nullable.
"""

from __future__ import annotations

from typing import Any

#: Серіалізатори, що приховують грошові поля (HidePricesMixin): клас → назви полів.
HIDDEN_PRICE_FIELDS: dict[type, tuple[str, ...]] = {}


def _component_name(cls: type) -> str:
    """Назва компонента так, як її бере drf-spectacular: явна component_name або ім'я класу без «Serializer»."""
    annotation: dict[str, Any] = getattr(cls, "_spectacular_annotation", {}) or {}
    name = annotation.get("component_name")
    if name:
        return str(name)
    n = cls.__name__
    return n[: -len("Serializer")] if n.endswith("Serializer") and n != "Serializer" else n


#: integer limits Django takes from the database backend (smallint, integer, bigint): they differ between
#: SQLite (local runs) and PostgreSQL (CI, production), so they are left out to keep the schema identical
_DB_INT_LIMITS = {2**15 - 1, -(2**15), 2**31 - 1, -(2**31), 2**63 - 1, -(2**63)}


def _strip_db_int_limits(node: Any) -> None:
    if isinstance(node, dict):
        if node.get("type") == "integer":
            for k in ("maximum", "minimum"):
                if node.get(k) in _DB_INT_LIMITS:
                    del node[k]
            if node.get("format") == "int64" and "maximum" not in node:
                del node["format"]
        for v in node.values():
            _strip_db_int_limits(v)
    elif isinstance(node, list):
        for v in node:
            _strip_db_int_limits(v)


def _is_response(name: str) -> bool:
    # COMPONENT_SPLIT_REQUEST: вхідні компоненти мають суфікс Request (і префікс Patched для PATCH)
    return not name.endswith("Request") and not name.startswith("Patched")


#: файли вивантаження (apps/core/export.py): тіло — двійковий файл, а не JSON серіалізатора
_FILE_TYPES = ("application/pdf", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _binary_files(result: dict[str, Any]) -> None:
    for path in result.get("paths", {}).values():
        for op in path.values():
            for resp in (op.get("responses") or {}).values() if isinstance(op, dict) else ():
                for media, body in (resp.get("content") or {}).items():
                    if media in _FILE_TYPES:
                        body["schema"] = {"type": "string", "format": "binary"}


def complete_responses(result: dict[str, Any], generator: Any, request: Any, public: bool) -> dict[str, Any]:
    """Postprocessing hook: усі поля відповіді обов'язкові; приховані ціни можуть бути null;
    межі цілих чисел, що залежать від СУБД, прибрано (схема однакова на SQLite і PostgreSQL);
    PDF і Excel описано як двійковий файл."""
    _strip_db_int_limits(result)
    _binary_files(result)
    schemas: dict[str, Any] = result.get("components", {}).get("schemas", {})
    for name, comp in schemas.items():
        props = comp.get("properties")
        if comp.get("type") != "object" or not props or not _is_response(name):
            continue
        comp["required"] = sorted(props)
    for cls, fields in HIDDEN_PRICE_FIELDS.items():
        comp = schemas.get(_component_name(cls))
        if not comp:
            continue
        for f in fields:
            prop = comp.get("properties", {}).get(f)
            if prop is not None and "$ref" not in prop:
                prop["nullable"] = True
    return result
