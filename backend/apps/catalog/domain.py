"""Константи домену (з CakeLab app/src/shared/domain.ts, перекладені українською)."""

import re

from django.utils.translation import gettext_lazy as _l

ALLERGENS = {
    "GLUTEN": _l("Злаки з глютеном"),
    "CRUSTACEANS": _l("Ракоподібні"),
    "EGGS": _l("Яйця"),
    "FISH": _l("Риба"),
    "PEANUTS": _l("Арахіс"),
    "SOY": _l("Соя"),
    "MILK": _l("Молоко (лактоза)"),
    "NUTS": _l("Горіхи"),
    "CELERY": _l("Селера"),
    "MUSTARD": _l("Гірчиця"),
    "SESAME": _l("Кунжут"),
    "SULPHITES": _l("Діоксид сірки та сульфіти"),
    "LUPIN": _l("Люпин"),
    "MOLLUSCS": _l("Молюски"),
}

# Initial allergen guess on import; must be verified by a technologist.
ALLERGEN_HINTS = [
    (re.compile(r"борош|пшени|манк|печив|вафл|сухар|крихт|бісквіт|галет|солод", re.I), "GLUTEN"),
    (re.compile(r"яйц|яйце|меланж|жовт|білок яєч", re.I), "EGGS"),
    (
        re.compile(
            r"молок|вершк|сир |сир$|кисломол|кефір|сметан|йогурт|масло верш|маскарпоне"
            r"|згущ|лактоз|сирн",
            re.I,
        ),
        "MILK",
    ),
    (re.compile(r"арахіс", re.I), "PEANUTS"),
    (
        re.compile(r"горіх|фундук|мигдал|фісташ|кеш|волоськ|пекан|праліне|нуга", re.I),
        "NUTS",
    ),
    (re.compile(r"кунжут", re.I), "SESAME"),
    (re.compile(r"соя|соєв|лецитин", re.I), "SOY"),
    (re.compile(r"гірчиц", re.I), "MUSTARD"),
    (re.compile(r"сульфіт|e220|е220|метабісульфіт", re.I), "SULPHITES"),
]


def guess_allergens(name: str) -> list[str]:
    return sorted({code for rx, code in ALLERGEN_HINTS if rx.search(name)})


UNITS = {"kg": _l("кг"), "g": _l("г"), "l": _l("л"), "ml": _l("мл"), "pcs": _l("шт"), "m": _l("м")}
ITEM_KINDS = {"RAW": _l("Сировина"), "PACK": _l("Упаковка та витратні матеріали")}
