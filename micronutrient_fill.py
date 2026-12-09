"""Дозаполнение основных витаминов и минералов у блюд каталога.

Основные параметры (``MAIN``):

* минералы — ca, fe, mg, p, k (калий), na, zn, cu, mn, se;
* витамины — a, c, d, e, k (витамин K, не калий), b1, b2, pp (= b3, ниацин),
  b6, b9, b12.

Значение считается «есть», если оно не заглушка ``0.001`` (см.
``nutrient_schema.json``: заглушка — «нет данных / ниже разрешения источника»).
Настоящий ноль (``0.0``) — это значение: витамина B12 в яблоке нет.

Значения берутся в таком порядке (первое подходящее выигрывает, уже имеющиеся
настоящие значения записи никогда не заменяются):

1. **Тот же продукт в справочнике USDA** (``usda_sr_reference.json``, см.
   ``build_usda_reference.py``). Около 2,6 тыс. записей каталога — переводы
   продуктов USDA SR Legacy, у которых значения меньше разрешения источника
   (< 1 мг) превратились в заглушки. Запись узнаётся по совпадению энергии, БЖУ
   и минералов; значения подставляются точные.
2. **Самый похожий продукт каталога** («донор»), два уровня:

   * *по названию*: совпадение названия по леммам (с весом редких слов) и
     согласованные энергия и БЖУ. Если название блюда содержит название донора,
     а БЖУ близки, донор — основной ингредиент блюда («сок яблочный ашан» →
     «сок яблочный»);
   * *по виду блюда*: у донора то же главное существительное («торт …», «суп …»,
     «куриные бедра …») и близкие БЖУ; вес такого донора вдвое меньше.

   Значение параметра — взвешенная медиана по ``MAX_DONORS`` лучшим донорам, у
   которых он есть. Блюдо без подходящих доноров остаётся без значений: донор
   «только по БЖУ» (без совпадения названия или вида) в проверке оказался почти
   так же плох, как медиана по каталогу, и не используется.

Все значения на 100 г и в единицах схемы — доноры и справочник уже в них.
Список добавленного возвращается в логе (``fill_micronutrients``); он нужен для
проверки и не входит в сам каталог.
"""

from __future__ import annotations

import copy
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import merge_catalog as mc
import nutrient_units as nu

PLACEHOLDER = nu.PLACEHOLDER

MAIN_MINERALS = ("ca", "fe", "mg", "p", "k", "na", "zn", "cu", "mn", "se")
MAIN_VITAMINS = ("a", "c", "d", "e", "k", "b1", "b2", "pp", "b6", "b9", "b12")
MAIN = {"minerals": MAIN_MINERALS, "vitamins": MAIN_VITAMINS}
#: ниацин в каталоге записан и как pp, и как b3 — это одно вещество
NIACIN_KEYS = ("pp", "b3")

TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+", re.UNICODE)

# --- 1. справочник USDA -----------------------------------------------------
#: сколько совпавших параметров (вода, клетчатка, минералы) нужно, чтобы считать
#: запись каталога копией продукта USDA
USDA_MIN_AGREE = 2
USDA_MACRO_TOLERANCE = 0.06
USDA_MINERAL_ABS = 0.6
USDA_MINERAL_REL = 0.02
USDA_COMPARED_MINERALS = ("ca", "mg", "na", "k", "p", "fe", "zn", "cu", "mn")

# --- 2. похожие блюда -------------------------------------------------------
#: лучших доноров держим для каждого блюда; значение параметра — по первым трём
#: из них, у которых он есть
CANDIDATES = 20
MAX_DONORS = 3
#: порог итоговой схожести (название × БЖУ); подобран по ``evaluate``
MIN_SIMILARITY = 0.5
#: второй уровень: то же главное существительное и БЖУ не хуже этого
HEAD_MIN_MACRO = 0.7
#: ... а вес такого донора — доля от схожести по БЖУ
HEAD_WEIGHT = 0.5
#: слишком общие слова не задают вид блюда
HEAD_STOPWORDS = frozenset("продукт блюдо вкус смесь набор порция добавка ассорти".split())
#: виды блюд, у которых витамины и минералы сильно зависят от рецептуры и
#: обогащения (соки, сиропы, смеси для детей): по ``evaluate()['kind_heads']``
#: предсказание второго уровня для них попадает в ±50 % реже чем в 60 % случаев
HEAD_UNRELIABLE = frozenset(
    "заменитель бульон сок сироп гриб питание шоколад жир котлета ножка треск".split()
)
#: без БЖУ у блюда (нечем проверить донора) нужно почти полное совпадение названия
MIN_NAME_WITHOUT_MACROS = 0.85
#: доля названия донора, которая должна встретиться в названии блюда
MIN_DONOR_COVER = 0.6
#: «поправка» на разное приготовление
COOK_MISMATCH = 0.85
#: слишком частые слова не используются для поиска кандидатов
MAX_POSTING = 4000


