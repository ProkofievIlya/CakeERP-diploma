"""Офлайн-переклад тексту етикетки українською.

Рушій — CTranslate2 з моделями Argos Translate (OPUS-MT, дозволені для
комерційного використання). Моделі лежать у папці translation_models поруч із
програмою або в %LOCALAPPDATA%\\LabelAudit\\translation_models і завантажуються
один раз скриптом «Моделі перекладу.bat». Інтернет потрібен лише тоді.

Якщо прямої моделі «мова → українська» немає, переклад іде через англійську.
Склад перекладається поштучно (інгредієнт за інгредієнтом): так жоден
інгредієнт не губиться, а терміни з глосарія завжди однакові.
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import os
import re
import zipfile
from dataclasses import dataclass, field

log = logging.getLogger("label_audit.translate")

TARGET = "uk"


class TranslationUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------- глосарій


def _builtin_glossary_path() -> str:
    from label_audit.paths import package_file

    return package_file("glossary", "food.json")


def user_glossary_path() -> str:
    from label_audit.prefs import app_home

    return str(app_home() / "glossary.json")


def load_glossary(language: str) -> dict[str, str]:
    """Глосарій мови оригіналу: вбудований + свій технолога (свій важливіший)."""
    merged: dict[str, str] = {}
    for path in (_builtin_glossary_path(), user_glossary_path()):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Глосарій %s не прочитано: %s", path, exc)
            continue
        section = data.get(language, {}) if isinstance(data, dict) else {}
        if isinstance(section, dict):
            merged.update({str(k).casefold().strip(): str(v).strip() for k, v in section.items() if str(k).strip()})
    return merged


# ------------------------------------------------------------- моделі Argos


@dataclass
class ModelPackage:
    from_code: str
    to_code: str
    path: str
    version: str = ""
    target_prefix: str = ""
    append_eos: bool = False  # моделі OPUS-MT (Marian): у кінці речення токен </s>

    @property
    def model_dir(self) -> str:
        """Папка моделі CTranslate2. Якщо model.bin у Git лежить частинами — склеюється один раз."""
        folder = os.path.join(self.path, "model")
        if os.path.isfile(os.path.join(folder, "model.bin")) or not _parts(os.path.join(folder, "model.bin")):
            return folder
        return joined_model_dir(self)

    @property
    def tokenizer(self) -> str:
        """sentencepiece.model або, у частини моделей Argos 1.9, bpe.model (subword-nmt)."""
        own = os.path.join(self.path, "sentencepiece.model")
        bpe = os.path.join(self.path, "bpe.model")
        return bpe if not os.path.isfile(own) and os.path.isfile(bpe) else own

    @property
    def target_tokenizer(self) -> str:
        """У моделей OPUS-MT окремий токенізатор мови перекладу; у моделей Argos — той самий."""
        own = os.path.join(self.path, "target_sentencepiece.model")
        return own if os.path.isfile(own) else self.tokenizer


# GitHub не приймає файли понад 100 МБ: великий model.bin у репозиторії лежить частинами
# model.bin.part000, model.bin.part001… Програма склеює їх один раз у свою папку профілю.
PART_SUFFIX = ".part"


def _parts(path: str) -> list[str]:
    folder, name = os.path.split(path)
    if not os.path.isdir(folder):
        return []
    found = [n for n in os.listdir(folder) if n.startswith(name + PART_SUFFIX) and n[len(name) + len(PART_SUFFIX):].isdigit()]
    return [os.path.join(folder, n) for n in sorted(found)]


def joined_model_dir(package: "ModelPackage") -> str:
    """Склеєна копія моделі в %LOCALAPPDATA%\\LabelAudit\\translation_models_cache (папка програми може бути лише для читання)."""
    import shutil

    from label_audit.prefs import app_home

    source = os.path.join(package.path, "model")
    parts = _parts(os.path.join(source, "model.bin"))
    total = sum(os.path.getsize(part) for part in parts)
    name = f"{package.from_code}_{package.to_code}-{package.version or 'v'}"
    target = app_home() / "translation_models_cache" / name / "model"
    target.mkdir(parents=True, exist_ok=True)
    joined = target / "model.bin"
    if not joined.is_file() or joined.stat().st_size != total:
        log.info("Склеюю модель перекладу %s→%s (%d частин)", package.from_code, package.to_code, len(parts))
        temp = target / "model.bin.tmp"
        with open(temp, "wb") as out:
            for part in parts:
                with open(part, "rb") as handle:
                    shutil.copyfileobj(handle, out, 1 << 20)
        os.replace(temp, joined)
    for entry in os.listdir(source):
        if entry.startswith("model.bin"):
            continue
        src = os.path.join(source, entry)
        dst = target / entry
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif not dst.is_file() or dst.stat().st_size != os.path.getsize(src):
            shutil.copy2(src, dst)
    return str(target)


def split_large_files(folder: str, limit: int = 90 * 1024 * 1024) -> list[str]:
    """Для Git: файли понад limit ріжуться на частини .part000… (оригінал видаляється)."""
    made: list[str] = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            if PART_SUFFIX in name or os.path.getsize(path) <= limit:
                continue
            with open(path, "rb") as handle:
                index = 0
                while True:
                    chunk = handle.read(limit)
                    if not chunk:
                        break
                    part = f"{path}{PART_SUFFIX}{index:03d}"
                    with open(part, "wb") as out:
                        out.write(chunk)
                    made.append(part)
                    index += 1
            os.remove(path)
    return made


def model_roots() -> list[str]:
    from label_audit.paths import package_file
    from label_audit.prefs import app_home

    # LABELS_TRANSLATION_MODELS: папка з моделями перекладу (у сервісі — том Docker)
    extra = os.environ.get("LABELS_TRANSLATION_MODELS", "").strip()
    roots = [extra] if extra else []
    roots += [package_file("translation_models"), str(app_home() / "translation_models")]
    return [root for root in roots if os.path.isdir(root)]


def user_models_dir() -> str:
    from label_audit.prefs import app_home

    folder = app_home() / "translation_models"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


def unpack_argosmodel(archive: str, destination: str) -> str:
    """Розпаковує .argosmodel (zip) у destination/<from>_<to>. Повертає шлях.

    Усередині архіву: metadata.json, model/ (CTranslate2) і sentencepiece.model,
    зазвичай у верхній папці. Службові __MACOSX пропускаються.
    """
    with zipfile.ZipFile(archive) as bundle:
        names = [n for n in bundle.namelist() if not n.startswith("__MACOSX")]
        metas = sorted((n for n in names if n.rsplit("/", 1)[-1] == "metadata.json"), key=lambda n: n.count("/"))
        if not metas:
            raise RuntimeError(f"У «{os.path.basename(archive)}» немає metadata.json — це не модель Argos.")
        top = metas[0].rsplit("/", 1)[0] if "/" in metas[0] else ""
        meta = json.loads(bundle.read(metas[0]).decode("utf-8"))
        target = os.path.join(destination, f"{meta['from_code']}_{meta['to_code']}")
        os.makedirs(target, exist_ok=True)
        prefix = top + "/" if top else ""
        for member in names:
            if member.endswith("/") or not member.startswith(prefix):
                continue
            relative = member[len(prefix):]
            parts = relative.split("/")
            if not relative or relative.startswith("/") or ".." in parts:
                continue
            out = os.path.join(target, *parts)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with bundle.open(member) as source, open(out, "wb") as handle:
                handle.write(source.read())
    if not os.path.isfile(os.path.join(target, "sentencepiece.model")) and not os.path.isfile(
        os.path.join(target, "bpe.model")
    ):
        # Деякі пакети кладуть токенізатор глибше або під іншою назвою (*.spm) — шукаємо.
        import shutil

        found = [
            os.path.join(folder, name)
            for folder, _dirs, files in os.walk(target)
            for name in files
            if name == "sentencepiece.model" or name.endswith(".spm")
        ]
        if found:
            shutil.copy(sorted(found, key=len)[0], os.path.join(target, "sentencepiece.model"))
        else:
            listing = ", ".join(sorted(os.path.relpath(os.path.join(f, n), target) for f, _d, fs in os.walk(target) for n in fs))
            raise RuntimeError(
                f"Модель {meta['from_code']}→{meta['to_code']} без токенізатора (sentencepiece.model чи bpe.model) — не підтримується. "
                f"Файли: {listing}"
            )
    return target


def installed_packages() -> list[ModelPackage]:
    packages: list[ModelPackage] = []
    for root in model_roots():
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            meta_path = os.path.join(folder, "metadata.json")
            if not os.path.isfile(meta_path):
                continue
            try:
                with open(meta_path, encoding="utf-8") as handle:
                    meta = json.load(handle)
            except (OSError, json.JSONDecodeError):
                continue
            package = ModelPackage(
                from_code=str(meta.get("from_code", "")),
                to_code=str(meta.get("to_code", "")),
                path=folder,
                version=str(meta.get("package_version", "")),
                target_prefix=str(meta.get("target_prefix", "") or ""),
                append_eos=bool(meta.get("append_eos", False)),
            )
            if os.path.isdir(os.path.join(folder, "model")) and os.path.isfile(package.tokenizer):
                packages.append(package)
    return packages


def translation_chain(source: str, packages: list[ModelPackage] | None = None) -> list[ModelPackage]:
    """Моделі для «source → українська»: пряма або через англійську."""
    if source == TARGET:
        return []
    packages = installed_packages() if packages is None else packages
    by_pair = {(p.from_code, p.to_code): p for p in packages}
    if (source, TARGET) in by_pair:
        return [by_pair[(source, TARGET)]]
    # Через мову-посередника: англійську, а для литовської — російську (OPUS-MT lt→ru, ru→uk).
    for pivot in ("en", "ru"):
        if source != pivot and (source, pivot) in by_pair and (pivot, TARGET) in by_pair:
            return [by_pair[(source, pivot)], by_pair[(pivot, TARGET)]]
    if source == "en":
        missing = ["en→uk"]
    else:
        missing = [pair for pair in (f"{source}→en", "en→uk") if (pair.split("→")[0], pair.split("→")[1]) not in by_pair]
    raise TranslationUnavailable(
        "Немає офлайн-моделей перекладу: " + ", ".join(missing)
        + ". Зазвичай вони вже є в програмі: оновіть її (git pull) або меню «Файл» → «Моделі перекладу…»."
    )


def _model_files(package: ModelPackage) -> dict[str, bytes]:
    """Файли моделі в пам'ять: частини model.bin склеюються, у словнику .txt прибираються CRLF.

    Так модель читається однаково на будь-якому ПК: шлях із кирилицею чи пробілами,
    Git із autocrlf, папка лише для читання — нічого з цього не заважає.
    """
    folder = os.path.join(package.path, "model")
    files: dict[str, bytes] = {}
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path) or name.startswith("model.bin" + PART_SUFFIX):
            continue
        with open(path, "rb") as handle:
            data = handle.read()
        if name.endswith(".txt"):
            data = data.replace(b"\r\n", b"\n")
        files[name] = data
    if "model.bin" not in files:
        parts = _parts(os.path.join(folder, "model.bin"))
        if not parts:
            raise TranslationUnavailable(
                f"Модель перекладу {package.from_code}→{package.to_code} неповна (немає model.bin). Оновіть програму (git pull)."
            )
        chunks = []
        for part in parts:
            with open(part, "rb") as handle:
                chunks.append(handle.read())
        files["model.bin"] = b"".join(chunks)
    return files


def _broken(package: ModelPackage, exc: Exception) -> TranslationUnavailable:
    return TranslationUnavailable(
        f"Модель перекладу {package.from_code}→{package.to_code} не відкривається ({exc}). "
        "Ймовірно, файли оновились не до кінця: оновіть програму (git pull) і запустіть знову."
    )


class _Model:
    def __init__(self, package: ModelPackage) -> None:
        try:
            import ctranslate2
            import sentencepiece
        except ImportError as exc:
            raise TranslationUnavailable(
                "Не встановлено бібліотеки перекладу ctranslate2 і sentencepiece. Закрийте програму й запустіть «Запуск.bat»: він доставить їх сам (потрібен інтернет один раз)."
            ) from exc
        threads = max(1, (os.cpu_count() or 2) - 1)
        self.package = package
        try:
            files = _model_files(package)
            try:
                self.translator = ctranslate2.Translator(
                    f"{package.from_code}_{package.to_code}", device="cpu", intra_threads=threads, files=files
                )
            except TypeError:  # стара ctranslate2 без files=: читає з диска (склеєна копія в профілі)
                self.translator = ctranslate2.Translator(package.model_dir, device="cpu", intra_threads=threads)
            del files
            if package.tokenizer.endswith("bpe.model"):
                from label_audit.bpe import BpeTokenizer

                self.tokenizer = BpeTokenizer(package.tokenizer)
            else:
                with open(package.tokenizer, "rb") as handle:
                    self.tokenizer = sentencepiece.SentencePieceProcessor(model_proto=handle.read())
            self.decoder = self.tokenizer
            if package.target_tokenizer != package.tokenizer:
                with open(package.target_tokenizer, "rb") as handle:
                    self.decoder = sentencepiece.SentencePieceProcessor(model_proto=handle.read())
        except TranslationUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — пошкоджені файли, нестача пам'яті тощо
            raise _broken(package, exc) from exc

    def translate(self, sentences: list[str]) -> list[str]:
        return [text for text, _score in self.translate_scored(sentences)]

    def translate_scored(self, sentences: list[str]) -> list[tuple[str, float]]:
        """Переклад і впевненість моделі 0…1 (середня ймовірність слова-токена)."""
        if not sentences:
            return []
        tokens = [self.tokenizer.encode(text, out_type=str) for text in sentences]
        if self.package.append_eos:
            tokens = [t + ["</s>"] for t in tokens]
        prefix = [[self.package.target_prefix]] * len(tokens) if self.package.target_prefix else None
        results = self.translator.translate_batch(
            tokens,
            target_prefix=prefix,
            beam_size=5,
            max_batch_size=24,
            replace_unknowns=True,
            max_decoding_length=256,
            repetition_penalty=1.1,
        )
        hypotheses = [result.hypotheses[0] for result in results]
        scores = [0.0] * len(hypotheses)
        try:
            scored = self.translator.score_batch(tokens, [h or ["."] for h in hypotheses], max_batch_size=24)
            for index, result in enumerate(scored):
                probs = list(result.log_probs)
                if probs and hypotheses[index]:
                    scores[index] = math.exp(sum(probs) / len(probs))
        except Exception as exc:  # noqa: BLE001 — оцінка не обов'язкова
            log.warning("Не вдалося оцінити впевненість перекладу: %s", exc)
            scores = [0.7] * len(hypotheses)
        out = []
        for pieces, score in zip(hypotheses, scores):
            if self.package.target_prefix and pieces and pieces[0] == self.package.target_prefix:
                pieces = pieces[1:]
            pieces = [p for p in pieces if p not in ("</s>", "<pad>")]
            out.append((self.decoder.decode(pieces).strip(), score))
        return out


class MachineTranslator:
    """Переклад реченнями через ланцюг моделей. Моделі вантажаться один раз."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.chain = translation_chain(source)
        self._models: list[_Model] | None = None

    @property
    def description(self) -> str:
        if not self.chain:
            return "без перекладу (текст уже українською)"
        steps = " → ".join([self.chain[0].from_code] + [p.to_code for p in self.chain])
        return f"офлайн Argos/OPUS-MT ({steps})"

    def translate(self, texts: list[str]) -> list[str]:
        return [text for text, _score in self.translate_scored(texts)]

    def translate_scored(self, texts: list[str]) -> list[tuple[str, float]]:
        """Переклад ланцюгом; впевненість — добуток впевненостей кроків (de→en × en→uk)."""
        if not self.chain:
            return [(text, 1.0) for text in texts]
        if self._models is None:
            self._models = [_Model(package) for package in self.chain]
        current = list(texts)
        confidence = [1.0] * len(texts)
        for model in self._models:
            step = model.translate_scored(current)
            current = [text for text, _s in step]
            confidence = [c * s for c, (_t, s) in zip(confidence, step)]
        return list(zip(current, confidence))


