"""Слияние дублей каталога и дозаполнение справочных полей.

Записи считаются одним блюдом, если совпадают нормализованные
``name + brand + cook``.  Для каждой группы:

* name/brand/cook берутся из первой записи (порядок каталога сохраняется);
* alternative_names объединяются без дублей;
* nutrients, vitamins, minerals, amino_acids, fatty_acids, sugars, sizes
  копируются целыми блоками из наиболее полной и внутренне согласованной
  записи группы для соответствующего блока; недостающие ключи внутри блока
  добираются из других записей группы;
* затем недостающие блоки и ключи нутриентов дозаполняются по записям с тем же
  блюдом (лемматизированное имя; приоритет — тот же способ приготовления);
* недостающие макросы восстанавливаются из энергии по формуле Атуотера
  (4/9/4), а если остаток энергии в пределах допуска, отсутствующий компонент
  считается нулевым (типично для воды, напитков, мяса без углеводов);
* поля происхождения (sources, source_ids, reference_ids) в результат не
  попадают.

Исходный foods.jsonl не изменяется.

Запуск:
    python merge_catalog.py \
        --foods foods.jsonl \
        --out foods.merged.jsonl \
        --report merge_report.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

#: Справочные блоки и их поля.
REFERENCE_FIELDS = (
    "nutrients",
    "vitamins",
    "minerals",
    "amino_acids",
    "fatty_acids",
    "sugars",
    "sizes",
)

#: Ключи нутриентов, которые дозаполняются в первую очередь.
CORE_NUTRIENTS = (
    "energy",
    "protein",
    "fat",
    "carbohydrate",
    "fiber",
    "sugar",
    "water",
    "ash",
    "starch",
)

MACRO_FACTORS = {"protein": 4.0, "fat": 9.0, "carbohydrate": 4.0}
ALCOHOL_FACTOR = 7.0

#: Если остаток энергии меньше этого значения, отсутствующий макрос = 0.
ZERO_MACRO_TOLERANCE = 15.0

#: Правдоподобные границы размера порции, граммы.
MIN_SIZE_GRAMS = 0.05
MAX_SIZE_GRAMS = 5000.0

DISH_STOPWORDS = frozenset(
    "а бы в во для до же за и из или к ко ли на над о об от по под при про с "
    "со у через".split()
)
TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

_MORPH = None


# ---------------------------------------------------------------------------
# Нормализация и лемматизация
# ---------------------------------------------------------------------------


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text).casefold()).replace("ё", "е").strip()


def cook_text(cook: object) -> str:
    if isinstance(cook, list):
        return ", ".join(str(item) for item in cook)
    return str(cook) if cook else ""


def group_key(record: dict) -> Tuple[str, str, str]:
    """Ключ склейки: name+brand+cook после нормализации."""
    return (
        normalize(record.get("name", "")),
        normalize(record.get("brand") or ""),
        normalize(cook_text(record.get("cook"))),
    )


def cook_key(record: dict) -> str:
    return normalize(cook_text(record.get("cook")))


def _morph():
    global _MORPH
    if _MORPH is None:
        import pymorphy3

        _MORPH = pymorphy3.MorphAnalyzer()
    return _MORPH


@lru_cache(maxsize=None)
def lemmatize(token: str) -> str:
    if not token or token.isdigit():
        return token
    return _morph().parse(token)[0].normal_form.replace("ё", "е")


@lru_cache(maxsize=None)
def dish_key(name: str) -> Tuple[str, ...]:
    """Лемматизированное имя блюда без учёта порядка слов."""
    tokens = [normalize(token) for token in TOKEN_RE.findall(normalize(name))]
    return tuple(
        sorted(lemmatize(token) for token in tokens if token not in DISH_STOPWORDS)
    )


# ---------------------------------------------------------------------------
# Числовые данные и проверки правдоподобия
# ---------------------------------------------------------------------------


def numeric_mapping(record: dict, field: str) -> Dict[str, float]:
    value = record.get(field)
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, number in value.items():
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            if math.isfinite(number):
                result[str(key)] = float(number)
    return result


def valid_sizes(record: dict) -> Dict[str, float]:
    return {
        key: value
        for key, value in numeric_mapping(record, "sizes").items()
        if MIN_SIZE_GRAMS <= value <= MAX_SIZE_GRAMS
    }


def energy_error(record: dict) -> Optional[float]:
    nutrients = numeric_mapping(record, "nutrients")
    energy = nutrients.get("energy")
    if energy is None or energy <= 0:
        return None
    calculated = (
        4 * nutrients.get("protein", 0.0)
        + 9 * nutrients.get("fat", 0.0)
        + 4 * nutrients.get("carbohydrate", 0.0)
    )
    if calculated <= 0:
        return None
    return abs(energy - calculated) / energy


def mass_balance(record: dict) -> Optional[float]:
    nutrients = numeric_mapping(record, "nutrients")
    parts = [
        nutrients.get(key)
        for key in ("protein", "fat", "carbohydrate", "water", "ash", "fiber")
    ]
    present = [value for value in parts if value is not None]
    return sum(present) if present else None


def negative_values(record: dict) -> int:
    return sum(
        1
        for field in REFERENCE_FIELDS
        for value in numeric_mapping(record, field).values()
        if value < 0
    )


def plausibility_score(record: dict) -> float:
    """Общая полнота и согласованность записи (для выбора донора)."""
    nutrients = numeric_mapping(record, "nutrients")
    vitamins = numeric_mapping(record, "vitamins")
    minerals = numeric_mapping(record, "minerals")
    extras = sum(
        len(numeric_mapping(record, field))
        for field in ("amino_acids", "fatty_acids", "sugars")
    )
    sizes = len(valid_sizes(record))

    score = 2.0 * len(nutrients) + 0.8 * len(vitamins) + 0.8 * len(minerals)
    score += 0.4 * extras + 2.0 * sizes

    error = energy_error(record)
    if error is None:
        score -= 3.0
    elif error <= 0.30:
        score += 6.0
    elif error <= 0.50:
        score += 1.0
    else:
        score -= 5.0

    balance = mass_balance(record)
    if balance is not None:
        score += 3.0 if balance <= 105.0 else -6.0

    score -= 2.0 * negative_values(record)
    return score


def section_score(record: dict, field: str) -> Optional[float]:
    """Оценка полноты одного справочного блока."""
    if field == "sizes":
        count = len(valid_sizes(record))
        return float(count) if count else None

    values = numeric_mapping(record, field)
    if not values:
        return None
    score = float(len(values))
    if field == "nutrients":
        error = energy_error(record)
        if error is None:
            score -= 2.0
        elif error <= 0.30:
            score += 10.0
        elif error <= 0.50:
            score += 4.0
        elif error > 0.70:
            score -= 10.0
        balance = mass_balance(record)
        if balance is not None and balance > 110.0:
            score -= 8.0
    return score


# ---------------------------------------------------------------------------
# Выбор доноров
# ---------------------------------------------------------------------------


def aliases(members: Sequence[dict]) -> List[str]:
    result: List[str] = []
    seen = set()
    for member in members:
        for alias in member.get("alternative_names") or ():
            key = normalize(alias)
            if key and key not in seen:
                seen.add(key)
                result.append(alias)
    return result


def choose_donor(members: Sequence[dict], field: str) -> Optional[dict]:
    scored = []
    for index, member in enumerate(members):
        score = section_score(member, field)
        if score is not None:
            scored.append((score, plausibility_score(member), -index, member))
    return max(scored, key=lambda item: item[:3])[3] if scored else None


#: Блоки справочных полей. Внутри блока значения берутся из одной записи,
#: чтобы не смешивать разные шкалы единиц.
BLOCKS = (
    ("nutrients",),
    ("vitamins", "minerals"),
    ("amino_acids", "fatty_acids", "sugars"),
    ("sizes",),
)


def block_score(record: dict, fields: Sequence[str]) -> Optional[float]:
    if fields == ("nutrients",):
        return section_score(record, "nutrients")
    if fields == ("vitamins", "minerals"):
        vitamins = len(numeric_mapping(record, "vitamins"))
        minerals = len(numeric_mapping(record, "minerals"))
        if not vitamins and not minerals:
            return None
        return float(vitamins + minerals + (2 if vitamins and minerals else 0))
    if fields == ("amino_acids", "fatty_acids", "sugars"):
        score = sum(len(numeric_mapping(record, field)) for field in fields)
        return float(score) if score else None
    if fields == ("sizes",):
        count = len(valid_sizes(record))
        return float(count) if count else None
    raise ValueError(f"unknown block: {fields}")


def choose_block_donor(members: Sequence[dict], fields: Sequence[str]) -> Optional[dict]:
    scored = []
    for index, member in enumerate(members):
        score = block_score(member, fields)
        if score is not None:
            scored.append((score, plausibility_score(member), -index, member))
    return max(scored, key=lambda item: item[:3])[3] if scored else None


def _median(values: Iterable[float]) -> float:
    return float(statistics.median(list(values)))


def merge_group(members: Sequence[dict]) -> dict:
    """Склеить одну группу записей в одну.

    Блоки справочных данных берутся из лучшей записи целиком (единицы внутри
    блока не смешиваются). Недостающие ключи nutrients/sizes внутри группы
    добираются медианой по остальным записям группы.
    """
    representative = members[0]
    merged: dict = {"name": representative["name"]}
    if representative.get("brand"):
        merged["brand"] = representative["brand"]
    if representative.get("cook"):
        merged["cook"] = representative["cook"]
    merged_aliases = aliases(members)
    if merged_aliases:
        merged["alternative_names"] = merged_aliases

    for fields in BLOCKS:
        block_donor = choose_block_donor(members, fields)
        if block_donor is None:
            continue
        for field in fields:
            values = (
                valid_sizes(block_donor)
                if field == "sizes"
                else numeric_mapping(block_donor, field)
            )
            if not values:
                field_donor = choose_donor(members, field)
                if field_donor is None:
                    continue
                values = (
                    valid_sizes(field_donor)
                    if field == "sizes"
                    else numeric_mapping(field_donor, field)
                )
            if values:
                merged[field] = values

    # Добираем недостающие ключи нутриентов из других записей группы.
    nutrient_values = dict(merged.get("nutrients") or {})
    if nutrient_values:
        candidates: Dict[str, List[float]] = defaultdict(list)
        for member in members:
            for key, value in numeric_mapping(member, "nutrients").items():
                if key not in nutrient_values:
                    candidates[key].append(value)
        for key, values in candidates.items():
            nutrient_values[key] = round(_median(values), 4)
        merged["nutrients"] = nutrient_values

    # Добираем недостающие размеры порций (граммы, единая шкала).
    size_values = dict(merged.get("sizes") or {})
    if size_values:
        candidates = defaultdict(list)
        for member in members:
            for key, value in valid_sizes(member).items():
                if key not in size_values:
                    candidates[key].append(value)
        for key, values in candidates.items():
            size_values[key] = round(_median(values), 2)
        merged["sizes"] = size_values
    return merged


# ---------------------------------------------------------------------------
# Загрузка
# ---------------------------------------------------------------------------


def load_catalog(path: str) -> List[dict]:
    records = []
    with open(path, "r", encoding="utf-8") as source:
        for line in source:
            if line.strip():
                records.append(json.loads(line))
    return records


# ---------------------------------------------------------------------------
# Межгрупповое дозаполнение
# ---------------------------------------------------------------------------


def _best_index(records: Sequence[dict], indices: Sequence[int], field: str) -> int:
    return max(
        indices,
        key=lambda index: (
            section_score(records[index], field) or 0.0,
            plausibility_score(records[index]),
            -index,
        ),
    )


def _macro_similar(first: dict, second: dict, tolerance: float = 0.45) -> bool:
    """Похожи ли макросы двух записей (чтобы не брать данные другого блюда/вида)."""
    left = numeric_mapping(first, "nutrients")
    right = numeric_mapping(second, "nutrients")
    comparisons = 0
    for key in ("energy", "protein", "fat", "carbohydrate"):
        if key not in left or key not in right:
            continue
        comparisons += 1
        a, b = left[key], right[key]
        if abs(a - b) / max(abs(a), abs(b), 1.0) > tolerance:
            return False
    return comparisons > 0


def _block_consistent_with_nutrients(record: dict, field: str) -> bool:
    """Отсечь явно противоречивые блоки (например, сахара больше углеводов)."""
    nutrients = numeric_mapping(record, "nutrients")
    values = numeric_mapping(record, field)
    if not values or not nutrients:
        return True
    if field == "sugars":
        carbohydrate = nutrients.get("carbohydrate")
        if carbohydrate is not None and sum(values.values()) > carbohydrate * 1.2 + 2:
            return False
    if field == "fatty_acids":
        fat = nutrients.get("fat")
        if fat is not None and sum(values.values()) > fat * 1.5 + 2:
            return False
    if field == "amino_acids":
        protein = nutrients.get("protein")
        if protein is not None and sum(values.values()) > protein * 1.5 + 2:
            return False
    return True


def fill_missing_blocks(records: Sequence[dict], stats: Counter) -> None:
    """Дозаполнить отсутствующие блоки по записям с тем же блюдом.

    Данные другого способа приготовления берутся только при похожих макросах;
    иначе можно получить, например, сахара сушёного яблока у печёного.
    """
    by_dish: Dict[Tuple[str, tuple], List[int]] = defaultdict(list)
    for index, record in enumerate(records):
        key = dish_key(record["name"])
        for field in REFERENCE_FIELDS:
            if record.get(field):
                by_dish[(field, key)].append(index)

    for index, record in enumerate(records):
        key = dish_key(record["name"])
        has_nutrients = bool(record.get("nutrients"))
        for field in REFERENCE_FIELDS:
            if record.get(field):
                continue
            candidates = by_dish.get((field, key), [])
            if not candidates:
                continue
            same_cook = [
                other
                for other in candidates
                if cook_key(records[other]) == cook_key(record)
            ]
            if field == "sizes":
                pool = same_cook or candidates
            elif has_nutrients:
                similar = [
                    other
                    for other in candidates
                    if _macro_similar(record, records[other])
                ]
                pool = same_cook or similar
            else:
                pool = same_cook
            if not pool:
                continue
            donor = records[_best_index(records, pool, field)]
            values = valid_sizes(donor) if field == "sizes" else numeric_mapping(donor, field)
            if values:
                record[field] = values
                stats[f"filled_block:{field}"] += 1


def fill_missing_nutrients(records: Sequence[dict], stats: Counter) -> None:
    """Дозаполнить отсутствующие ключи нутриентов и макросы."""
    by_dish: Dict[tuple, List[int]] = defaultdict(list)
    for index, record in enumerate(records):
        if record.get("nutrients"):
            by_dish[dish_key(record["name"])].append(index)

    for index, record in enumerate(records):
        nutrients = record.get("nutrients")
        if not nutrients:
            continue
        key = dish_key(record["name"])
        candidates = by_dish.get(key, [])

        for nutrient in CORE_NUTRIENTS:
            if nutrient in nutrients:
                continue
            with_value = [
                other
                for other in candidates
                if nutrient in (records[other].get("nutrients") or {})
                and isinstance(
                    records[other]["nutrients"][nutrient], (int, float)
                )
            ]
            if not with_value:
                continue
            same_cook = [
                other
                for other in with_value
                if cook_key(records[other]) == cook_key(record)
            ]
            if same_cook:
                pool = same_cook
            else:
                pool = [
                    other
                    for other in with_value
                    if _macro_similar(record, records[other])
                ]
            if not pool:
                continue
            values = [float(records[other]["nutrients"][nutrient]) for other in pool]
            nutrients[nutrient] = round(_median(values), 4)
            stats["filled_nutrient_keys"] += 1

        _fill_derived_nutrients(nutrients, stats)

    # Вода, соль и подобные продукты без энергии/макросов.
    for record in records:
        nutrients = record.get("nutrients")
        if not nutrients:
            continue
        if "energy" not in nutrients and not any(
            key in nutrients for key in MACRO_FACTORS
        ):
            water = nutrients.get("water")
            ash = nutrients.get("ash")
            water_only = isinstance(water, (int, float)) and water >= 95
            ash_only = isinstance(ash, (int, float)) and ash >= 95
            if water_only or ash_only:
                for key in ("energy", "protein", "fat", "carbohydrate", "fiber", "sugar"):
                    nutrients.setdefault(key, 0.0)
                stats["water_only_filled"] += 1


def _fill_derived_nutrients(nutrients: dict, stats: Counter) -> None:
    """Восстановить макросы из энергии (Атуотер) или обнулить остаток."""
    for _ in range(4):
        changed = False
        energy = nutrients.get("energy")
        macro_present = {key for key in MACRO_FACTORS if key in nutrients}
        missing = [key for key in MACRO_FACTORS if key not in nutrients]

        if energy is None and len(missing) == 0:
            energy = (
                4 * float(nutrients["protein"])
                + 9 * float(nutrients["fat"])
                + 4 * float(nutrients["carbohydrate"])
            )
            nutrients["energy"] = round(energy, 1)
            stats["derived_energy"] += 1
            changed = True
        elif isinstance(energy, (int, float)) and missing:
            alcohol = nutrients.get("alcohol")
            alcohol = float(alcohol) if isinstance(alcohol, (int, float)) else 0.0
            residual = float(energy) - ALCOHOL_FACTOR * alcohol - sum(
                MACRO_FACTORS[key] * float(nutrients[key]) for key in macro_present
            )
            if len(missing) == 1:
                value = residual / MACRO_FACTORS[missing[0]]
                if value > 0.0:
                    nutrients[missing[0]] = round(min(value, 100.0), 2)
                    stats["derived_macros"] += 1
                    changed = True
                else:
                    nutrients[missing[0]] = 0.0
                    stats["zeroed_macros"] += 1
                    changed = True
            elif residual <= ZERO_MACRO_TOLERANCE:
                for key in missing:
                    nutrients[key] = 0.0
                stats["zeroed_macros"] += len(missing)
                changed = True
        if not changed:
            break


# ---------------------------------------------------------------------------
# Сборка и отчёт
# ---------------------------------------------------------------------------


def merge_catalog(records: Sequence[dict]) -> Tuple[List[dict], Dict[str, object]]:
    """Слить дубли и дозаполнить справочные данные."""
    groups: Dict[Tuple[str, str, str], List[dict]] = defaultdict(list)
    for line_id, record in enumerate(records):
        record = dict(record)
        record["_line"] = line_id
        groups[group_key(record)].append(record)

    merged_records: List[dict] = []
    duplicate_sizes = Counter()
    duplicate_groups_with_source = 0
    for members in groups.values():
        merged_records.append(merge_group(members))
        duplicate_sizes[len(members)] += 1
        if len(members) > 1 and any(member.get("source") for member in members):
            duplicate_groups_with_source += 1

    # groups preserve first-occurrence order, so merged_records is stable;
    # no extra sorting is needed.

    coverage_after_merge = {
        field: sum(1 for record in merged_records if record.get(field))
        for field in REFERENCE_FIELDS
    }

    stats: Counter = Counter()
    fill_missing_blocks(merged_records, stats)
    fill_missing_nutrients(merged_records, stats)

    dropped_inconsistent = 0
    for record in merged_records:
        for field in ("sugars", "fatty_acids", "amino_acids"):
            if record.get(field) and not _block_consistent_with_nutrients(record, field):
                record.pop(field, None)
                dropped_inconsistent += 1

    # Убираем служебные поля происхождения, если они где-то появились.
    for record in merged_records:
        for field in ("sources", "source_ids", "reference_ids", "source", "source_id"):
            record.pop(field, None)

    field_coverage = {
        field: sum(1 for record in merged_records if record.get(field))
        for field in REFERENCE_FIELDS
    }
    missing_core = {
        nutrient: sum(
            1
            for record in merged_records
            if record.get("nutrients") and nutrient not in record["nutrients"]
        )
        for nutrient in CORE_NUTRIENTS
    }
    energy_errors = [
        error for error in (energy_error(record) for record in merged_records)
        if error is not None
    ]

    result = {
        "method": (
            "Merge by normalized name+brand+cook. name/brand/cook from the first "
            "record; alternative_names unioned. Reference blocks copied whole from "
            "the most complete/consistent source record (nutrients; vitamins+"
            "minerals; amino_acids+fatty_acids+sugars; sizes), missing keys inside a "
            "block are filled from the group. Missing blocks and core nutrients are "
            "then filled from records with the same lemmatized dish name (same cook "
            "preferred). Missing macros are derived from Atwater energy or set to 0 "
            "when the remaining energy is within tolerance. Provenance fields are "
            "not included."
        ),
        "input_records": len(records),
        "output_records": len(merged_records),
        "groups_merged": sum(
            count for size, count in duplicate_sizes.items() if size > 1
        ),
        "records_removed": len(records) - len(merged_records),
        "max_group_size": max(duplicate_sizes),
        "group_size_histogram": {
            str(size): count for size, count in sorted(duplicate_sizes.items())
        },
        "duplicate_groups_with_source_records": duplicate_groups_with_source,
        "coverage_after_merge": coverage_after_merge,
        "field_coverage": field_coverage,
        "filled_blocks": {
            field: stats[f"filled_block:{field}"] for field in REFERENCE_FIELDS
        },
        "filled_nutrient_keys": stats["filled_nutrient_keys"],
        "derived_energy": stats["derived_energy"],
        "derived_macros": stats["derived_macros"],
        "zeroed_macros": stats["zeroed_macros"],
        "water_only_filled": stats["water_only_filled"],
        "dropped_inconsistent_blocks": dropped_inconsistent,
        "remaining_without_nutrients": sum(
            1 for record in merged_records if not record.get("nutrients")
        ),
        "missing_core_nutrients": missing_core,
        "energy_consistency": {
            "checked_records": len(energy_errors),
            "within_35_percent": sum(1 for error in energy_errors if error <= 0.35),
            "within_50_percent": sum(1 for error in energy_errors if error <= 0.50),
            "over_50_percent": sum(1 for error in energy_errors if error > 0.50),
        },
        "size_bounds_grams": [MIN_SIZE_GRAMS, MAX_SIZE_GRAMS],
        "examples": _examples(groups, merged_records),
    }
    return merged_records, result


def _examples(
    groups: Dict[Tuple[str, str, str], List[dict]],
    merged_records: Sequence[dict],
) -> List[dict]:
    by_key = {group_key(record): record for record in merged_records}
    examples = []
    for key, members in groups.items():
        if len(members) < 2 or len(examples) >= 8:
            continue
        merged = by_key.get(key, {})
        examples.append(
            {
                "key": list(key),
                "source_lines": [member["_line"] for member in members],
                "input_nutrients": [
                    {
                        "line": member["_line"],
                        "energy": (member.get("nutrients") or {}).get("energy"),
                        "nutrient_keys": len(member.get("nutrients") or {}),
                        "vitamins": len(member.get("vitamins") or {}),
                        "minerals": len(member.get("minerals") or {}),
                        "sizes": member.get("sizes") or {},
                    }
                    for member in members
                ],
                "merged": {
                    "nutrient_keys": len(merged.get("nutrients") or {}),
                    "vitamins_keys": len(merged.get("vitamins") or {}),
                    "minerals_keys": len(merged.get("minerals") or {}),
                    "sizes": merged.get("sizes") or {},
                },
            }
        )
    return examples


def write_jsonl(path: str, records: Iterable[dict]) -> None:
    with open(path, "w", encoding="utf-8") as target:
        for record in records:
            target.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Слияние дублей каталога еды.")
    parser.add_argument("--foods", default="foods.jsonl")
    parser.add_argument("--out", default="foods.merged.jsonl")
    parser.add_argument("--report", default="merge_report.json")
    args = parser.parse_args(argv)

    records = load_catalog(args.foods)
    merged, stats = merge_catalog(records)
    write_jsonl(args.out, merged)
    Path(args.report).write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    filled = sum(stats["filled_blocks"].values())
    print(
        f"input: {stats['input_records']} records | output: {stats['output_records']} | "
        f"merged groups: {stats['groups_merged']} | removed: {stats['records_removed']} | "
        f"filled blocks: {filled}"
    )
    print(f"written: {args.out}, {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
