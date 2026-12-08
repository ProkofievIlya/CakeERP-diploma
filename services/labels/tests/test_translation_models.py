"""Офлайн-моделі перекладу: сервер сам докачує їх із каталогу Argos (мережа тут підмінена)."""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from labels_service import translation_models


def _argosmodel(source: str, target: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as bundle:
        top = f"translate-{source}_{target}-1_9/"
        bundle.writestr(top + "metadata.json", json.dumps({"from_code": source, "to_code": target}))
        bundle.writestr(top + "model/model.bin", b"bin")
        bundle.writestr(top + "model/config.json", "{}")
        bundle.writestr(top + "sentencepiece.model", b"spm")
    return buf.getvalue()


def test_models_are_downloaded_once_through_english(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LABELS_TRANSLATION_MODELS", str(tmp_path))
    index = [
        {"from_code": "de", "to_code": "en", "links": ["https://argos-net.com/v1/translate-de_en-1_9.argosmodel"]},
        {"from_code": "en", "to_code": "uk", "links": ["https://argos-net.com/v1/translate-en_uk-1_4.argosmodel"]},
        {"from_code": "pl", "to_code": "en", "links": ["https://argos-net.com/v1/translate-pl_en-1_9.argosmodel"]},
    ]
    fetched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == translation_models.INDEX_URL:
            return httpx.Response(200, json=index)
        fetched.append(url)
        if "de_en" in url and "argos-net" in url:
            return httpx.Response(503)  # перше дзеркало лежить — береться наступне
        name = url.rsplit("translate-", 1)[1].split("-")[0]
        return httpx.Response(200, content=_argosmodel(*name.split("_")))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    done, failed = translation_models.provision(["de", "pl", "ka"], tmp_path, client)
    assert done == ["de→en", "en→uk", "pl→en"]
    assert failed == ["ka→en: такої моделі в каталозі Argos немає"]
    assert any("data.argosopentech.com" in url for url in fetched)
    assert {p.name for p in tmp_path.iterdir()} == {"de_en", "en_uk", "pl_en"}

    from labels_service import checks

    assert {"de", "pl", "en"} <= checks._offline_languages()

    # другий старт нічого не качає
    fetched.clear()
    assert translation_models.provision(["de"], tmp_path, client)[0] == ["de→en", "en→uk"]
    assert fetched == []


def test_nothing_happens_without_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LABELS_TRANSLATION_MODELS", raising=False)
    monkeypatch.setenv("LABELS_TRANSLATION_DOWNLOAD", "de")
    translation_models.start_background()
    assert translation_models.status()["preparing"] is False


def test_network_failures_are_retried(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[int] = []

    def fake_provision(languages: list[str], folder: Path) -> tuple[list[str], list[str]]:
        calls.append(1)
        if len(calls) == 1:
            return ["de→en"], ["es→en: ReadTimeout"]
        return ["de→en", "es→en"], ["ka→en: " + translation_models._MISSING]

    monkeypatch.setenv("LABELS_TRANSLATION_MODELS", str(tmp_path))
    monkeypatch.setenv("LABELS_TRANSLATION_DOWNLOAD", "de,es,ka")
    monkeypatch.setattr(translation_models, "provision", fake_provision)
    monkeypatch.setattr(translation_models, "RETRY_DELAYS", (0, 0))
    translation_models.start_background()
    for _ in range(100):
        if not translation_models.status()["preparing"]:
            break
        time.sleep(0.02)
    assert len(calls) == 2  # другий раз — лише після збою мережі; відсутня в каталозі мова не повторюється


def test_bpe_tokenizer_round_trip(tmp_path: Path) -> None:
    from label_audit.bpe import BpeTokenizer

    codes = tmp_path / "bpe.model"
    codes.write_text("#version: 0.2\nh a\nha r\nr i\nn a</w>\nhar i\n", encoding="utf-8")
    tok = BpeTokenizer(str(codes))
    pieces = tok.encode("Harina, 12,5 % (trigo).")
    assert "hari@@" in [p.lower() for p in pieces] or "H@@" in pieces
    assert tok.decode(tok.encode("harina")) == "harina"
    assert tok.encode("harina") == ["hari@@", "na"]
    assert tok.decode(pieces) == "Harina, 12,5% (trigo)."
    assert tok.decode(tok.encode("Sal & azúcar")) == "Sal & azúcar"


def test_bpe_package_is_installed_and_chained(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from label_audit.translator import installed_packages, translation_chain, unpack_argosmodel

    for pair, tokenizer in ((("es", "en"), "bpe.model"), (("en", "uk"), "sentencepiece.model")):
        archive = tmp_path / f"{pair[0]}_{pair[1]}.argosmodel"
        with zipfile.ZipFile(archive, "w") as bundle:
            name = f"translate-{pair[0]}_{pair[1]}-1_9"
            bundle.writestr(f"{name}/metadata.json", json.dumps({"from_code": pair[0], "to_code": pair[1]}))
            bundle.writestr(f"{name}/model/model.bin", b"0")
            bundle.writestr(f"{name}/{tokenizer}", "#version: 0.2\n")
        unpack_argosmodel(str(archive), str(tmp_path / "models"))
    monkeypatch.setenv("LABELS_TRANSLATION_MODELS", str(tmp_path / "models"))
    chain = translation_chain("es", installed_packages())
    assert [(p.from_code, p.to_code) for p in chain] == [("es", "en"), ("en", "uk")]
    assert chain[0].tokenizer.endswith("bpe.model")
