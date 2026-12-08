"""Посторінкова видача списків API (`?page=`, `?page_size=`); файл (`?format=pdf|xlsx`) — без сторінок."""

from collections.abc import Sequence
from typing import Any

from django.db.models import QuerySet
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from . import export


class Pagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 500
    #: most rows in a file (`?format=pdf|xlsx`)
    file_limit = export.MAX_ROWS

    def paginate_queryset(
        self, queryset: QuerySet[Any] | Sequence[Any], request: Request, view: APIView | None = None
    ) -> list[Any] | None:
        self._file = export.is_file(request)
        if self._file:  # the file holds the whole filtered list, up to the export limit
            return list(queryset[: self.file_limit])
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data: Any) -> Response:
        if getattr(self, "_file", False):
            return Response(data)
        return super().get_paginated_response(data)
