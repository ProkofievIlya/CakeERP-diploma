"""Postman-колекція з OpenAPI-схеми (docs/api/openapi.yaml → docs/api/CakeERP.postman_collection.json).

Колекція будується зі схеми детерміновано (той самий вхід — той самий файл), тож її перевіряє тест, як і саму
схему. Усередині: папка «Вхід» із запитом токена (скрипт тесту зберігає access у змінну колекції), далі папки
за тегами API; авторизація Bearer {{access}} на рівні колекції; тіла запитів — приклади, зібрані зі схеми.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

SCHEMA_URL = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
#: fixed id: re-generating the file does not create a "new" collection on import
COLLECTION_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "cakeerp/postman"))
METHODS = ("get", "post", "put", "patch", "delete")
LOGIN_ENDPOINT = "/api/auth/token/"
SAVE_TOKEN = [
    "const data = pm.response.json();",
    "pm.test('Токен отримано', () => pm.expect(data.access).to.be.a('string'));",
    "pm.collectionVariables.set('access', data.access);",
    "pm.collectionVariables.set('refresh', data.refresh);",
]


def _resolve(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if not ref:
        return node
    name = ref.rsplit("/", 1)[-1]
    return dict(schema["components"]["schemas"][name])


def sample(schema: dict[str, Any], node: dict[str, Any], depth: int = 0) -> Any:
    """Приклад значення за схемою: обов'язкові поля об'єкта, перший варіант enum, порожні рядки."""
    node = _resolve(schema, node)
    if depth > 4:
        return None
    for key in ("allOf", "oneOf", "anyOf"):
        if node.get(key):
            return sample(schema, node[key][0], depth + 1)
    if "enum" in node:
        values = [v for v in node["enum"] if v not in (None, "")]
        return values[0] if values else None
    kind = node.get("type")
    if kind == "object" or "properties" in node:
        props: dict[str, Any] = node.get("properties", {})
        required = node.get("required") or list(props)
        return {k: sample(schema, props[k], depth + 1) for k in required if k in props and not props[k].get("readOnly")}
    if kind == "array":
        item = sample(schema, node.get("items", {}), depth + 1)
        return [] if item is None else [item]
    if kind == "integer":
        return 1
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return False
    fmt = node.get("format")
    if fmt == "date":
        return "2026-01-01"
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "decimal" or node.get("pattern", "").startswith("^-?\\d"):
        return "1.000"
    return ""


def _url(path: str, params: list[dict[str, Any]]) -> dict[str, Any]:
    postman_path = re.sub(r"\{(\w+)\}", r":\1", path)
    url: dict[str, Any] = {
        "raw": "{{baseUrl}}" + postman_path,
        "host": ["{{baseUrl}}"],
        "path": [p for p in postman_path.strip("/").split("/") if p],
    }
    variables = [
        {
            "key": p["name"],
            "value": "1" if p.get("schema", {}).get("type") == "integer" else "",
            "description": p.get("description", ""),
        }
        for p in params
        if p.get("in") == "path"
    ]
    query = [
        {"key": p["name"], "value": "", "disabled": True, "description": p.get("description", "")}
        for p in params
        if p.get("in") == "query"
    ]
    if variables:
        url["variable"] = variables
    if query:
        url["query"] = query
    return url


def _request(schema: dict[str, Any], path: str, method: str, op: dict[str, Any], shared: list[Any]) -> dict[str, Any]:
    params = [_resolve(schema, p) for p in (*shared, *op.get("parameters", []))]
    request: dict[str, Any] = {
        "method": method.upper(),
        "header": [{"key": "Accept-Language", "value": "{{lang}}"}],
        "url": _url(path, params),
        "description": (op.get("description") or op.get("summary") or "").strip(),
    }
    if not op.get("security") or {} in op.get("security", []):
        request["auth"] = {"type": "noauth"}
    content = op.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        body = sample(schema, content["application/json"].get("schema", {}))
        if path == LOGIN_ENDPOINT:
            body = {"username": "{{username}}", "password": "{{password}}"}
        request["header"].append({"key": "Content-Type", "value": "application/json"})
        request["body"] = {"mode": "raw", "raw": json.dumps(body, ensure_ascii=False, indent=2)}
    elif "multipart/form-data" in content:
        request["body"] = {"mode": "formdata", "formdata": [{"key": "file", "type": "file", "src": []}]}
    item: dict[str, Any] = {"name": f"{method.upper()} {path}", "request": request}
    if path == LOGIN_ENDPOINT:
        item["event"] = [{"listen": "test", "script": {"type": "text/javascript", "exec": SAVE_TOKEN}}]
    return item


def build(schema: dict[str, Any]) -> dict[str, Any]:
    """Колекція Postman v2.1 з OpenAPI-схеми."""
    folders: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(schema["paths"]):
        ops = schema["paths"][path]
        shared = ops.get("parameters", [])
        for method in METHODS:
            if method in ops:
                tag = (ops[method].get("tags") or ["api"])[0]
                folders.setdefault(tag, []).append(_request(schema, path, method, ops[method], shared))
    # the token request first: every other request needs the access token it saves
    auth = sorted(folders.pop("auth", []), key=lambda i: i["request"]["url"]["raw"] != "{{baseUrl}}" + LOGIN_ENDPOINT)
    hint = "Вхід: спершу «POST /api/auth/token/» — токен збережеться в змінну access сам."
    items = [{"name": "auth", "description": hint, "item": auth}]
    items += [{"name": tag, "item": folders[tag]} for tag in sorted(folders)]
    info = schema.get("info", {})
    return {
        "info": {
            "_postman_id": COLLECTION_ID,
            "name": info.get("title", "API"),
            "description": (
                f"{info.get('description', '')}\n\nЗгенеровано з docs/api/openapi.yaml (make api-types). "
                "Змінні колекції: baseUrl, username, password, lang; access заповнює запит токена."
            ),
            "schema": SCHEMA_URL,
        },
        "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{access}}", "type": "string"}]},
        "variable": [
            {"key": "baseUrl", "value": "http://localhost:8000"},
            {"key": "username", "value": "admin"},
            {"key": "password", "value": "admin12345"},
            {"key": "lang", "value": "uk"},
            {"key": "access", "value": ""},
            {"key": "refresh", "value": ""},
        ],
        "item": items,
    }
