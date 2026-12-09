"""Единицы измерения нутриентов: приведение записей каталога к схеме.

Схема единиц хранится отдельно от таблицы блюд — в ``nutrient_schema.json``
(для каждого параметра: единица ``g`` / ``mg`` / ``µg`` / ``kcal`` и верхняя
граница правдоподобия). Формат самих записей каталога не меняется: те же блоки
и ключи, числа выражены в единицах схемы на 100 г блюда.

В исходном ``foods.jsonl`` есть две раскладки микронутриентов:

* **G** — всё в граммах на 100 г (0.116 = 116 мг). Калий и фосфор лежат в блоке
  ``vitamins`` под ключами ``k`` и ``p`` (это не витамины K и P!);
* **U** — единицы «как в таблицах USDA»: минералы в мг, витамины A/D/K/B9/B12/
  каротины и селен/йод в мкг, остальные витамины в мг. Здесь калий и фосфор
  уже в ``minerals``, а ``vitamins.k`` — настоящий витамин K.

``convert_record`` определяет раскладку записи, разводит калий/фосфор и витамины
K/P по своим блокам и переводит каждое значение из его исходной единицы в
единицу схемы за один шаг. Значение ``0.001`` в исходной записи — заглушка «нет
данных / ниже разрешения» (в G-раскладке это шаг округления до 1 мг): она не
конвертируется и остаётся ``0.001`` в любой единице. Функция рассчитана на
исходные данные и не идемпотентна: повторный запуск на уже приведённой записи
умножит значения ещё раз.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Dict, Optional, Tuple

import merge_catalog as mc

SCHEMA_PATH = Path(__file__).with_name("nutrient_schema.json")
PLACEHOLDER = 0.001

#: Во сколько десятичных порядков единица мельче грамма.
SHIFT = {"g": 0, "kcal": 0, "mg": 3, "µg": 6}

#: U-раскладка: единица каждого ключа, остальные ключи U-записей — граммы
#: (``s``, ``cl``, ``omega-*``, ``pp``, ``f``, ``h``, ``lutein`` ...).
U_MINERALS = {
    "ca": "mg", "mg": "mg", "na": "mg", "p": "mg", "k": "mg", "fe": "mg",
    "zn": "mg", "mn": "mg", "cu": "mg", "se": "µg", "i": "µg",
}
U_VITAMINS = {
    "a": "µg", "beta_carotene": "µg", "b9": "µg", "b12": "µg", "d": "µg", "k": "µg",
    "b1": "mg", "b2": "mg", "b3": "mg", "b5": "mg", "b6": "mg", "c": "mg",
    "e": "mg", "b4": "mg",
}
#: В U-записях часть микроэлементов бывает в мкг (железо «1502 мг» в хмели-сунели
#: — это 1.5 мг): значение выше предела для мг читается как мкг.
U_TRACE_AS_UG_ABOVE = {"fe": 200.0, "zn": 100.0, "cu": 20.0, "mn": 200.0}
#: В U-записях значения холина меньше порога — это граммы из G-записи-донора.
U_CHOLINE_GRAM_BELOW = 0.1

#: Верхняя граница значения в граммах на 100 г в G-раскладке. Больше — значит,
#: блок витаминов в U-единицах (оливковое масло: e = 14.4 мг, k = 60.2 мкг).
G_VITAMIN_LIMIT = {
    "a": 0.05, "beta_carotene": 0.1, "b1": 0.02, "b2": 0.02, "b3": 0.1, "pp": 0.1,
    "b5": 0.05, "b6": 0.02, "b9": 0.005, "b12": 0.0005, "d": 0.0005, "c": 3.0,
    "e": 0.3, "b4": 3.0, "k": 25.0, "p": 12.0,
}
#: Больше 100 г на 100 г быть не может: такое число в G-записи — миллиграммы
#: (натрий в соли и рассоле).
G_IMPOSSIBLE = 100.0
#: Остаток калия в ``vitamins`` совпадает с ``minerals.k`` с точностью до этого коридора.
DUPLICATE_RATIO = (0.6, 1.6)

#: Холестерин: 1 <= значение < 5 у мозгов/желтков/яиц — граммы, иначе мг.
CHOLESTEROL_MG_MIN = 5.0
CHOLESTEROL_G_NAMES = re.compile(r"мозг|желт|яйц|яичн")

Reading = Tuple[float, str]  # (значение, исходная единица)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_placeholder(value: float) -> bool:
    return value == PLACEHOLDER


def load_schema(path: Path = SCHEMA_PATH) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def to_unit(value: float, source: str, target: str) -> float:
    """Перевод одного значения; заглушка и ноль не меняются."""
    if _is_placeholder(value) or value == 0 or source == target:
        return value
    return round(value * 10 ** (SHIFT[target] - SHIFT[source]), 6)


def _cholesterol_unit(record: dict, value: float) -> str:
    if value < 1:
        return "g"
    if value < CHOLESTEROL_MG_MIN:
        names = " ".join([record["name"], *(record.get("alternative_names") or [])])
        if CHOLESTEROL_G_NAMES.search(mc.normalize(names)):
            return "g"
    return "mg"


def _read_micronutrients(
    minerals: Dict[str, float], vitamins: Dict[str, float], stats: Counter
) -> Tuple[Dict[str, Reading], Dict[str, Reading]]:
    """Раскладка записи -> (минералы, витамины) со своими исходными единицами."""
    numeric_v = {k: x for k, x in vitamins.items() if _is_number(x) and not _is_placeholder(x)}
    u_minerals = "k" in minerals or "p" in minerals
    u_vitamins = u_minerals or any(x > G_VITAMIN_LIMIT.get(k, float("inf")) for k, x in numeric_v.items())
    if minerals:
        stats["layout:U-minerals" if u_minerals else "layout:G-minerals"] += 1
    if vitamins:
        stats["layout:U-vitamins" if u_vitamins else "layout:G-vitamins"] += 1

    new_minerals: Dict[str, Reading] = {}
    for key, value in minerals.items():
        unit = "g"
        if _is_number(value) and not _is_placeholder(value):
            if u_minerals:
                unit = U_MINERALS.get(key, "g")
                if value > U_TRACE_AS_UG_ABOVE.get(key, float("inf")):
                    unit = "µg"
                    stats[f"trace_{key}_above_mg_limit_read_as_ug"] += 1
            elif value > G_IMPOSSIBLE:
                unit = "mg"
                stats["mineral_value_over_100g_read_as_mg"] += 1
        elif u_minerals:
            unit = U_MINERALS.get(key, "g")
        new_minerals[key] = (value, unit)

    new_vitamins: Dict[str, Reading] = {}
    for key, value in vitamins.items():
        if not _is_number(value):
            new_vitamins[key] = (value, "g")
            continue
        if not u_vitamins:
            if key in ("k", "p"):  # G-раскладка: калий / фосфор в граммах
                new_minerals[key] = (value, "g")
                stats[f"moved:vitamins.{key}->minerals.{key}"] += 1
            else:
                new_vitamins[key] = (value, "g")
            continue
        if key == "p":
            # Витамина P в каталоге нет: это фосфор из G-донора
            if "p" not in new_minerals:
                new_minerals["p"] = (value, "g")
                stats["moved:vitamins.p->minerals.p"] += 1
            else:
                stats["dropped:vitamins.p (duplicate of minerals.p)"] += 1
            continue
        if key == "k" and "k" in new_minerals and not _is_placeholder(value):
            potassium, unit = new_minerals["k"]
            potassium_g = to_unit(potassium, unit, "g")
            if potassium_g and DUPLICATE_RATIO[0] <= value / potassium_g <= DUPLICATE_RATIO[1]:
                stats["dropped:vitamins.k (duplicate of minerals.k)"] += 1
                continue
        unit = U_VITAMINS.get(key, "g")
        if key == "b4" and not _is_placeholder(value) and value < U_CHOLINE_GRAM_BELOW:
            unit = "g"
            stats["choline_below_0.1_read_as_g"] += 1
        new_vitamins[key] = (value, unit)
    return new_minerals, new_vitamins


def _target_unit(schema: dict, block: str, key: str, fallback: str) -> str:
    return schema["blocks"][block].get(key, {}).get("unit", fallback)


def convert_record(record: dict, schema: dict, stats: Optional[Counter] = None) -> None:
    """Исходные единицы -> единицы схемы (на месте).

    Калий и фосфор из ``vitamins`` переезжают в ``minerals``; ``vitamins.k`` и
    ``vitamins.p`` остаются только там, где это реальные витамины.
    """
    stats = stats if stats is not None else Counter()

    nutrients = record.get("nutrients")
    if nutrients:
        value = nutrients.get("cholesterol")
        if _is_number(value):
            target = _target_unit(schema, "nutrients", "cholesterol", "mg")
            nutrients["cholesterol"] = to_unit(value, _cholesterol_unit(record, value), target)
        value = nutrients.get("caffeine")
        if _is_number(value):  # кофеин в каталоге всегда в граммах
            nutrients["caffeine"] = to_unit(value, "g", _target_unit(schema, "nutrients", "caffeine", "mg"))

    original_minerals, original_vitamins = record.get("minerals"), record.get("vitamins")
    if not original_minerals and not original_vitamins:
        return
    minerals, vitamins = _read_micronutrients(dict(original_minerals or {}), dict(original_vitamins or {}), stats)

    converted_minerals = {
        key: to_unit(value, unit, _target_unit(schema, "minerals", key, unit)) if _is_number(value) else value
        for key, (value, unit) in minerals.items()
    }
    converted_vitamins = {
        key: to_unit(value, unit, _target_unit(schema, "vitamins", key, unit)) if _is_number(value) else value
        for key, (value, unit) in vitamins.items()
    }
    for block, values in (("minerals", converted_minerals), ("vitamins", converted_vitamins)):
        if values:
            record[block] = values
        else:
            record.pop(block, None)
