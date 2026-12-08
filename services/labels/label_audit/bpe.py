"""Токенізатор BPE (subword-nmt) для моделей Argos без sentencepiece.

Частина моделей Argos 1.9 (es, cs, ro, hu, lt → en) замість sentencepiece.model має bpe.model —
правила злиття підслів subword-nmt. Алгоритм злиття — як у subword-nmt (Rico Sennrich, MIT), без
словника й глосаріїв. Замість sacremoses — простий поділ на слова й знаки, якого досить для тексту етикеток.
"""

from __future__ import annotations

import re

SEPARATOR = "@@"
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|\w+(?:['’]\w+)*|[^\w\s]", re.UNICODE)
_NO_SPACE_BEFORE = re.compile(r" ([.,;:!?%)\]}»])")
_NO_SPACE_AFTER = re.compile(r"([(\[{«]) ")
# Моделі навчено на тексті Moses з екрануванням спецсимволів
_ESCAPE = {"&": "&amp;", "|": "&#124;", "<": "&lt;", ">": "&gt;", "'": "&apos;", '"': "&quot;", "[": "&#91;", "]": "&#93;"}
_UNESCAPE = {value: key for key, value in _ESCAPE.items()}


def _pairs(word: tuple[str, ...]) -> set[tuple[str, str]]:
    return {(a, b) for a, b in zip(word, word[1:])}


class BpeTokenizer:
    """encode/decode з тим самим інтерфейсом, що й sentencepiece.SentencePieceProcessor у перекладачі."""

    def __init__(self, path: str) -> None:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.version = (0, 1)
        if lines and lines[0].startswith("#version:"):
            self.version = (0, 2) if lines[0].split()[-1].startswith("0.2") else (0, 1)
            lines = lines[1:]
        self.ranks: dict[tuple[str, str], int] = {}
        for rank, line in enumerate(lines):
            parts = line.strip("\r\n ").split(" ")
            if len(parts) == 2 and (parts[0], parts[1]) not in self.ranks:
                self.ranks[(parts[0], parts[1])] = rank
        self._cache: dict[str, tuple[str, ...]] = {}

    def _word(self, orig: str) -> tuple[str, ...]:
        if orig in self._cache:
            return self._cache[orig]
        if self.version == (0, 1):
            word: tuple[str, ...] = (*tuple(orig), "</w>")
        else:
            word = (*tuple(orig[:-1]), orig[-1] + "</w>")
        pairs = _pairs(word)
        inf = len(self.ranks) + 1
        while pairs:
            first, second = min(pairs, key=lambda pair: self.ranks.get(pair, inf))
            if (first, second) not in self.ranks:
                break
            merged: list[str] = []
            i = 0
            while i < len(word):
                if i < len(word) - 1 and word[i] == first and word[i + 1] == second:
                    merged.append(first + second)
                    i += 2
                else:
                    merged.append(word[i])
                    i += 1
            word = tuple(merged)
            if len(word) == 1:
                break
            pairs = _pairs(word)
        if word[-1] == "</w>":
            word = word[:-1]
        elif word[-1].endswith("</w>"):
            word = (*word[:-1], word[-1][: -len("</w>")])
        self._cache[orig] = word
        return word

    def encode(self, text: str, out_type: type = str) -> list[str]:
        """Речення → підслова з «@@» на місці розриву слова."""
        out: list[str] = []
        for token in _TOKEN.findall(text):
            pieces = self._word(_ESCAPE.get(token, token))
            out.extend(piece + SEPARATOR for piece in pieces[:-1])
            out.append(pieces[-1])
        return out

    def decode(self, pieces: list[str]) -> str:
        """Підслова → текст: склеїти «@@ », прибрати пробіли перед розділовими знаками."""
        text = " ".join(pieces).replace(SEPARATOR + " ", "").replace(SEPARATOR, "")
        for escaped, char in _UNESCAPE.items():
            text = text.replace(escaped, char)
        text = _NO_SPACE_BEFORE.sub(r"\1", text)
        return _NO_SPACE_AFTER.sub(r"\1", text).strip()
