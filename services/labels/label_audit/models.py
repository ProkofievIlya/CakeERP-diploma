"""Спільні структури даних звірки."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RefToken:
    text: str
    norm: str
    bold: bool
    paragraph: int
    index: int
    # У тексті еталона це слово йде без пробілу після попереднього («куряче(меланж)»).
    glued: bool = False
    # Еталон розпізнано з картинки, і це слово прочитано невпевнено.
    doubtful: bool = False
    # Знаки, які в еталоні стояли через пробіл («соєвий ;») і приєднані до слова: на макеті їх може бути
    # і без пробілу, і з пробілом (тоді розпізнавання окремий знак не бачить) — це не помилка друку.
    loose: str = ""


@dataclass
class Paragraph:
    index: int
    tokens: list[RefToken]
    source: str = "body"

    @property
    def text(self) -> str:
        parts: list[str] = []
        for token in self.tokens:
            if parts and not token.glued:
                parts.append(" ")
            parts.append(token.text)
        return "".join(parts)


@dataclass
class ReferenceDoc:
    path: str
    kind: str
    paragraphs: list[Paragraph]
    has_bold: bool
    warnings: list[str] = field(default_factory=list)

    @property
    def tokens(self) -> list[RefToken]:
        out: list[RefToken] = []
        for paragraph in self.paragraphs:
            out.extend(paragraph.tokens)
        return out


@dataclass
class OcrWord:
    text: str
    norm: str
    conf: float
    bbox: tuple[int, int, int, int]
    block_id: int
    line_id: str
    stroke: float | None = None
    expected_bold: bool | None = None
    consumed: bool = False
    # Товщина штриха, поділена на висоту самої літери. Не залежить від збільшення.
    weight: float | None = None
    # Жирність шрифту з текстового шару PDF. None — невідомо, міряється за штрихом.
    font_bold: bool | None = None


@dataclass
class OcrBlock:
    block_id: int
    words: list[OcrWord]
    origin: str


@dataclass
class Issue:
    kind: str
    severity: str
    expected: str
    actual: str
    message: str
    bbox: tuple[int, int, int, int] | None = None
    paragraph: int | None = None
    token_keys: list[tuple[int, int]] = field(default_factory=list)
    word_ids: list[int] = field(default_factory=list)
    # Закрито перевіряльником як «не помилка друку». Само по собі не ставиться.
    dismissed: bool = False
    dismiss_reason: str = ""
    dismissed_by: str = ""


@dataclass
class Stats:
    ref_tokens: int = 0
    matched_tokens: int = 0
    critical: int = 0
    warning: int = 0
    info: int = 0
    bold_ok: int = 0
    bold_bad: int = 0
    review: int = 0
    extra_words: int = 0
    missing_words: int = 0
    number_bad: int = 0
    unread: int = 0
    ocr_words: int = 0
    mean_conf: float = 0.0
    bold_reliable: bool = False

    @property
    def match_ratio(self) -> float:
        if self.ref_tokens <= 0:
            return 0.0
        return self.matched_tokens / self.ref_tokens

    @property
    def verdict(self) -> str:
        if self.critical:
            return "fail"
        if self.warning or self.review:
            return "review"
        return "ok"


@dataclass
class AuditOptions:
    languages: str = "auto"
    check_bold: bool = True
    search_rotations: bool = True
    reread: bool = True
    include_extras: bool = True
    checked_by: str = ""
    use_cache: bool = True
    use_decisions: bool = True
    # None — визначити за текстом. 0..3 — як на екрані, чверті за годинниковою.
    quarter_turns: int | None = None
    # Область «читати тільки тут»: частки повернутого макета (x, y, w, h). None — увесь макет.
    region: tuple[float, float, float, float] | None = None
    # Брати текст із текстового шару PDF, якщо він там є.
    use_pdf_text: bool = True
    # Узяти область, збережену для цього файлу макета кнопкою «Область».
    use_saved_region: bool = True
    # Текстовий шар PDF, прочитаний деінде (браузер розтрював великий PDF у картинку): слова OcrWord
    # у пікселях цієї картинки. Діє, коли макет — зображення.
    text_layer: list | None = None


@dataclass
class AuditResult:
    image_path: str
    reference_path: str
    image_size: tuple[int, int]
    reference: ReferenceDoc
    blocks: list[OcrBlock]
    issues: list[Issue]
    stats: Stats
    notes: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    report_dir: str = ""
    report_html: str = ""
    report_docx: str = ""
    report_json: str = ""
    image_sha256: str = ""
    reference_sha256: str = ""
    checked_by: str = ""
    hidden_by_decision: int = 0
    quarter_turns: int = 0


@dataclass
class BatchLine:
    name: str
    verdict: str
    critical: int | None
    warning: int | None
    image: str
    reference: str
    report_html: str = ""
