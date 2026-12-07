"""Каркас двухэтапного поиска по базе блюд.

Этап 1 — отбор кандидатов:
    parse_query(query) -> ParsedQuery
    generate_subqueries(text) -> подзапросы
    retrieve_candidates(index, parsed) -> {id товара: подзапросы}

Этап 2 — точное ранжирование:
    score_candidate(index, parsed, record) -> оценки компонентов
    confidence(scores) -> уверенность в [0, 1]
    -> лучший товар или «нет результата»

Реализуйте пять заглушек TODO 1–5. Всё остальное — готовые структуры,
вспомогательная нормализация и склейка шагов в правильном порядке.
"""

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Параметры алгоритма
# ---------------------------------------------------------------------------

DF_THRESHOLD = 400          # подзапросы чаще этого числа записей не индексируем
MAX_CANDIDATES = 120        # лимит кандидатов после этапа 1
MIN_CANDIDATES = 10         # если меньше — попробовать расширенный набор
MIN_CONFIDENCE = 0.45       # ниже — возвращаем «нет результата»
MAX_SUBQUERIES = 24         # лимит подзапросов из одного текста
EXPANDED_MAX_SUBQUERIES = 48
MAX_NGRAM = 3

WEIGHTS = {"name": 0.40, "words": 0.15, "brand": 0.30, "cook": 0.15}
CONFLICT_FACTOR = 0.55
MAX_MATCHED_SUBQUERIES = 10

# ---------------------------------------------------------------------------
# Структуры данных
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoodRecord:
    """Запись каталога; id — порядковый номер записи в foods.jsonl."""

    id: int
    name: str
    brand: Optional[str] = None
    cook: Optional[str] = None
    alternative_names: Tuple[str, ...] = ()

    def searchable_fields(self) -> Dict[str, str]:
        """Текстовые поля, из которых строятся подзапросы."""
        fields = {"name": self.name}
        if self.brand:
            fields["brand"] = self.brand
        if self.cook:
            fields["cook"] = self.cook
        for index, alternative in enumerate(self.alternative_names):
            fields[f"alternative_name:{index}"] = alternative
        return fields


@dataclass(frozen=True)
class Subquery:
    """Нормализованный подзапрос и его тип (для matched_subqueries)."""

    key: str
    kind: str

    def label(self) -> str:
        return f"{self.kind}:{self.key}"


@dataclass(frozen=True)
class BrandHit:
    """Бренд, найденный в токенах запроса."""

    canonical: str
    start: int
    end: int


@dataclass(frozen=True)
class CookSpan:
    """Способ приготовления, найденный в токенах запроса."""

    family: str
    start: int
    end: int


@dataclass(frozen=True)
class ParsedQuery:
    """Разобранный запрос."""

    raw: str
    tokens: Tuple[str, ...]
    name_tokens: Tuple[str, ...]
    brand: Optional[str]
    cooks: Tuple[str, ...]
    cook_tokens: Tuple[str, ...]


@dataclass
class ComponentScores:
    """Оценки этапа 2: активные компоненты в [0, 1] и конфликты."""

    values: Dict[str, float]
    conflicts: frozenset = frozenset()


@dataclass(frozen=True)
class Index:
    """Инвертированный индекс: подзапрос -> отсортированные id записей."""

    records: Tuple[FoodRecord, ...]
    postings: Dict[str, Tuple[int, ...]]

    def df(self, key: str) -> int:
        return len(self.postings.get(key, ()))

    def idf(self, key: str) -> float:
        df = self.df(key)
        return math.log1p(len(self.records) / df) if df else 0.0


# ---------------------------------------------------------------------------
# Готовая вспомогательная нормализация
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    """Единый вид текста: регистр, NFKC, ё -> е."""
    return unicodedata.normalize("NFKC", text.casefold()).replace("ё", "е").strip()


def tokenize(text: str) -> Tuple[str, ...]:
    """Токены (буквы/цифры) из нормализованного текста."""
    return tuple(TOKEN_RE.findall(normalize(text)))


# ---------------------------------------------------------------------------
# TODO 1. Извлечение подзапросов
# ---------------------------------------------------------------------------


