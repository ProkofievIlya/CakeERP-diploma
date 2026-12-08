# Типові команди розробки. Запуск з кореня репозиторію.
.PHONY: api-schema labels-api-schema api-types

# OpenAPI-схема бекенду → docs/api/openapi.yaml (перевіряє tests/test_schema.py)
api-schema:
	cd backend && python manage.py spectacular --file ../docs/api/openapi.yaml --fail-on-warn

# Контракт сервісу етикеток → docs/api/labels-openapi.json (перевіряє services/labels/tests)
labels-api-schema:
	cd services/labels && python -m labels_service.openapi ../../docs/api/labels-openapi.json

# Схеми → TypeScript-типи фронтенду (frontend/src/api/schema.d.ts, labels-schema.d.ts) і Postman-колекція (docs/api)
api-types: api-schema labels-api-schema
	cd frontend && npm run gen:api
	cd backend && python manage.py postman_collection
