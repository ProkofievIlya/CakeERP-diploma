"""Переклад через DeepL API: адреса Free/Pro, кеш у базі, зрозумілі помилки, вмикання ключем."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from labels_service import deepl
from labels_service.config import get_settings
from labels_service.db import get_sessionmaker


class FakeDeepL:
    """DeepL, що «перекладає» додаванням «uk:» і рахує запити."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append({"url": str(request.url), "auth": request.headers["Authorization"], **body})
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "no"})
        return httpx.Response(200, json={"translations": [{"text": f"uk:{t}"} for t in body["text"]]})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def test_free_and_pro_keys_use_their_own_address() -> None:
    assert deepl.api_url("abc-123:fx") == "https://api-free.deepl.com/v2"
    assert deepl.api_url("abc-123") == "https://api.deepl.com/v2"


def test_phrases_are_translated_once_and_then_taken_from_the_cache() -> None:
    fake = FakeDeepL()
    machine = deepl.DeepLMachine("de", "key:fx", get_sessionmaker(), client=fake.client())
    first = machine.translate_scored(["Zucker", "Weizenmehl", "Zucker"])
    assert first == [("uk:Zucker", deepl.SCORE), ("uk:Weizenmehl", deepl.SCORE), ("uk:Zucker", deepl.SCORE)]
    sent = fake.requests[0]
    assert sent["text"] == ["Zucker", "Weizenmehl"]  # повтор фрази не надсилається
    assert sent["source_lang"] == "DE" and sent["target_lang"] == "UK"
    assert sent["auth"] == "DeepL-Auth-Key key:fx" and sent["url"].startswith("https://api-free.deepl.com/")
    again = deepl.DeepLMachine("de", "key:fx", get_sessionmaker(), client=fake.client())
    assert again.translate(["Weizenmehl", "Butter"]) == ["uk:Weizenmehl", "uk:Butter"]
    assert fake.requests[1]["text"] == ["Butter"]  # «Weizenmehl» — з кешу
    assert machine.sent_chars == len("Zucker") + len("Weizenmehl")


def test_cache_is_per_source_language() -> None:
    fake = FakeDeepL()
    deepl.DeepLMachine("de", "k", get_sessionmaker(), client=fake.client()).translate(["Salz"])
    deepl.DeepLMachine("pl", "k", get_sessionmaker(), client=fake.client()).translate(["Salz"])
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    ("status", "message"),
    [(456, "ліміт"), (403, "ключ"), (429, "зачекати"), (500, "500")],
)
def test_deepl_errors_are_explained(status: int, message: str) -> None:
    machine = deepl.DeepLMachine("de", "k", get_sessionmaker(), client=FakeDeepL(status).client())
    with pytest.raises(deepl.DeepLError, match=message):
        machine.translate(["Zucker"])


def test_deepl_key_turns_translation_on(client: TestClient, as_user: Any, monkeypatch: Any) -> None:
    meta = client.get("/meta", headers=as_user()).json()
    assert meta["translation"] is False and meta["translation_engine"] == ""
    monkeypatch.setenv("DEEPL_API_KEY", "secret:fx")
    get_settings.cache_clear()
    try:
        meta = client.get("/meta", headers=as_user()).json()
        codes = {lang["code"] for lang in meta["translation_languages"]}
        assert meta["translation"] is True and meta["translation_engine"] == "deepl"
        assert {"de", "pl", "en"} <= codes and "ka" not in codes and "uk" not in codes
    finally:
        monkeypatch.delenv("DEEPL_API_KEY")
        get_settings.cache_clear()


def test_glossary_goes_first_and_deepl_gets_the_rest() -> None:
    from label_audit.translator import LabelTranslator

    fake = FakeDeepL()
    machine = deepl.DeepLMachine("de", "k", get_sessionmaker(), client=fake.client())
    segments = LabelTranslator("de", machine=machine).translate_list("Zucker, Kirschen-Zubereitung")
    text = "".join(segment.text for segment in segments)
    sent = [t for request in fake.requests for t in request["text"]]
    assert "Zucker" not in sent  # «Zucker» є в глосарії
    assert "uk:" in text


def test_offline_models_take_over_when_deepl_fails() -> None:
    class Offline:
        description = "офлайн Argos/OPUS-MT (de → en → uk)"

        def translate_scored(self, texts: list[str]) -> list[tuple[str, float]]:
            return [(f"off:{t}", 0.6) for t in texts]

    ok = deepl.FallbackMachine(deepl.DeepLMachine("de", "k", get_sessionmaker(), client=FakeDeepL().client()), Offline)
    assert ok.translate(["Ei"]) == ["uk:Ei"] and ok.description.startswith("DeepL")
    limit = deepl.FallbackMachine(
        deepl.DeepLMachine("de", "k", get_sessionmaker(), client=FakeDeepL(456).client()), Offline
    )
    assert limit.translate(["Mehl"]) == ["off:Mehl"]
    assert limit.translate(["Salz"]) == ["off:Salz"]  # далі одразу офлайн
    assert "DeepL не спрацював" in limit.description and "ліміт" in limit.description
