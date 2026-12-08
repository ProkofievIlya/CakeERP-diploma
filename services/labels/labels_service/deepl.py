"""Переклад етикеток через DeepL API (Free або Pro) з кешем у базі.

Вмикається ключем у змінній DEEPL_API_KEY (або LABELS_DEEPL_API_KEY). Без ключа працює офлайн-переклад
Argos/OPUS-MT, якщо моделі встановлено (локально, у Docker). Глосарій термінів, як і раніше, перекладає першим:
у DeepL ідуть лише фрази, яких немає в глосарії.

Кеш (таблиця translation_cache) береже місячний ліміт безкоштовного плану (500 тис. символів): та сама фраза
тією самою мовою вдруге в DeepL не надсилається. Ключ Free закінчується на «:fx» — тоді адреса api-free.deepl.com.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import TranslationCache, now

log = logging.getLogger(__name__)

ENGINE = "deepl"
BATCH = 50  # фраз в одному запиті (обмеження DeepL)
SCORE = 0.9  # DeepL не дає оцінки впевненості; глосарій — 1.0, офлайн-моделі — за своєю оцінкою
TIMEOUT_S = 60.0
# мови етикеток (label_audit.label_text.LANGUAGES), з яких DeepL перекладає; грузинської в DeepL немає
SOURCES = {
    "de", "pl", "en", "fr", "it", "es", "nl", "pt", "tr", "cs", "sk", "ro", "hu", "bg", "lt", "lv", "et", "ru",
}  # fmt: skip


class DeepLError(RuntimeError):
    """DeepL відмовив: ключ, ліміт, мережа. Повідомлення — для людини, українською."""


def api_url(key: str) -> str:
    """Адреса перекладу: ключ Free (…:fx) — api-free.deepl.com, Pro — api.deepl.com."""
    host = "api-free.deepl.com" if key.strip().endswith(":fx") else "api.deepl.com"
    return f"https://{host}/v2"


def text_hash(text: str) -> str:
    """Ключ кешу: SHA-256 фрази (самі фрази теж зберігаються, щоб кеш можна було переглянути)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _explain(response: httpx.Response) -> DeepLError:
    status = response.status_code
    if status == 456:
        return DeepLError("Місячний ліміт символів DeepL вичерпано. Переклад запрацює з початком нового місяця.")
    if status in (401, 403):
        return DeepLError("DeepL не прийняв ключ: перевірте DEEPL_API_KEY у налаштуваннях сервісу.")
    if status == 429:
        return DeepLError("DeepL просить зачекати: забагато запитів. Спробуйте за хвилину.")
    return DeepLError(f"DeepL відповів помилкою {status}. Спробуйте пізніше.")


