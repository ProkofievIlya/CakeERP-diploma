import hashlib
import sqlite3

import pytest
from django.core.management import CommandError, call_command

from apps.catalog.models import Ingredient, Price
from apps.recipes.models import Recipe, RecipeLine

pytestmark = pytest.mark.django_db

# Subset of the CakeLab schema (app/src/server/db.ts, migrations 1–2)
SCHEMA = """
CREATE TABLE suppliers (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE ingredients (id INTEGER PRIMARY KEY, name TEXT, kind TEXT DEFAULT 'RAW', unit TEXT DEFAULT 'kg',
  unit_mass_g TEXT, waste_pct TEXT DEFAULT '0', category TEXT DEFAULT '', protein TEXT, fat TEXT, carbs TEXT, fiber TEXT,
  allergens TEXT DEFAULT '', allergens_verified INTEGER DEFAULT 0, storage TEXT DEFAULT '', external_id TEXT,
  needs_review INTEGER DEFAULT 0, note TEXT DEFAULT '', deleted_at TEXT);
CREATE TABLE ingredient_aliases (id INTEGER PRIMARY KEY, ingredient_id INTEGER, alias_key TEXT UNIQUE, confirmed INTEGER DEFAULT 0);
CREATE TABLE prices (id INTEGER PRIMARY KEY, ingredient_id INTEGER, date TEXT, supplier_id INTEGER, price TEXT,
  source TEXT DEFAULT 'MANUAL', doc TEXT DEFAULT '', deleted_at TEXT);
CREATE TABLE recipes (id INTEGER PRIMARY KEY, kind TEXT, scope TEXT, status TEXT, name TEXT, code TEXT DEFAULT '',
  category TEXT DEFAULT '', piece_mass_g TEXT, pcs_per_batch TEXT, overhead_pct TEXT, markup_pct TEXT, actual_price TEXT,
  may_contain TEXT DEFAULT '', storage TEXT DEFAULT '', shelf_life TEXT DEFAULT '', manual_cost_per_kg TEXT,
  variant_group INTEGER, variant_label TEXT DEFAULT '', source_recipe_id INTEGER, origin TEXT DEFAULT '', deleted_at TEXT);
CREATE TABLE recipe_versions (id INTEGER PRIMARY KEY, recipe_id INTEGER, no INTEGER, status TEXT, yield_g TEXT,
  process TEXT DEFAULT '', comment TEXT DEFAULT '');
CREATE TABLE recipe_lines (id INTEGER PRIMARY KEY, version_id INTEGER, pos INTEGER, type TEXT, ingredient_id INTEGER,
  semi_id INTEGER, qty TEXT, unit TEXT DEFAULT 'g', waste_pct TEXT);
CREATE TABLE trial_bakes (id INTEGER PRIMARY KEY, recipe_id INTEGER, date TEXT, batch_g TEXT, expected_yield_g TEXT,
  actual_yield_g TEXT, taste INTEGER, look INTEGER, texture INTEGER, aroma INTEGER, comments TEXT DEFAULT '', decision TEXT DEFAULT '');
INSERT INTO suppliers VALUES (1, 'ТОВ Реальний Постачальник');
INSERT INTO ingredients (id, name, unit, allergens, category) VALUES (1, 'Цукор-пісок', 'kg', '', 'Сировина'),
  (2, 'Яйце', 'pcs', 'EGGS,NOT_A_CODE', 'Сировина');
UPDATE ingredients SET unit_mass_g = '60', waste_pct = '12' WHERE id = 2;
INSERT INTO ingredients (id, name, deleted_at) VALUES (3, 'Видалене', '2026-01-01');
INSERT INTO ingredient_aliases VALUES (1, 1, 'цукор пісок', 1);
INSERT INTO prices (ingredient_id, date, supplier_id, price, doc) VALUES (1, '2026-10-01', 1, '40.0000', 'ДБ-1'),
  (2, '2026-10-01', 1, '6.0000', 'ДБ-2');
INSERT INTO recipes (id, kind, scope, status, name, actual_price, origin) VALUES
  (10, 'SEMI', 'PRODUCTION', 'ACTIVE', 'Бісквіт', NULL, 'Аркуш 1'),
  (20, 'PRODUCT', 'PRODUCTION', 'ACTIVE', 'Торт', '199.00', ''),
  (30, 'SEMI', 'LAB', 'IDEA', 'Новий крем', NULL, '');
UPDATE recipes SET may_contain = 'NUTS,ALSO_NOT_A_CODE' WHERE id = 20;
INSERT INTO recipe_versions VALUES (1, 10, 1, 'APPROVED', '1500', '', ''), (2, 20, 1, 'APPROVED', '700', '', ''),
  (3, 30, 1, 'DRAFT', '100', '', '');
INSERT INTO recipe_lines (version_id, pos, type, ingredient_id, semi_id, qty) VALUES
  (1, 1, 'RAW', 2, NULL, '1000'), (1, 2, 'RAW', 1, NULL, '500'), (1, 3, 'RAW', 3, NULL, '5'),
  (2, 1, 'SEMI', NULL, 10, '400'), (3, 1, 'RAW', 1, NULL, '100');
"""


@pytest.fixture
def cakelab_db(tmp_path):
    path = tmp_path / "cakelab.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.commit()
    con.close()
    return path


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_import_full(cakelab_db):
    before = _sha(cakelab_db)
    call_command("import_cakelab", db=str(cakelab_db))
    assert _sha(cakelab_db) == before  # source is never changed
    assert Ingredient.objects.count() == 2
    assert Recipe.objects.count() == 3 and Recipe.objects.filter(scope="LAB").count() == 1
    assert RecipeLine.objects.count() == 4  # line to deleted ingredient skipped
    assert Price.objects.first().supplier == "ТОВ Реальний Постачальник"
    assert Ingredient.objects.get(name="Яйце").allergens == ["EGGS"]  # unknown codes are dropped, as the API would
    assert Recipe.objects.get(name="Торт").may_contain == ["NUTS"]
    assert str(Ingredient.objects.get(name="Цукор-пісок").price_on()) == "40.0000"


def test_import_anonymized_no_lab(cakelab_db):
    call_command("import_cakelab", db=str(cakelab_db), anonymize=True, no_lab=True)
    assert Price.objects.first().supplier == "Постачальник 1"
    assert not Price.objects.exclude(doc="").exists()
    assert str(Ingredient.objects.get(name="Цукор-пісок").price_on()) != "40.0000"
    assert not Recipe.objects.filter(scope="LAB").exists()
    assert Recipe.objects.get(name="Бісквіт").origin == ""


def test_dry_run_and_second_import_guard(cakelab_db):
    call_command("import_cakelab", db=str(cakelab_db), dry_run=True)
    assert not Recipe.objects.exists()
    call_command("import_cakelab", db=str(cakelab_db))
    with pytest.raises(CommandError):
        call_command("import_cakelab", db=str(cakelab_db))
