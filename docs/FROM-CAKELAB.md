# Що взято з CakeLab

CakeLab (окремий репозиторій) не змінюється: з нього лише читаємо.

| Що | Звідки в CakeLab | Куди в CakeERP |
|---|---|---|
| Схема номенклатури, цін, рецептур, версій, рядків складу, пробних випічок | `app/src/server/db.ts` | `apps/catalog/models.py`, `apps/recipes/models.py` |
| Правила розрахунку собівартості, харчової цінності, алергенів, масштабування | `docs/spec/05-calc-rules.md`, `app/src/calc/calc.ts` | `apps/recipes/calc.py` (порт на Python `Decimal`) + `docs/calc-rules.md` |
| Ролі й права | `app/src/shared/rbac.ts` | `apps/core/rbac.py` (розширено ролями ERP) |
| Алергени й підказки під час імпорту | `app/src/shared/domain.ts` | `apps/catalog/domain.py` |
| Тексти причин «неповної собівартості» | `domain.ts` ISSUE_TEXT | `apps/recipes/services.py` |
| Дані (рецептури, сировина, ціни) | `app/data/cakelab.db` (локально, не в git) | команда `import_cakelab` |
| Опис конфігурації 1С підприємства | `docs/1c/INTEGRATION.md` | етап 6 |

## Перенесення даних
```
cd backend
python manage.py import_cakelab --db "C:\шлях\до\CakeLab\app\data\cakelab.db" --anonymize --dry-run
python manage.py import_cakelab --db "C:\шлях\до\CakeLab\app\data\cakelab.db" --anonymize
```
- Файл CakeLab відкривається **лише для читання**.
- `--anonymize`: постачальники → «Постачальник N», ціни сировини й продажу × випадковий коефіцієнт 0,8–1,2, без номерів документів і назв аркушів. Для демонстрації на захисті використовуйте його: це комерційні дані підприємства.
- `--no-lab` — без лабораторних рецептур; `--dry-run` — порахувати й відкотити.
- Видалені в CakeLab записи не переносяться. Користувачі не переносяться (створіть через `seed_demo` або адмінку).