def real(value) -> bool:
    """Настоящее значение: число, не заглушка и не отрицательное."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value != PLACEHOLDER
        and value >= 0
    )


def real_value(block: Optional[dict], key: str) -> Optional[float]:
    """Настоящее значение параметра (для ниацина — pp или b3) или ``None``."""
    if not block:
        return None
    for name in (NIACIN_KEYS if key in NIACIN_KEYS else (key,)):
        if real(block.get(name)):
            return block[name]
    return None


def missing_keys(record: dict, block: str) -> List[str]:
    values = record.get(block) or {}
    return [key for key in MAIN[block] if real_value(values, key) is None]


@lru_cache(maxsize=None)
def limits() -> Dict[Tuple[str, str], float]:
    """Максимум каждого основного параметра из ``nutrient_schema.json``."""
    blocks = nu.load_schema()["blocks"]
    return {
        (block, key): blocks[block][key]["max"]
        for block, keys in MAIN.items()
        for key in keys
    }


def donor_value(record: dict, block: str, key: str) -> Optional[float]:
    """Значение, которое можно передать дальше: настоящее и не выше максимума схемы.

    Ошибки источника (цинк 120 мг в сливочном масле) не должны размножаться.
    """
    value = real_value(record.get(block), key)
    if value is None or value > limits()[(block, key)]:
        return None
    return value


def put_value(record: dict, block: str, key: str, value: float) -> None:
    values = record.setdefault(block, {})
    values[key] = value
    if key == "pp" and "b3" in values and not real(values["b3"]):
        values["b3"] = value


def round_significant(value: float) -> float:
    return float(f"{value:.4g}")


def record_key(record: dict) -> str:
    return "|".join(mc.group_key(record))


# ---------------------------------------------------------------------------
# 1. Справочник USDA
# ---------------------------------------------------------------------------


def macro_signature(nutrients: Optional[dict]) -> Optional[tuple]:
    try:
        return (
            round(nutrients["energy"]),
            round(nutrients["protein"], 1),
            round(nutrients["fat"], 1),
            round(nutrients["carbohydrate"], 1),
        )
    except (KeyError, TypeError):
        return None


def _agreement(record: dict, food: dict) -> Tuple[int, int]:
    """(сколько параметров совпало, сколько противоречит) между записью и USDA."""
    agree = bad = 0
    own, ref = record.get("nutrients") or {}, food.get("nutrients") or {}
    for key in ("water", "fiber"):
        if key in own and key in ref:
            if abs(own[key] - ref[key]) <= USDA_MACRO_TOLERANCE:
                agree += 1
            else:
                bad += 1
    own, ref = record.get("minerals") or {}, food.get("minerals") or {}
    for key in USDA_COMPARED_MINERALS:
        if key not in ref or not real(own.get(key)):
            continue
        if abs(own[key] - ref[key]) <= max(USDA_MINERAL_ABS, USDA_MINERAL_REL * ref[key]):
            agree += 1
        else:
            bad += 1
    return agree, bad


def index_usda(foods: Sequence[dict]) -> Dict[tuple, List[dict]]:
    index: Dict[tuple, List[dict]] = defaultdict(list)
    for food in foods:
        signature = macro_signature(food.get("nutrients"))
        if signature:
            index[signature].append(food)
    return index


def match_usda(record: dict, index: Dict[tuple, List[dict]]) -> Optional[dict]:
    signature = macro_signature(record.get("nutrients"))
    if not signature:
        return None
    best = None
    for food in index.get(signature, ()):
        agree, bad = _agreement(record, food)
        if bad or agree < USDA_MIN_AGREE:
            continue
        if best is None or agree > best[0]:
            best = (agree, food)
    return best[1] if best else None


def restore_from_usda(records: Sequence[dict], foods: Sequence[dict], stats: Counter) -> List[dict]:
    index = index_usda(foods)
    log = []
    for record in records:
        food = match_usda(record, index)
        if food is None:
            continue
        stats["usda_matched"] += 1
        added = []
        for block in MAIN:
            reference = food.get(block) or {}
            for key in missing_keys(record, block):
                if key in reference:
                    put_value(record, block, key, reference[key])
                    added.append(f"{block}.{key}")
        if added:
            stats["usda_restored_records"] += 1
            stats["usda_restored_values"] += len(added)
            log.append(
                {"key": record_key(record), "method": "usda", "source": f"{food['name']} (fdc {food['id']})", "added": added}
            )
    return log


# ---------------------------------------------------------------------------
# 2. Похожие блюда
# ---------------------------------------------------------------------------


def name_tokens(name: str) -> frozenset:
    tokens = set()
    for token in TOKEN.findall(mc.normalize(name)):
        if token[0].isdigit():
            tokens.add(token.replace(",", "."))
        elif token not in mc.DISH_STOPWORDS:
            tokens.add(mc.lemmatize(token))
    return frozenset(tokens)


@lru_cache(maxsize=None)
def head_noun(name: str) -> Optional[str]:
    """Главное слово названия: первое существительное (иначе первое слово)."""
    morph = mc._morph()
    first = None
    for token in TOKEN.findall(mc.normalize(name)):
        if token[0].isdigit() or token in mc.DISH_STOPWORDS:
            continue
        parsed = morph.parse(token)[0]
        lemma = parsed.normal_form.replace("ё", "е")
        if first is None:
            first = lemma
        if parsed.tag.POS == "NOUN":
            return lemma
    return first


def macro_score(first: Optional[dict], second: Optional[dict]) -> Optional[float]:
    """1 — БЖУ и энергия совпадают, 0 — далеки; ``None`` — сравнивать нечем."""
    if not first or not second:
        return None
    parts = []
    for key in ("energy", "protein", "fat", "carbohydrate"):
        a, b = first.get(key), second.get(key)
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            continue
        top = max(a, b)
        scale = 0.25 * top + 15 if key == "energy" else 0.3 * top + 2
        parts.append(min(1.0, abs(a - b) / scale))
    if len(parts) < 3:
        return None
    return 1.0 - sum(parts) / len(parts)


class SimilarIndex:
    """Индекс доноров: названия по леммам, веса слов, значения параметров."""

    def __init__(self, records: Sequence[dict]):
        self.records = records
        self.tokens = [name_tokens(record["name"]) for record in records]
        frequency: Counter = Counter()
        for tokens in self.tokens:
            frequency.update(tokens)
        total = len(records)
        self.weight = {t: math.log((total + 1) / (n + 1)) + 1.0 for t, n in frequency.items()}
        self.heads = [head_noun(record["name"]) for record in records]
        self.postings: Dict[str, List[int]] = defaultdict(list)
        self.by_head: Dict[str, List[int]] = defaultdict(list)
        for index, tokens in enumerate(self.tokens):
            if self._has_values(records[index]):
                for token in tokens:
                    self.postings[token].append(index)
                if self.heads[index]:
                    self.by_head[self.heads[index]].append(index)

    @staticmethod
    def _has_values(record: dict) -> bool:
        return any(
            real_value(record.get(block), key) is not None
            for block, keys in MAIN.items()
            for key in keys
        )

    def total(self, tokens: Iterable[str]) -> float:
        return sum(self.weight.get(token, 1.0) for token in tokens)

    def similarity(self, recipient: int, donor: int) -> Optional[Tuple[float, float]]:
        """(итоговая схожесть, схожесть названий) или ``None``, если донор не подходит."""
        a, b = self.tokens[recipient], self.tokens[donor]
        shared = a & b
        if not shared:
            return None
        shared_weight = self.total(shared)
        cover = shared_weight / self.total(b)
        if cover < MIN_DONOR_COVER:
            return None
        name_score = 2 * shared_weight / (self.total(a) + self.total(b))
        macro = macro_score(self.records[recipient].get("nutrients"), self.records[donor].get("nutrients"))
        if macro is None:
            if name_score < MIN_NAME_WITHOUT_MACROS:
                return None
            score = name_score
        else:
            score = name_score * macro
        if mc.cook_key(self.records[recipient]) != mc.cook_key(self.records[donor]):
            score *= COOK_MISMATCH
        return (score, name_score) if score >= MIN_SIMILARITY else None

    def candidates(self, recipient: int, exclude=lambda donor: False) -> List[Tuple[float, int, int]]:
        """Лучшие доноры: ``(вес, донор, уровень)``; уровень 1 — по названию, 2 — по виду блюда."""
        pool = set()
        for token in self.tokens[recipient]:
            posting = self.postings.get(token, ())
            if len(posting) <= MAX_POSTING:
                pool.update(posting)
        by_name = []
        for donor in pool:
            if donor == recipient or exclude(donor):
                continue
            result = self.similarity(recipient, donor)
            if result:
                by_name.append((result[0], donor, 1))
        by_name.sort(key=lambda item: (-item[0], item[1]))
        by_name = by_name[:CANDIDATES]

        taken = {donor for _, donor, _ in by_name}
        by_kind = []
        head = self.heads[recipient]
        if head and head not in HEAD_STOPWORDS and head not in HEAD_UNRELIABLE:
            own = self.records[recipient].get("nutrients")
            for donor in self.by_head.get(head, ()):
                if donor == recipient or donor in taken or exclude(donor):
                    continue
                macro = macro_score(own, self.records[donor].get("nutrients"))
                if macro is not None and macro >= HEAD_MIN_MACRO:
                    by_kind.append((HEAD_WEIGHT * macro, donor, 2))
            by_kind.sort(key=lambda item: (-item[0], item[1]))
        return by_name + by_kind[:CANDIDATES]


def weighted_median(pairs: Sequence[Tuple[float, float]]) -> float:
    """Медиана значений с весами; при равенстве половин — среднее двух середин."""
    ordered = sorted(pairs)
    total = sum(weight for _, weight in ordered)
    running = 0.0
    for position, (value, weight) in enumerate(ordered):
        running += weight
        if running > total / 2 + 1e-12:
            return value
        if abs(running - total / 2) <= 1e-12:
            return (value + ordered[position + 1][0]) / 2
    return ordered[-1][0]


def predict(
    index: SimilarIndex,
    recipient: int,
    wanted: Dict[str, Sequence[str]],
    exclude=lambda donor: False,
) -> Tuple[Dict[Tuple[str, str], float], List[Tuple[float, int, int]]]:
    """Значения недостающих параметров по лучшим донорам. Запись не меняет."""
    candidates = index.candidates(recipient, exclude)
    result: Dict[Tuple[str, str], float] = {}
    for block, keys in wanted.items():
        for key in keys:
            pairs = []
            for score, donor, _ in candidates:
                value = donor_value(index.records[donor], block, key)
                if value is not None:
                    pairs.append((value, score))
                    if len(pairs) == MAX_DONORS:
                        break
            if pairs:
                result[(block, key)] = weighted_median(pairs)
    return result, candidates


def fill_from_similar(records: Sequence[dict], stats: Counter) -> List[dict]:
    index = SimilarIndex(records)
    log = []
    additions = []
    # сначала считаем по неизменённому каталогу: добавленное не становится донором
    for position, record in enumerate(records):
        wanted = {block: missing_keys(record, block) for block in MAIN}
        wanted = {block: keys for block, keys in wanted.items() if keys}
        if not wanted:
            continue
        values, candidates = predict(index, position, wanted)
        if values:
            additions.append((position, values, candidates))
    for position, values, candidates in additions:
        record = records[position]
        for (block, key), value in values.items():
            put_value(record, block, key, round_significant(value))
        method = "similar" if candidates[0][2] == 1 else "kind"
        stats[f"{method}_filled_records"] += 1
        stats[f"{method}_filled_values"] += len(values)
        donors = [index.records[d]["name"] for _, d, _ in candidates[:MAX_DONORS]]
        log.append(
            {
                "key": record_key(record),
                "method": method,
                "score": round(candidates[0][0], 3),
                "donors": donors,
                "added": [f"{block}.{key}" for block, key in values],
            }
        )
    return log


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------


def coverage(records: Sequence[dict]) -> Dict[str, int]:
    """Сколько записей имеют хотя бы N основных минералов/витаминов (для отчёта)."""
    result: Counter = Counter()
    for record in records:
        for block, keys in MAIN.items():
            have = len(keys) - len(missing_keys(record, block))
            half = (len(keys) + 1) // 2
            result[f"{block}_any"] += have > 0
            result[f"{block}_at_least_half"] += have >= half
            result[f"{block}_all"] += have == len(keys)
    result["records"] = len(records)
    return dict(result)


def fill_micronutrients(
    records: Sequence[dict],
    usda_foods: Optional[Sequence[dict]] = None,
    stats: Optional[Counter] = None,
) -> List[dict]:
    """Дозаполнить основные витамины и минералы на месте; вернуть лог добавленного."""
    stats = stats if stats is not None else Counter()
    log: List[dict] = []
    if usda_foods:
        log += restore_from_usda(records, usda_foods, stats)
    log += fill_from_similar(records, stats)
    return log


# ---------------------------------------------------------------------------
# Проверка точности
# ---------------------------------------------------------------------------


def evaluate(records: Sequence[dict], usda_foods: Sequence[dict]) -> dict:
    """Как точно «похожие блюда» восстанавливают известные значения.

    Берутся записи с хорошо известными значениями (после ``restore_from_usda`` у
    них не меньше половины основных минералов). Для каждой значения «скрываются»
    и предсказываются по остальным записям, кроме однофамильцев (то же название
    по леммам — такие уже склеены ранее). Метрика — доля предсказаний, которые
    отличаются от настоящего значения не более чем на 50 %
    (``|p − t| / max(p, t, пол) ≤ 0.5``, пол — 10-й процентиль значений параметра);
    для сравнения — то же для медианы по каталогу. ``kind_heads`` — то же по
    главным существительным для предсказаний второго уровня (по виду блюда): по
    ним составлен ``HEAD_UNRELIABLE``.
    """
    records = copy.deepcopy(list(records))
    restore_from_usda(records, usda_foods, Counter())
    index = SimilarIndex(records)

    floors, medians = {}, {}
    for block, keys in MAIN.items():
        for key in keys:
            values = sorted(
                v for r in records for v in [real_value(r.get(block), key)] if v is not None
            )
            positive = [v for v in values if v > 0]
            floors[(block, key)] = positive[len(positive) // 10] if positive else 0.01
            medians[(block, key)] = values[len(values) // 2] if values else 0.0

    def error(predicted, truth, block, key):
        return abs(predicted - truth) / max(abs(truth), abs(predicted), floors[(block, key)])

    half = (len(MAIN_MINERALS) + 1) // 2
    result = {"records": 0, "values": 0, "within_50": 0, "baseline_within_50": 0}
    by_tier = defaultdict(lambda: [0, 0])
    kind_heads = defaultdict(lambda: [0, 0, 0])
    for position, record in enumerate(records):
        if len(MAIN_MINERALS) - len(missing_keys(record, "minerals")) < half:
            continue
        same_name = index.tokens[position]
        values, candidates = predict(
            index,
            position,
            {block: list(keys) for block, keys in MAIN.items()},
            exclude=lambda donor: index.tokens[donor] == same_name,
        )
        if not values:
            continue
        tier = candidates[0][2]
        result["records"] += 1
        for (block, key), predicted in values.items():
            truth = real_value(record.get(block), key)
            if truth is None:
                continue
            good = error(predicted, truth, block, key) <= 0.5
            base = error(medians[(block, key)], truth, block, key) <= 0.5
            result["values"] += 1
            result["within_50"] += good
            result["baseline_within_50"] += base
            by_tier[tier][0] += 1
            by_tier[tier][1] += good
            if tier == 2:
                head = kind_heads[index.heads[position]]
                head[0] += 1
                head[1] += good
                head[2] += base
    result["by_tier"] = {
        str(tier): {"values": n, "within_50": g} for tier, (n, g) in sorted(by_tier.items())
    }
    result["kind_heads"] = {
        head: {"values": n, "within_50": g, "baseline_within_50": b}
        for head, (n, g, b) in sorted(kind_heads.items(), key=lambda item: -item[1][0])
    }
    return result