class DeepLMachine:
    """Машинний перекладач для label_audit.translator.LabelTranslator: та сама схема, що й MachineTranslator."""

    def __init__(
        self,
        source: str,
        key: str,
        session_factory: Callable[[], Session],
        client: httpx.Client | None = None,
    ) -> None:
        self.source = source
        self.key = key
        self.session_factory = session_factory
        self.client = client
        self.sent_chars = 0

    @property
    def description(self) -> str:
        """Рядок для Word-перекладу: чим перекладено."""
        return f"DeepL API ({self.source} → uk)"

    def translate(self, texts: list[str]) -> list[str]:
        """Лише тексти, без оцінки."""
        return [text for text, _score in self.translate_scored(texts)]

    def translate_scored(self, texts: list[str]) -> list[tuple[str, float]]:
        """Переклад із кешем: нове — у DeepL пачками по 50, результат — у кеш."""
        if self.source == "uk":
            return [(text, 1.0) for text in texts]
        found = self._cached(texts)
        missing = list(dict.fromkeys(text for text in texts if text not in found))
        for start in range(0, len(missing), BATCH):
            chunk = missing[start : start + BATCH]
            done = self._request(chunk)
            found.update(zip(chunk, done, strict=True))
            self._store(zip(chunk, done, strict=True))
        return [(found[text], SCORE) for text in texts]

    def _cached(self, texts: Iterable[str]) -> dict[str, str]:
        hashes = {text_hash(text): text for text in texts}
        if not hashes:
            return {}
        with self.session_factory() as db:
            rows = db.scalars(
                select(TranslationCache).where(
                    TranslationCache.engine == ENGINE,
                    TranslationCache.source_lang == self.source,
                    TranslationCache.text_hash.in_(list(hashes)),
                )
            ).all()
            return {hashes[row.text_hash]: row.translated for row in rows}

    def _store(self, pairs: Iterable[tuple[str, str]]) -> None:
        with self.session_factory() as db:
            for text, translated in pairs:
                digest = text_hash(text)
                exists = db.scalar(
                    select(TranslationCache.id).where(
                        TranslationCache.engine == ENGINE,
                        TranslationCache.source_lang == self.source,
                        TranslationCache.text_hash == digest,
                    )
                )
                if exists is None:
                    db.add(
                        TranslationCache(
                            engine=ENGINE,
                            source_lang=self.source,
                            target_lang="uk",
                            text_hash=digest,
                            text=text,
                            translated=translated,
                            created_at=now(),
                        )
                    )
            db.commit()

    def _request(self, texts: list[str]) -> list[str]:
        body: dict[str, Any] = {"text": texts, "target_lang": "UK", "preserve_formatting": True}
        if self.source in SOURCES:
            body["source_lang"] = self.source.upper()
        headers = {"Authorization": f"DeepL-Auth-Key {self.key}"}
        client = self.client or httpx.Client(timeout=TIMEOUT_S)
        try:
            response = client.post(f"{api_url(self.key)}/translate", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise DeepLError("DeepL недоступний (мережа). Спробуйте пізніше.") from exc
        finally:
            if self.client is None:
                client.close()
        if response.status_code != 200:
            raise _explain(response)
        items = response.json().get("translations", [])
        if len(items) != len(texts):
            raise DeepLError("DeepL повернув неповну відповідь. Спробуйте ще раз.")
        self.sent_chars += sum(len(text) for text in texts)
        log.info("DeepL: %s фраз, %s символів", len(texts), sum(len(text) for text in texts))
        return [str(item.get("text", "")) for item in items]


class FallbackMachine:
    """DeepL — основний перекладач; якщо DeepL відмовив (ліміт, ключ, мережа), решта — офлайн-моделями."""

    def __init__(self, primary: DeepLMachine, backup: Callable[[], Any]) -> None:
        self.primary = primary
        self.backup = backup
        self.active: Any = primary
        self.reason = ""

    @property
    def description(self) -> str:
        """Рядок для Word-перекладу: чим перекладено (і чому не DeepL, якщо так сталося)."""
        if not self.reason:
            return self.primary.description
        return f"{self.active.description} — DeepL не спрацював: {self.reason}"

    def translate(self, texts: list[str]) -> list[str]:
        """Лише тексти, без оцінки."""
        return [text for text, _score in self.translate_scored(texts)]

    def translate_scored(self, texts: list[str]) -> list[tuple[str, float]]:
        """Спершу DeepL; після першої його помилки — офлайн до кінця задачі."""
        if not self.reason:
            try:
                return self.primary.translate_scored(texts)
            except DeepLError as exc:
                log.warning("DeepL не спрацював, перекладаю офлайн: %s", exc)
                self.reason = str(exc)
                self.active = self.backup()
        result: list[tuple[str, float]] = self.active.translate_scored(texts)
        return result


def usage(key: str, client: httpx.Client | None = None) -> dict[str, int] | None:
    """Скільки символів витрачено й дозволено цього місяця; None — DeepL не відповів."""
    own = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        response = http.get(f"{api_url(key)}/usage", headers={"Authorization": f"DeepL-Auth-Key {key}"})
        if response.status_code != 200:
            return None
        data = response.json()
        return {"used": int(data.get("character_count", 0)), "limit": int(data.get("character_limit", 0))}
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if own:
            http.close()