def generate_subqueries(text: str, expanded: bool = False) -> List[Subquery]:
    """Вернуть ограниченный набор нормализованных подзапросов из ``text``.

    Используется одинаково для запросов и для полей каталога (name,
    alternative_names, brand, cook). Для текста «гречка с курицей» нужно
    получить варианты вроде:

        phrase: "гречка с курицей"      — исходная фраза (после normalize)
        lemma:  "гречка с курица"       — леммы, порядок сохранён
        content/sorted: "гречка курица" — без стоп-слов, слова по алфавиту
        ngram:  "гречка курица"         — соседние слова (2–3)
        word:   "гречка", "курица"      — отдельные значимые слова

    Требования:
      * дедупликация по ``key``, детерминированный порядок;
      * не генерировать перестановки: исходный порядок, один отсортированный
        вариант и последовательные n-граммы;
      * отрицания («без», «не») и числа стоп-словами не считать;
      * лимит: MAX_SUBQUERIES (EXPANDED_MAX_SUBQUERIES при expanded=True);
        пустой текст -> пустой список;
      * сохранять числа и латиницу («7up», «365 дней»);
      * лемматизация — по желанию pymorphy3 (есть в requirements.txt);
        полезны также транслитерации латиницы/кириллицы («lays» ↔ «лейс»).
    """
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError("TODO 1: generate_subqueries")


# ---------------------------------------------------------------------------
# TODO 2, 3. Бренд и способ приготовления в запросе
# ---------------------------------------------------------------------------


def find_brand(
    tokens: Sequence[str], brand_names: Sequence[str]
) -> Optional[BrandHit]:
    """Найти бренд в нормализованных токенах запроса.

    ``brand_names`` — нормализованные бренды каталога (могут быть
    многословными). Вернуть ``BrandHit(canonical, start, end)`` или None.

    Требуется: совпадение по границам токенов; самое длинное, затем самое
    раннее совпадение; учёт словоформ и транслитерации; небольшой словарь
    нерегулярных написаний («лейс»/«lays», «кфс»/«kfc»); каноническое
    написание бренда из каталога; никаких выводов из общих слов.
    """
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError("TODO 2: find_brand")


def find_cook_spans(tokens: Sequence[str]) -> List[CookSpan]:
    """Найти в токенах запроса способы приготовления.

    Вернуть непересекающиеся ``CookSpan(family, start, end)`` слева направо.
    Позиции — относительно ``tokens``.

    Семейства и примеры: жарка (жареный, обжарить, гриль, мангал), варка
    (вареный, сварить), запекание (запеченный, печеный, «в духовке»),
    копчение, соление, тушение, сушка, вяление, маринование, заморозка,
    консервирование. Сравнивать по леммам, искать самое длинное совпадение.
    Вкусовые прилагательные («соленая карамель») способом не считать.
    Пустой список — если ничего не найдено.
    """
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError("TODO 3: find_cook_spans")


def parse_query(query: str, records: Sequence[FoodRecord]) -> ParsedQuery:
    """Разобрать запрос: слова блюда, бренд, способы приготовления.

    Готово: вызывает ваши find_brand/find_cook_spans; всё, что не бренд и не
    способ приготовления, остаётся в name_tokens (предлоги, отрицания,
    числа не выбрасываются).
    """
    tokens = tokenize(query)
    brand_names = sorted(
        {normalize(record.brand) for record in records if record.brand}
    )
    brand = find_brand(tokens, brand_names)  # TODO 2
    brand_positions = set(range(brand.start, brand.end)) if brand else set()
    remaining = [token for index, token in enumerate(tokens) if index not in brand_positions]

    spans = find_cook_spans(remaining)  # TODO 3
    cook_positions = {index for span in spans for index in range(span.start, span.end)}
    name_tokens = tuple(
        token for index, token in enumerate(remaining) if index not in cook_positions
    )
    cook_tokens = tuple(
        token for index, token in enumerate(remaining) if index in cook_positions
    )
    cooks = tuple(dict.fromkeys(span.family for span in spans))
    return ParsedQuery(
        raw=query,
        tokens=tokens,
        name_tokens=name_tokens,
        brand=brand.canonical if brand else None,
        cooks=cooks,
        cook_tokens=cook_tokens,
    )


# ---------------------------------------------------------------------------
# Готовая сборка индекса (использует TODO 1)
# ---------------------------------------------------------------------------


def build_index(records: Sequence[FoodRecord]) -> Index:
    """Собрать инвертированный индекс из записей каталога."""
    postings: Dict[str, List[int]] = defaultdict(list)
    for record in records:
        seen = set()
        for text in record.searchable_fields().values():
            for subquery in generate_subqueries(text):  # TODO 1
                if subquery.key not in seen:
                    seen.add(subquery.key)
                    postings[subquery.key].append(record.id)
    kept = {
        key: tuple(ids)
        for key, ids in sorted(postings.items())
        if len(ids) <= DF_THRESHOLD
    }
    return Index(tuple(records), kept)


# ---------------------------------------------------------------------------
# TODO 4. Этап 1 — отбор кандидатов
# ---------------------------------------------------------------------------


