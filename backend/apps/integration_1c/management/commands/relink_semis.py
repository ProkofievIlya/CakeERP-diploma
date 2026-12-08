"""Виправлення даних після обміну з 1С: напівфабрикати зі складу рецептур як НФ, синоніми назв рецептур з 1С.

Безпечно запускати повторно; виконується під час кожного старту контейнера (entrypoint.sh).
"""

from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.integration_1c import matching, services
from apps.recipes.models import Recipe, RecipeAlias


class Command(BaseCommand):
    help = "Переводить напівфабрикати з 1С зі «сировини» в НФ у чернетках і додає синоніми назв рецептур з 1С"

    def handle(self, *args: Any, **options: Any) -> None:
        with transaction.atomic():
            stats = services.relink_semis()
            known = set(RecipeAlias.objects.values_list("alias_key", flat=True))
            added = 0
            for rec in Recipe.objects.filter(scope="PRODUCTION").exclude(external_id="").only("id", "name"):
                if matching.normalize(rec.name) not in known:
                    matching.remember_recipe_alias(rec, rec.name, "1C", confirmed=True)
                    known.add(matching.normalize(rec.name))
                    added += 1
        self.stdout.write(f"НФ у складі: {stats}; нових синонімів рецептур: {added}")