# --------------------------------------------------------------- розбивка


def split_sentences(text: str) -> list[str]:
    """Речення: крапка, знак оклику чи питання + пробіл + велика літера або цифра."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜÀ-ÝĄĆĘŁŃÓŚŹŻА-ЯІЇЄҐ0-9*«\"(])", text.strip())
    return [p for p in (part.strip() for part in parts) if p]


_SEPARATORS = re.compile(r"(\s*[,;:()\[\]]\s*)")
_PERCENT = re.compile(r"^(\d+(?:[.,]\d+)?\s?%)\s*(.*)$")


def _is_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 3 and all(c.isupper() for c in letters)


# Межі якості (впевненість моделі × перевірки): вище GOOD — добре, нижче WEAK — вичитати обов'язково.
GOOD = 0.6
WEAK = 0.35

# Службові слова, які в німецькому реченні пишуться з малої (для приведення ВЕЛИКИХ літер).
_DE_SMALL = {
    "mit", "und", "von", "vom", "in", "im", "der", "die", "das", "dem", "den", "des", "ohne", "für", "aus",
    "auf", "an", "am", "zu", "zum", "zur", "bei", "nach", "pro", "oder", "mindestens", "bis", "ist", "kann",
}


def quality_label(value: float | None) -> str:
    if value is None:
        return "—"
    if value >= GOOD:
        return "добра"
    if value >= WEAK:
        return "середня — вичитайте"
    return "низька — обов'язково звірте"


def _unglue(text: str, language: str) -> str:
    """OCR склеює слова на дузі: «KAKAOTORTEMIT KIRSCHEN» → «KAKAOTORTE MIT KIRSCHEN»."""
    if language == "de" and _is_caps(text):
        text = re.sub(r"(?<=[A-ZÄÖÜ]{4})(MIT|UND)(?=\s|$)", r" \1", text)
    return text


def _mt_input(text: str, language: str) -> str:
    """Текст ВЕЛИКИМИ моделі перекладають погано (≈ як абревіатури) — приводимо до звичайного письма."""
    text = _unglue(text, language)
    if not _is_caps(text):
        # Окремі слова ВЕЛИКИМИ (алергени) посеред речення модель лишає неперекладеними — пишемо звично.
        def soften(match: re.Match) -> str:
            word = match.group(0)
            if not _is_caps(word):
                return word
            low = word.lower()
            return "-".join(p[:1].upper() + p[1:] for p in low.split("-")) if language == "de" else low

        return re.sub(r"[^\W\d_][^\W\d_\-]{2,}", soften, text)
    if language == "de":
        # У німецькій іменники з великої: «Blätterteig-Schichttorte mit Puddingcremefüllung».
        words = re.split(r"(\s+)", text.lower())
        out = []
        for index, word in enumerate(words):
            if word.strip() and (index == 0 or word not in _DE_SMALL):
                word = "-".join(part[:1].upper() + part[1:] for part in word.split("-"))
            out.append(word)
        return "".join(out)
    lower = text.lower()
    return lower[:1].upper() + lower[1:]


_TRANSLIT = [
    ("tsch", "ч"), ("sch", "ш"), ("szcz", "щ"), ("ch", "х"), ("sz", "ш"), ("cz", "ч"), ("rz", "ж"), ("ck", "к"),
    ("ph", "ф"), ("qu", "кв"), ("th", "т"), ("ei", "ай"), ("eu", "ой"), ("äu", "ой"), ("ie", "і"),
    ("ä", "е"), ("ö", "е"), ("ü", "ю"), ("ß", "с"), ("ą", "он"), ("ę", "ен"), ("ł", "л"), ("ń", "нь"), ("ó", "у"),
    ("ś", "сь"), ("ź", "зь"), ("ż", "ж"), ("ć", "ць"), ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"),
    ("f", "ф"), ("g", "г"), ("h", "г"), ("i", "і"), ("j", "й"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"),
    ("o", "о"), ("p", "п"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"),
    ("y", "і"), ("z", "ц"),
    # грузинська абетка
    ("ა", "а"), ("ბ", "б"), ("გ", "г"), ("დ", "д"), ("ე", "е"), ("ვ", "в"), ("ზ", "з"), ("თ", "т"), ("ი", "і"),
    ("კ", "к"), ("ლ", "л"), ("მ", "м"), ("ნ", "н"), ("ო", "о"), ("პ", "п"), ("ჟ", "ж"), ("რ", "р"), ("ს", "с"),
    ("ტ", "т"), ("უ", "у"), ("ფ", "ф"), ("ქ", "к"), ("ღ", "г"), ("ყ", "к"), ("შ", "ш"), ("ჩ", "ч"), ("ც", "ц"),
    ("ძ", "дз"), ("წ", "ц"), ("ჭ", "ч"), ("ხ", "х"), ("ჯ", "дж"), ("ჰ", "г"),
    # литовська й латиська
    ("č", "ч"), ("š", "ш"), ("ž", "ж"), ("ė", "е"), ("į", "і"), ("ų", "у"), ("ū", "у"), ("ā", "а"), ("ē", "е"),
    ("ī", "і"), ("ģ", "г"), ("ķ", "к"), ("ļ", "ль"), ("ņ", "нь"), ("õ", "о"),
]


def transliterate(text: str, language: str = "de") -> str:
    """Назва латиницею → кирилицею (NAPOLEON → НАПОЛЕОН), коли перекладати її не можна."""
    table = [(a, "з" if a == "z" and language != "de" else b) for a, b in _TRANSLIT]
    out, low, index = [], text.lower(), 0
    while index < len(low):
        for latin, cyr in table:
            if low.startswith(latin, index):
                piece = cyr
                original = text[index : index + len(latin)]
                if original.isupper():
                    piece = cyr.upper()
                elif original[:1].isupper():
                    piece = cyr[:1].upper() + cyr[1:]
                out.append(piece)
                index += len(latin)
                break
        else:
            out.append(text[index])
            index += 1
    return "".join(out)


def _has_letters(text: str, at_least: int = 3) -> bool:
    return len(re.findall(r"[^\W\d_]", text)) >= at_least


def _checked(source: str, result: str, score: float, language: str = "") -> tuple[str, float]:
    """Прості перевірки машинного перекладу: порожній, неперекладений, «вигаданий» задовгий."""
    if not result.strip():
        return source, 0.0
    # Російське «Масло»/«Вода» українською пишеться так само — це не «неперекладене».
    same_script = language in {"ru", "bg"}
    if not same_script and result.strip().casefold() == source.strip().casefold() and _has_letters(source, 4):
        return result, min(score, 0.2)
    foreign = {"ka": r"[\u10a0-\u10ff]", "ru": r"[ыэёъ]", "bg": r"[ъ]"}.get(language)
    if foreign and re.search(foreign, result.casefold()):  # лишились літери мови оригіналу
        score *= 0.5
    src_words = len(source.split())
    out_words = len(result.split())
    if out_words > 3 * src_words + 3:  # модель «дописала» речення до короткого слова
        return result, min(score, 0.25)
    latin = re.findall(r"\b[a-zA-ZäöüßÄÖÜąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{4,}\b", result)
    if latin and len(latin) * 4 > out_words:  # лишились неперекладені слова
        score *= 0.6
    return result, score


@dataclass
class Segment:
    """Шматок перекладу: текст і чи це алерген (виділений великими літерами)."""

    text: str
    allergen: bool = False


@dataclass
class TranslatedBlock:
    section: str
    original: str
    translated: list[Segment] = field(default_factory=list)
    original_table: list[list[str]] | None = None
    translated_table: list[list[str]] | None = None
    quality: float | None = None  # 0…1; None — перекладати не було чого (числа, назви)
    weak: list[str] = field(default_factory=list)  # фрази, які варто вичитати

    @property
    def plain(self) -> str:
        return "".join(segment.text for segment in self.translated)


class LabelTranslator:
    """Переклад блоків етикетки: глосарій першим, решта — машинний переклад з оцінкою якості."""

    def __init__(self, source: str, machine: MachineTranslator | None = None) -> None:
        self.source = source
        self.glossary = load_glossary(source)
        self.machine = machine if machine is not None else MachineTranslator(source)
        self.allergens: dict[str, str] = {}  # оригінал (ВЕЛИКИМИ) → переклад
        self._conf: dict[str, float] = {}
        self._done: dict[str, str] = {}
        self._keys = [k for k in self.glossary if "#" not in k]
        self._patterns = [
            (re.compile(re.escape(k).replace("\\#", r"(\d+(?:[.,\-–]\d+)*)")), v) for k, v in self.glossary.items() if "#" in k
        ]
        self._scores: list[tuple[float, float, str]] = []  # (вага, впевненість, фраза) поточного блоку

    def _lookup(self, phrase: str) -> str | None:
        key = re.sub(r"\s+", " ", _unglue(phrase, self.source).casefold().strip(" .*:"))
        key = re.sub(r"(^|\s)-\s+(?=\d)", r"\1-", key)
        key = key.replace("°с", "°c").replace("° c", "°c").replace("° с", "°c")  # кирилична «С» у «°С» після OCR  # «- 18 °C» і «-18 °C» однаково (діапазон «4-5» не чіпаємо)
        if not key:
            return None
        if key in self.glossary:
            return self.glossary[key]
        # «Sonnenblumenöl» vs «Sonnenblumenöle», «-n» у множині: ще одна спроба без закінчення.
        for suffix in ("n", "e", "en", "s"):
            if key.endswith(suffix) and key[: -len(suffix)] in self.glossary:
                return self.glossary[key[: -len(suffix)]]
        # Типові речення з числами: у глосарії «#» — будь-яке число («4-5», «16», «=80g»).
        for pattern, value in self._patterns:
            match = pattern.fullmatch(key)
            if match:
                numbers = iter(match.groups())
                return re.sub("#", lambda _m: next(numbers, ""), value)
        # Описки макета чи OCR: «Säuerungsmiittel», «Kakaopulverr», «Lecithne».
        if len(key) >= 7 and re.fullmatch(r"[^\W\d_][^\W\d_\s\-]*(?:[\s\-]+[^\W\d_]+)*", key):
            close = difflib.get_close_matches(key, self._keys, n=1, cutoff=0.88)
            if close:
                return self.glossary[close[0]]
        return None

    def _note(self, phrase: str, confidence: float) -> None:
        weight = max(1, len(re.findall(r"[^\W\d_]", phrase)))
        self._scores.append((weight, confidence, phrase))

    def _machine(self, phrases: list[str]) -> list[str]:
        unique = list(dict.fromkeys(p for p in phrases if p and p not in self._conf))
        if unique:
            inputs = [_mt_input(p, self.source) for p in unique]
            if hasattr(self.machine, "translate_scored"):
                done = self.machine.translate_scored(inputs)
            else:  # простий перекладач без оцінки (тести, сторонні рушії)
                done = [(text, 0.7) for text in self.machine.translate(inputs)]
            for phrase, (text, score) in zip(unique, done):
                text, score = _checked(phrase, text, score, self.source)
                self._done[phrase] = text
                self._conf[phrase] = score
        done_map = self._done
        out = []
        for phrase in phrases:
            if not phrase:
                out.append(phrase)
                continue
            self._note(phrase, self._conf.get(phrase, 0.5))
            out.append(done_map.get(phrase, phrase))
        return out

    def _glossed(self, phrase: str) -> str | None:
        found = self._lookup(phrase)
        if found is not None:
            self._note(phrase, 1.0)
        return found

    def translate_list(self, text: str) -> list[Segment]:
        """Склад: інгредієнти окремо, розділові знаки й відсотки як є."""
        pieces = _SEPARATORS.split(text)
        plan: list[tuple[str, str, str, bool]] = []  # (тип, відсоток, фраза, алерген)
        for piece in pieces:
            if not piece:
                continue
            if _SEPARATORS.fullmatch(piece):
                plan.append(("sep", "", piece, False))
                continue
            match = _PERCENT.match(piece.strip())
            percent, phrase = (match.group(1), match.group(2)) if match else ("", piece.strip())
            tail = re.match(r"^(.*?[^\W\d_].*?)\s+(\d+(?:[.,]\d+)?\s?%)$", phrase)  # «śmietanka 30%»
            if tail and not percent:
                phrase, percent = tail.group(1), tail.group(2)
            if not _has_letters(phrase, 2):  # «l», «A» — сміття OCR чи індекс, як є
                plan.append(("raw", "", piece, False))
                continue
            # «z MLEKA», «aus Milch»: прийменник + алерген → сам алерген (українською без відмінювання).
            prep = re.match(r"^(?:z|ze|aus|von|from|with)\s+(.{3,})$", phrase, re.IGNORECASE)
            if prep and self._lookup(prep.group(1)):
                phrase = prep.group(1)
            plan.append(("item", percent, phrase, _is_caps(phrase)))
        glossed = {phrase: self._glossed(phrase) for kind, _p, phrase, _a in plan if kind == "item"}
        need = [phrase for phrase, found in glossed.items() if found is None]
        machine = dict(zip(need, self._machine(need)))
        segments: list[Segment] = []
        for kind, percent, phrase, allergen in plan:
            if kind != "item":
                segments.append(Segment(phrase))
                continue
            translated = glossed.get(phrase) or machine.get(phrase, phrase)
            if allergen:
                translated = translated.upper()
                self.allergens[phrase] = translated
            if percent:
                translated = f"{percent} {translated}"
            segments.append(Segment(translated, allergen))
        if segments and segments[0].text:
            first = segments[0].text
            segments[0] = Segment(first[:1].upper() + first[1:], segments[0].allergen)
        return segments

    def translate_prose(self, text: str, register_allergens: bool = True) -> list[Segment]:
        """Звичайний текст реченнями. Слова ВЕЛИКИМИ (алергени) — за глосарієм і жирним."""
        if not _has_letters(text):  # числа, «190», «_N» — як є
            return [Segment(text)]
        sentences = split_sentences(text)
        whole = [self._glossed(s) if _has_letters(s) else s for s in sentences]  # «48», «190» — як є
        # «Mindestens haltbar bis: siehe Deckel» — підпис до двокрапки за глосарієм, решта машинно.
        heads: dict[str, tuple[str, str]] = {}
        for index, sentence in enumerate(sentences):
            if whole[index] is not None:
                continue
            match = re.match(r"^\s*([^:]{3,40}):\s*(.+)$", sentence, re.DOTALL)
            if match and not re.search(r"\d", match.group(1)):
                head = self._glossed(match.group(1))
                if head is not None:
                    heads[sentence] = (head, match.group(2))
        tail_tr = {h[1]: self._glossed(h[1]) for h in heads.values()}
        need_tail = [t for t, g in tail_tr.items() if g is None]
        tail_tr.update(zip(need_tail, self._machine(need_tail)))
        for sentence, (head, tail) in heads.items():
            index = sentences.index(sentence)
            whole[index] = f"{head[:1].upper()}{head[1:]}: {tail_tr.get(tail, tail)}"
        need = [s for s, g in zip(sentences, whole) if g is None]
        machine = dict(zip(need, self._machine(need)))
        segments: list[Segment] = []
        for sentence, glossed in zip(sentences, whole):
            translated = glossed or machine.get(sentence, sentence)
            if glossed:
                translated = translated[:1].upper() + translated[1:]
            star = re.match(r"^\s*(\*+)\s*", sentence)  # виноска «* Eine Portion…» — зірочка лишається
            if star and not translated.lstrip().startswith("*"):
                translated = f"{star.group(1)} {translated.lstrip()}"
            if sentence.rstrip().endswith(".") and translated and translated.rstrip()[-1:] not in ".!?:":
                translated = translated.rstrip() + "."
            marks = []
            # Алергени — це окремі слова ВЕЛИКИМИ серед звичайного тексту; заголовок цілком великими — не алергени.
            if not _is_caps(sentence) and register_allergens:
                # Підряд кілька слів ВЕЛИКИМИ — один алерген («ORZECHY LASKOWE»), інакше по слову.
                runs = re.findall(r"[^\W\d_a-zß][^\W\d_a-zß\-]{2,}(?:[\s\-]+[^\W\d_a-zß][^\W\d_a-zß\-]{1,})*", sentence)
                for run in runs:
                    if not _is_caps(run):
                        continue
                    whole_run = self._lookup(run)
                    pairs = [(run, whole_run)] if whole_run else [(w, self._lookup(w)) for w in run.split()]
                    for word, target in pairs:
                        if target:
                            self.allergens[word] = target.upper()
                            marks.append(target)
            if segments:
                segments.append(Segment(" "))
            segments.extend(_emphasize(translated, marks))
        return segments

    def translate_table(self, table: list[list[str]]) -> list[list[str]]:
        out = []
        for row in table:
            new_row = []
            for cell in row:
                new_row.append(self._table_cell(cell))
            out.append(new_row)
        return out

    def _table_cell(self, cell: str) -> str:
        marks = re.findall(r"\s*\[[^\]]*\]$", cell)
        mark = marks[0] if marks else ""
        body = (cell[: len(cell) - len(mark)] if mark else cell).strip(" []|")
        whole = self._glossed(body) if _has_letters(body, 2) else None
        if whole:
            return (whole[:1].upper() + whole[1:] + mark).strip()
        match = re.match(r"^(.*?)(\s*[\d(=*].*)?$", body)
        label = (match.group(1) if match else body).strip(" *[")
        rest = (match.group(2) or "") if match else ""
        if label and re.search(r"[^\W\d_]", label):
            translated = self._glossed(label) or self._machine([label])[0]
            translated = translated[:1].upper() + translated[1:]
        else:
            translated = label
        rest = re.sub(r"\bkcal\b", "ккал", rest)
        rest = re.sub(r"\bkJ\b", "кДж", rest, flags=re.IGNORECASE)
        rest = re.sub(r"(\d)\s?g\b", r"\1 г", rest)
        rest = re.sub(r"\bg\b", "г", rest)
        return (translated + rest + mark).strip()

    def translate_block(self, section: str, text: str, table: list[list[str]] | None = None) -> TranslatedBlock:
        block = TranslatedBlock(section, text, original_table=table)
        self._scores = []
        if table:
            block.translated_table = self.translate_table(table)
        elif section == "ingredients":
            block.translated = self.translate_list(text)
        elif section == "producer" and self._producer(text, block):
            pass
        else:
            # Великі літери в назві на клапані — оформлення, а не алерген.
            block.translated = self.translate_prose(text, register_allergens=section in {"allergens", "other", "storage"})
        if self._scores:
            total = sum(weight for weight, _c, _p in self._scores)
            block.quality = sum(weight * conf for weight, conf, _p in self._scores) / total
            block.weak = list(dict.fromkeys(p for _w, conf, p in self._scores if conf < WEAK))
        # Назва-бренд (NAPOLEON, PRAGA, KIRSCHGOLD): переклад вигадує нісенітницю — пишемо кирилицею.
        if (
            section == "name"
            and block.quality is not None
            and block.quality < WEAK
            and len(text.split()) <= 3
            and self._lookup(text) is None
        ):
            block.translated = [Segment(transliterate(text.strip(), self.source))]
            block.quality = (WEAK + GOOD) / 2
            block.weak = [text.strip()]
        return block

    def _producer(self, text: str, block: TranslatedBlock) -> bool:
        """«Importeur: ACME GmbH, адреса» — перекладається лише підпис, адреса лишається як є."""
        match = re.match(r"^\s*([^:\d]{3,40}):\s*(.+)$", text, re.DOTALL)
        if not match:
            return False
        head = self._glossed(match.group(1))
        if head is None:
            return False
        block.translated = [Segment(head[:1].upper() + head[1:] + ": " + match.group(2).strip())]
        return True


def overall_quality(blocks: list[TranslatedBlock]) -> float | None:
    """Якість усього перекладу: середня за блоками, вага — довжина оригіналу."""
    rated = [(max(1, len(b.original)), b.quality) for b in blocks if b.quality is not None]
    if not rated:
        return None
    return sum(w * q for w, q in rated) / sum(w for w, _q in rated)


def _emphasize(text: str, marks: list[str]) -> list[Segment]:
    """Позначає в перекладі слова алергенів (великими й жирним), якщо модель їх так переклала."""
    if not marks:
        return [Segment(text)]
    segments = [Segment(text)]
    stems = []
    for mark in marks:
        for word in re.findall(r"[^\W\d_]{3,}", re.sub(r"\(.*?\)", "", mark)):
            stems.append(word.casefold()[: max(4, len(word) - 3)] if len(word) > 4 else word.casefold())
    for stem in dict.fromkeys(stems):
        pattern = re.compile(rf"\b{re.escape(stem)}\w*", re.IGNORECASE)
        updated: list[Segment] = []
        for segment in segments:
            if segment.allergen:
                updated.append(segment)
                continue
            position = 0
            for match in pattern.finditer(segment.text):
                if match.start() > position:
                    updated.append(Segment(segment.text[position:match.start()]))
                updated.append(Segment(match.group(0).upper(), True))
                position = match.end()
            if position < len(segment.text):
                updated.append(Segment(segment.text[position:]))
        segments = updated
    return segments
