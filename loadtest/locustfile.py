"""Навантажувальне тестування CakeERP (Locust): типовий робочий день технологів і економіста.

Запуск і порогові значення — docs/LOAD-TESTING.md. Перед прогоном на стенді мають бути демодані
(`manage.py seed_demo`) і обсяг, близький до реального (`manage.py seed_load`).
"""

from __future__ import annotations

import itertools
import os
import random
from typing import Any

from locust import HttpUser, between, events, tag, task
from locust.env import Environment

#: thresholds of an acceptable run; the process exits with code 1 when any is broken (for CI)
MAX_FAIL_RATIO = float(os.environ.get("LOAD_MAX_FAIL_RATIO", "0.01"))
MAX_P95_MS = int(os.environ.get("LOAD_MAX_P95_MS", "1500"))
#: accounts created by `manage.py seed_load --users N`; each virtual user takes its own one
ACCOUNTS = int(os.environ.get("LOAD_ACCOUNTS", "50"))
_numbers = itertools.count()


class CakeUser(HttpUser):
    """Спільне для всіх ролей: вхід за JWT і список виробів для подальших запитів."""

    abstract = True
    wait_time = between(1, 4)  # a person reads the page before the next click
    role = "tech"
    products: list[int]

    def on_start(self) -> None:
        self.sign_in()
        r = self.client.get(
            "/api/recipes/?kind=PRODUCT&scope=PRODUCTION&page_size=200", name="/api/recipes/ [виробів 200]"
        )
        self.products = [x["id"] for x in r.json()["results"]] or [1]

    def sign_in(self) -> None:
        login = f"load{self.role}{next(_numbers) % ACCOUNTS + 1:03d}"
        r = self.client.post("/api/auth/token/", json={"username": login, "password": "load12345"})
        r.raise_for_status()
        self.client.headers["Authorization"] = f"Bearer {r.json()['access']}"

    def product(self) -> int:
        return random.choice(self.products)


class Technologist(CakeUser):
    """Технолог: шукає рецептури, відкриває картку, етикетку й техкарту, робить проробки."""

    weight = 4

    @task(5)
    def search_recipes(self) -> None:
        q = random.choice(["Н-виріб 0", "Н-напівфабрикат", "Торт", "Н-виріб 05", "Бісквіт"])
        self.client.get(f"/api/recipes/?search={q}&page_size=50", name="/api/recipes/?search=")

    @task(4)
    def recipe_card(self) -> None:
        rid = self.product()
        self.client.get(f"/api/recipes/{rid}/", name="/api/recipes/[id]/")
        self.client.get(f"/api/recipes/{rid}/cost/", name="/api/recipes/[id]/cost/")

    @task(2)
    def label(self) -> None:
        self.client.get(f"/api/recipes/{self.product()}/label/", name="/api/recipes/[id]/label/")

    @task(2)
    def tech_card(self) -> None:
        self.client.get(f"/api/recipes/{self.product()}/tech-card-data/", name="/api/recipes/[id]/tech-card-data/")

    @task(2)
    def dashboard(self) -> None:
        self.client.get("/api/me/")
        self.client.get("/api/counters/")
        self.client.get("/api/notifications/?page_size=10", name="/api/notifications/")

    @task(1)
    def trial(self) -> None:
        """Проробка: створити, порівняти з рецептурою, видалити (записи в БД під навантаженням)."""
        r = self.client.post("/api/scenarios/", json={"recipe": self.product()}, name="/api/scenarios/ [створити]")
        if r.status_code != 201:
            return
        sid = r.json()["id"]
        self.client.get(f"/api/scenarios/{sid}/compare/", name="/api/scenarios/[id]/compare/")
        self.client.delete(f"/api/scenarios/{sid}/", name="/api/scenarios/[id]/ [видалити]")

    @tag("pdf")
    @task(1)
    def tech_card_pdf(self) -> None:
        self.client.get(f"/api/recipes/{self.product()}/tech-card/", name="/api/recipes/[id]/tech-card/ [PDF]")


class Economist(CakeUser):
    """Економіст: реєстр калькуляцій (найважчий список) і калькуляційні карти."""

    weight = 1
    role = "econ"

    @task(4)
    def costing(self) -> None:
        page = random.randint(1, 10)
        self.client.get(f"/api/recipes/costing/?page={page}&page_size=100", name="/api/recipes/costing/")

    @task(2)
    def cost(self) -> None:
        self.client.get(f"/api/recipes/{self.product()}/cost/", name="/api/recipes/[id]/cost/")

    @tag("pdf")
    @task(1)
    def costing_card(self) -> None:
        self.client.get(f"/api/recipes/{self.product()}/costing-card/", name="/api/recipes/[id]/costing-card/ [PDF]")


@events.quitting.add_listener
def check_thresholds(environment: Environment, **_: Any) -> None:
    """Прогін «червоний», якщо помилок більше за поріг або 95-й перцентиль повільніший за поріг."""
    total = environment.stats.total
    p95 = total.get_response_time_percentile(0.95) or 0
    if total.fail_ratio > MAX_FAIL_RATIO:
        print(f"ПОРІГ: помилок {total.fail_ratio:.2%} > {MAX_FAIL_RATIO:.0%}")
        environment.process_exit_code = 1
    elif p95 > MAX_P95_MS:
        print(f"ПОРІГ: p95 {p95:.0f} мс > {MAX_P95_MS} мс")
        environment.process_exit_code = 1
    else:
        print(f"Пороги дотримано: помилок {total.fail_ratio:.2%}, p95 {p95:.0f} мс")
