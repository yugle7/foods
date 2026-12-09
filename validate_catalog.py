"""Проверка качества каталога foods.jsonl / foods.clean.jsonl.

Запуск::

    python validate_catalog.py foods.clean.jsonl
    python validate_catalog.py foods.clean.jsonl --baseline foods.jsonl --report validation.json

Проверки делятся на три уровня:

* ``ERROR`` — должно быть 0: битая структура, отрицательные/нечисловые значения,
  пустые блоки, дубли ``name+brand+cook``, параметр, которого нет в
  ``nutrient_schema.json``, размеры порций вне разумных границ;
* ``WARN``  — известные проблемы данных, которые нельзя исправить без внешних
  сведений (порции вместо 100 г, масса > 105 г, энергия не сходится с БЖУ,
  значение выше правдоподобной границы схемы, микронутриенты не в единицах
  схемы). С ``--baseline`` результат не должен быть хуже базового файла: так
  ловятся регрессии при правках каталога;
* ``INFO``  — справочно (неполное ядро БЖУ, одинаковые данные при разном
  приготовлении).

Код возврата: 1, если есть ``ERROR``, ``WARN`` хуже базового файла или (с
``--strict``) любой ``WARN``; иначе 0. Единицы и границы параметров берутся из
``nutrient_schema.json`` (``--schema``); заглушка ``0.001`` в проверках диапазона
пропускается. Идентификаторы записей в отчёте — 0-based
номера строк файла (как product id в README).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import merge_catalog as mc
import nutrient_units as nu

BLOCKS = ("nutrients", "vitamins", "minerals", "sugars", "amino_acids", "fatty_acids", "sizes")
CORE = ("energy", "protein", "fat", "carbohydrate")

#: Порог «не может быть на 100 г» для суммы Б+Ж+У и для энергии.
MACRO_SUM_MAX = 110.0
ENERGY_MAX = 950.0
MASS_MAX = 105.0
ENERGY_MISMATCH = 0.5

#: Допуск на округление при проверке верхней границы параметра.
RANGE_TOLERANCE = 1.005

#: Главные минералы: если у записи их >= 2 и все меньше 1 мг, это граммы, не
#: приведённые к единицам схемы (кальций, магний, натрий, фосфор, калий).
MAJOR_MINERALS = ("ca", "mg", "na", "p", "k")
MAJOR_MIN_MG = 1.0

SEVERITY = {
    "bad_structure": "ERROR",
    "bad_value": "ERROR",
    "empty_block": "ERROR",
    "duplicate_key": "ERROR",
    "unknown_parameter": "ERROR",
    "size_out_of_range": "ERROR",
    "per_serving_suspect": "WARN",
    "mass_over_105": "WARN",
    "energy_mismatch": "WARN",
    "out_of_range": "WARN",
    "unit_scale_suspect": "WARN",
    "core_incomplete": "INFO",
    "identical_across_cook": "INFO",
}


def _numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


_DEFAULT_SCHEMA: Optional[dict] = None


def default_schema() -> dict:
    global _DEFAULT_SCHEMA
    if _DEFAULT_SCHEMA is None:
        _DEFAULT_SCHEMA = nu.load_schema()
    return _DEFAULT_SCHEMA


def check_record(record: object, schema: Optional[dict] = None) -> List[str]:
    """Коды проблем одной записи."""
    schema = schema or default_schema()
    if not isinstance(record, dict) or not isinstance(record.get("name"), str) or not record["name"].strip():
        return ["bad_structure"]
    issues = set()
    cook = record.get("cook")
    if cook is not None and not isinstance(cook, (str, list)):
        issues.add("bad_structure")
    alt = record.get("alternative_names")
    if alt is not None and not (isinstance(alt, list) and all(isinstance(a, str) for a in alt)):
        issues.add("bad_structure")

    for block in BLOCKS:
        if block not in record:
            continue
        values = record[block]
        if not isinstance(values, dict):
            issues.add("bad_structure")
            continue
        if not values:
            issues.add("empty_block")
        spec = schema["blocks"].get(block, {})
        for key, value in values.items():
            if not _numeric(value) or not math.isfinite(value) or value < 0:
                issues.add("bad_value")
                continue
            if key not in spec:
                issues.add("unknown_parameter")
            elif value != nu.PLACEHOLDER and value > spec[key]["max"] * RANGE_TOLERANCE:
                issues.add("out_of_range")
        if block == "sizes":
            if any(_numeric(v) and not mc.MIN_SIZE_GRAMS <= v <= mc.MAX_SIZE_GRAMS for v in values.values()):
                issues.add("size_out_of_range")

    n = {k: v for k, v in (record.get("nutrients") or {}).items() if _numeric(v) and math.isfinite(v)}
    macro_sum = sum(n.get(k, 0) for k in ("protein", "fat", "carbohydrate"))
    if (
        macro_sum > MACRO_SUM_MAX
        or n.get("energy", 0) > ENERGY_MAX
        or any(n.get(k, 0) > 100.5 for k in ("protein", "fat", "carbohydrate", "water"))
    ):
        issues.add("per_serving_suspect")
    if sum(n.get(k, 0) for k in ("protein", "fat", "carbohydrate", "water", "ash", "fiber")) > MASS_MAX:
        issues.add("mass_over_105")
    energy = n.get("energy")
    if energy and any(k in n for k in ("protein", "fat", "carbohydrate")):
        calc = 4 * n.get("protein", 0) + 9 * n.get("fat", 0) + 4 * n.get("carbohydrate", 0) + 7 * n.get("alcohol", 0)
        if abs(energy - calc) / energy > ENERGY_MISMATCH:
            issues.add("energy_mismatch")
    minerals = record.get("minerals") or {}
    major = [
        minerals[k] for k in MAJOR_MINERALS
        if _numeric(minerals.get(k)) and minerals[k] not in (0, nu.PLACEHOLDER)
    ]
    if len(major) >= 2 and all(value < MAJOR_MIN_MG for value in major):
        issues.add("unit_scale_suspect")
    if not all(k in n for k in CORE):
        issues.add("core_incomplete")
    return sorted(issues)


def check_catalog(records: Sequence[object], schema: Optional[dict] = None) -> Dict[str, List[int]]:
    """Код проблемы -> список идентификаторов записей."""
    found: Dict[str, List[int]] = defaultdict(list)
    keys: Dict[tuple, List[int]] = defaultdict(list)
    by_dish: Dict[tuple, List[int]] = defaultdict(list)
    for index, record in enumerate(records):
        for code in check_record(record, schema):
            found[code].append(index)
        if isinstance(record, dict) and isinstance(record.get("name"), str):
            keys[mc.group_key(record)].append(index)
            by_dish[(mc.normalize(record["name"]), mc.normalize(record.get("brand") or ""))].append(index)
    for indices in keys.values():
        if len(indices) > 1:
            found["duplicate_key"].extend(indices)
    for indices in by_dish.values():
        for i, a in enumerate(indices):
            for b in indices[i + 1:]:
                ra, rb = records[a], records[b]
                if (
                    ra.get("nutrients")
                    and ra["nutrients"] == rb.get("nutrients")
                    and len(ra["nutrients"]) >= 3
                    and mc.cook_text(ra.get("cook")) != mc.cook_text(rb.get("cook"))
                ):
                    found["identical_across_cook"].extend((a, b))
    return {code: sorted(set(ids)) for code, ids in found.items()}


def load(path: str) -> List[object]:
    records: List[object] = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                records.append(None)  # bad_structure
                print(f"line {number}: invalid JSON", file=sys.stderr)
    return records


def summarize(
    records: Sequence[object],
    found: Dict[str, List[int]],
    baseline: Optional[Dict[str, List[int]]],
) -> Tuple[List[str], bool]:
    lines = [f"{'check':26}{'level':7}{'count':>8}" + (f"{'baseline':>10}" if baseline is not None else "")]
    failed = False
    for code in SEVERITY:
        count = len(found.get(code, []))
        row = f"{code:26}{SEVERITY[code]:7}{count:>8}"
        if baseline is not None:
            base = len(baseline.get(code, []))
            row += f"{base:>10}"
            if SEVERITY[code] == "WARN" and count > base:
                row += "  <- worse than baseline"
                failed = True
        if SEVERITY[code] == "ERROR" and count:
            row += "  <- must be 0"
            failed = True
        lines.append(row)
    lines.append(f"records: {len(records)}")
    return lines, failed


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка качества каталога еды.")
    parser.add_argument("catalog")
    parser.add_argument("--baseline", help="файл для сравнения (WARN не должен стать хуже)")
    parser.add_argument("--report", help="JSON с идентификаторами проблемных записей")
    parser.add_argument("--schema", default=str(nu.SCHEMA_PATH), help="схема единиц (nutrient_schema.json)")
    parser.add_argument("--strict", action="store_true", help="считать ошибкой любой WARN")
    args = parser.parse_args(argv)

    schema = nu.load_schema(Path(args.schema))
    records = load(args.catalog)
    found = check_catalog(records, schema)
    baseline = check_catalog(load(args.baseline), schema) if args.baseline else None
    lines, failed = summarize(records, found, baseline)
    if args.strict and any(found.get(c) for c, s in SEVERITY.items() if s == "WARN"):
        failed = True
    print("\n".join(lines))

    if args.report:
        examples = {
            code: [
                {"id": i, "name": records[i].get("name") if isinstance(records[i], dict) else None}
                for i in ids[:15]
            ]
            for code, ids in found.items()
        }
        payload = {
            "catalog": args.catalog,
            "records": len(records),
            "counts": {code: len(ids) for code, ids in found.items()},
            "examples": examples,
            "ids": found,
        }
        Path(args.report).write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