def retrieve_candidates(
    index: Index, parsed: ParsedQuery
) -> Dict[int, List[Subquery]]:
    """Вернуть ограниченный набор кандидатов: ``{id товара: подзапросы}``.

    1. Сгенерируйте подзапросы запроса (TODO 1) для ``parsed.raw``, названия
       (" ".join(parsed.name_tokens)), бренда и " ".join(parsed.cook_tokens);
       дедуплицируйте ключи.
    2. Найдите их в ``index.postings``; информативность — ``index.idf(key)``.
    3. Перебирайте найденные подзапросы от самых редких, добавляя id записей
       в результат (не более MAX_CANDIDATES уникальных id).
    4. Если кандидатов меньше MIN_CANDIDATES — расширьте набор вариантами
       ``expanded=True`` и/или исправлением опечаток по словарю каталога.
       Каталог целиком не сканировать.
    5. Пустой словарь — если ничего не найдено.
    """
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError("TODO 4: retrieve_candidates")


# ---------------------------------------------------------------------------
# TODO 5. Этап 2 — точное ранжирование
# ---------------------------------------------------------------------------


def score_candidate(
    index: Index, parsed: ParsedQuery, record: FoodRecord
) -> ComponentScores:
    """Оценить кандидата по компонентам (значения в [0, 1]).

    Активные компоненты добавляйте только по запросу:

      name  — сходство слов блюда с ``record.name`` и альтернативными
              названиями: сравнение строк (с учётом/без учёта порядка слов)
              + пересечение словоформ, по возможности с idf-весами.
      words — доля слов блюда из запроса, найденных в названии +
              альтернативных названиях + описании приготовления, с idf-весами
              и учётом опечаток/транслитерации.
      brand — только если parsed.brand: 1.0 при совпадении (словоформы,
              транслитерация), 0.0 если у товара бренда нет, конфликт
              («brand» в conflicts) при другом бренде.
      cook  — только если parsed.cooks: доля совпавших семейств; 0.0 если
              у товара нет данных; конфликт («cook» в conflicts), если
              семейства не пересекаются.

    Вернуть ``ComponentScores(values={...}, conflicts={...})``.
    """
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError("TODO 5: score_candidate")


# ---------------------------------------------------------------------------
# Готовые формула уверенности и поток поиска
# ---------------------------------------------------------------------------


def confidence(scores: ComponentScores) -> float:
    """Взвешенное среднее компонентов (× CONFLICT_FACTOR при конфликтах)."""
    total_weight = sum(WEIGHTS[name] for name in scores.values)
    if total_weight <= 0:
        return 0.0
    value = sum(WEIGHTS[name] * score for name, score in scores.values.items()) / total_weight
    if scores.conflicts:
        value *= CONFLICT_FACTOR
    return max(0.0, min(1.0, value))


def search(index: Index, query: str) -> Dict[str, object]:
    """Двухэтапный поиск: вернуть лучший товар или «нет результата»."""
    if not query.strip():
        return _no_result("Пустой запрос.")

    parsed = parse_query(query, index.records)
    candidates = retrieve_candidates(index, parsed)  # TODO 4
    if not candidates:
        return _no_result("Ни один подзапрос запроса не найден в индексе.")

    scored = []
    for record_id, matched in candidates.items():
        scores = score_candidate(index, parsed, index.records[record_id])  # TODO 5
        scored.append((confidence(scores), record_id, scores, matched))

    scored.sort(key=lambda item: (-item[0], item[1]))
    best_value, best_id, best_scores, best_matched = scored[0]
    if best_value < MIN_CONFIDENCE:
        return _no_result(f"Уверенность {best_value:.2f} ниже порога {MIN_CONFIDENCE:.2f}.")

    record = index.records[best_id]
    matched_subqueries = list(
        dict.fromkeys(subquery.label() for subquery in best_matched)
    )[:MAX_MATCHED_SUBQUERIES]
    labels = {"name": "название", "words": "слова", "brand": "бренд", "cook": "приготовление"}
    parts = [f"{labels[name]} {score:.2f}" for name, score in best_scores.values.items()]
    if best_scores.conflicts:
        parts.append("конфликт: " + ", ".join(sorted(best_scores.conflicts)))
    return {
        "food": {
            "id": record.id,
            "name": record.name,
            "brand": record.brand,
            "cook": record.cook,
            "alternative_names": list(record.alternative_names),
        },
        "confidence": round(best_value, 4),
        "matched_subqueries": matched_subqueries,
        "explanation": "Совпало: " + ", ".join(parts) + ".",
    }


def _no_result(explanation: str) -> Dict[str, object]:
    return {
        "food": None,
        "confidence": 0.0,
        "matched_subqueries": [],
        "explanation": explanation,
    }
