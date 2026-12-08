"""`manage.py translations extract|compile|check`: англійські переклади бекенду без GNU gettext."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.core import po


class Command(BaseCommand):
    help = (
        "Англійський переклад повідомлень API: extract (нові рядки в locale/en/.../django.po), "
        "compile (.po → .mo), check (усі рядки перекладено, .mo актуальний)."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("action", choices=["extract", "compile", "check"])

    def handle(self, *args: Any, action: str, **opts: Any) -> None:
        if action == "extract":
            entries = po.read_po()
            ids = po.extract_ids()
            po.write_po({k: entries.get(k, "") for k in ids})
            new = sum(1 for k in ids if not entries.get(k))
            self.stdout.write(f"{len(ids)} рядків, без перекладу: {new}")
        elif action == "compile":
            po.MO.write_bytes(po.mo_bytes(po.read_po()))
            self.stdout.write("django.mo оновлено")
        else:
            errs = po.problems()
            if errs:
                raise CommandError("\n".join(errs))
            self.stdout.write("Усі рядки перекладено")
