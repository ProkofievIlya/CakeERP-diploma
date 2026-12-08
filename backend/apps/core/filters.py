"""Пошук у списках API (`?search=`), який не сповільнюється на великих довідниках.

Стандартний `SearchFilter` DRF для полів через зв'язок «один-до-багатьох» (наприклад, синоніми рецептури
`aliases__name`) загортає весь відфільтрований запит у корельований `EXISTS (... LEFT JOIN ...)`. PostgreSQL
виконує його для кожного рядка таблиці, і на 1,5 тис. рецептур пошук займав секунди, а під навантаженням —
десятки секунд (docs/LOAD-TESTING.md). Тут умова за пов'язаним полем — некорельований підзапит `pk IN (...)`:
результат той самий, дублікатів немає, план — один прохід по кожній таблиці.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Model, Q, QuerySet
from rest_framework import filters
from rest_framework.request import Request


class SearchFilter(filters.SearchFilter):
    """`SearchFilter` DRF, у якому поля через зв'язок шукаються підзапитом `pk IN (...)` замість `EXISTS`."""

    def filter_queryset(self, request: Request, queryset: QuerySet[Any], view: Any) -> QuerySet[Any]:
        search_fields = self.get_search_fields(view, request)
        terms = self.get_search_terms(request)
        if not search_fields or not terms:
            return queryset
        own: list[str] = []
        related: list[str] = []
        for field in map(str, search_fields):
            lookup = self.construct_search(field, queryset)
            (related if self.must_call_distinct(queryset, [field]) else own).append(lookup)
        model: type[Model] = queryset.model
        for term in terms:  # every word must be found, as in DRF
            cond = Q()
            for lookup in own:
                cond |= Q(**{lookup: term})
            for lookup in related:
                cond |= Q(pk__in=model._base_manager.filter(**{lookup: term}).values("pk"))
            queryset = queryset.filter(cond)
        return queryset
