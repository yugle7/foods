"""Склейка дубликатов foods.jsonl и дозаполнение пропусков.

Что делает (по шагам):

0. **Единицы измерения.** До любой склейки каждая запись приводится к
   ``nutrient_schema.json`` (``nutrient_units.convert_record``): на 100 г блюда,
   минералы/витамины в мг или мкг по схеме, холестерин и кофеин в мг, калий и
   фосфор — в ``minerals`` (а не в ``vitamins``), заглушка ``0.001`` сохраняется.
   Строки «на порцию» с известным весом порции (``sizes.middle``) пересчитываются
   на 100 г; остальные остаются и помечаются валидатором. Поле ``cook`` не
   изменяется никогда: записи с разным приготовлением не склеиваются, даже если
   данные в них совпадают.
1. **Группировка дубликатов.**
   * точные дубли: совпадают нормализованные ``name + brand + cook``;
   * перестановки слов и словоформы («сок ананасовый» / «ананасовый сок»):
     совпадает набор лемм имени (числа сохраняются целиком, «3.2» != «2.3»),
     brand и cook — но только если энергия записей согласуется
     (в ``ENERGY_RATIO`` раз или в пределах ``ENERGY_ABS`` ккал). Иначе это,
     скорее всего, разные блюда («апельсин с цедрой» и «цедра апельсина») и
     они остаются раздельными (список — в отчёте, ``unmerged_candidates``).
2. **Склейка группы в одну запись.**
   * ``name`` — самое частое написание, остальные написания уходят в
     ``alternative_names`` (поиск по ним не теряется);
   * если энергия внутри группы расходится (в группу попали разные продукты),
     берётся консенсус — наибольшее подмножество согласованных записей, при
     ничьей — самая правдоподобная запись (``merge_catalog.plausibility_score``);
     вручную проверенные спорные группы задаются в ``dedupe_overrides.json``;
   * блоки ``nutrients`` / ``vitamins+minerals`` / ``amino_acids+fatty_acids+
     sugars`` / ``sizes`` копируются целиком из лучшей записи (шкалы единиц
     внутри блока не смешиваются); недостающие ключи ``nutrients`` и ``sizes``
     добираются медианой по согласованным записям группы.
3. **Дозаполнение.**
   * макросы выводятся по Атуотеру (4/9/4) из энергии и известных макросов;
   * недостающее добирается у «того же блюда» в каталоге (то же имя по
     леммам; макросы должны быть согласованы);
   * значения, найденные в интернете, подключаются из ``web_fill.json``
     (с URL источника и проверкой по Атуотеру) — см. ``--web-fill``;
   * основные витамины и минералы (``micronutrient_fill.MAIN``) добираются из
     справочника USDA (``--usda``) и у самых похожих блюд каталога; что и откуда
     добавлено — в ``micronutrient_fill.json`` (``--micro-log``).

Исходный foods.jsonl не меняется. Запуск:

    python clean_catalog.py --foods foods.jsonl --out foods.clean.jsonl \
        --report clean_report.json
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import merge_catalog as mc
import micronutrient_fill as micro
import nutrient_units as nu
import validate_catalog as vc

#: Энергии согласованы, если отличаются не более чем в столько раз...
ENERGY_RATIO = 1.35
#: ...или не более чем на столько ккал (для почти безкалорийных блюд).
ENERGY_ABS = 20.0
#: Допуск при сравнении макросов, когда энергии нет (доля или граммы).
MACRO_REL = 0.35
MACRO_ABS = 3.0
#: Допустимое расхождение энергии и 4/9/4 для значений из интернета.
WEB_ENERGY_TOLERANCE = 0.20

#: Остаток энергии до этого порога (доля энергии или ккал) считается шумом.
NOISE_REL = 0.10
NOISE_ABS = 5.0

#: Флаги, а не измерения: не участвуют в оценке полноты и не добираются.
FLAG_KEYS = frozenset({"free_salt", "free_sugar"})

#: Порядок ключей в итоговой записи (как в исходном каталоге).
FIELD_ORDER = (
    "name",
    "nutrients",
    "vitamins",
    "minerals",
    "sugars",
    "amino_acids",
    "fatty_acids",
    "sizes",
    "brand",
    "cook",
    "alternative_names",
)

BLOCKS = mc.BLOCKS
TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+", re.UNICODE)

# ---------------------------------------------------------------------------
# Ключи и вспомогательные функции
# ---------------------------------------------------------------------------


def name_key(name: str) -> Tuple[str, ...]:
    """Набор лемм имени без порядка слов; числа («3.2») сохраняются целиком."""
    tokens = []
    for token in TOKEN.findall(mc.normalize(name)):
        if token[0].isdigit():
            tokens.append(token.replace(",", "."))
        elif token not in mc.DISH_STOPWORDS:
            tokens.append(mc.lemmatize(token))
    return tuple(sorted(tokens))


def nums(record: dict, field: str) -> dict:
    """Числовые значения блока в исходном виде (int остаётся int)."""
    value = record.get(field)
    if not isinstance(value, dict):
        return {}
    return {
        key: number
        for key, number in value.items()
        if isinstance(number, (int, float))
        and not isinstance(number, bool)
        and math.isfinite(number)
    }


def sizes_of(record: dict) -> dict:
    return {
        key: value
        for key, value in nums(record, "sizes").items()
        if mc.MIN_SIZE_GRAMS <= value <= mc.MAX_SIZE_GRAMS
    }


def energy_of(record: dict) -> Optional[float]:
    value = nums(record, "nutrients").get("energy")
    return value if value is not None and value >= 0 else None


def energies_close(a: float, b: float) -> bool:
    if abs(a - b) <= ENERGY_ABS:
        return True
    low, high = sorted((a, b))
    return low > 0 and high / low <= ENERGY_RATIO


def macros_close(first: dict, second: dict) -> bool:
    """Согласованы ли две записи по энергии (или, без неё, по макросам)."""
    e1, e2 = energy_of(first), energy_of(second)
    if e1 is not None and e2 is not None:
        return energies_close(e1, e2)
    left, right = nums(first, "nutrients"), nums(second, "nutrients")
    compared = 0
    for key in ("protein", "fat", "carbohydrate"):
        if key in left and key in right:
            compared += 1
            a, b = left[key], right[key]
            if abs(a - b) > MACRO_ABS and abs(a - b) / max(abs(a), abs(b)) > MACRO_REL:
                return False
    return True  # нечем опровергнуть


def scoring_view(record: dict) -> dict:
    """Копия записи без флагов (free_salt и т.п.) для оценки полноты."""
    view = dict(record)
    nutrients = {k: v for k, v in nums(record, "nutrients").items() if k not in FLAG_KEYS}
    if nutrients:
        view["nutrients"] = nutrients
    else:
        view.pop("nutrients", None)
    return view


def plausibility(record: dict) -> float:
    return mc.plausibility_score(scoring_view(record))


def cook_value(members: Sequence[dict]):
    for member in members:
        if member.get("cook"):
            return member["cook"]
    return None


def brand_value(members: Sequence[dict]) -> Optional[str]:
    for member in members:
        if member.get("brand"):
            return member["brand"]
    return None


# ---------------------------------------------------------------------------
# Группировка
# ---------------------------------------------------------------------------


def build_clusters(records: Sequence[dict]) -> Tuple[List[List[int]], List[dict]]:
    """Вернуть кластеры дубликатов (списки индексов) и несклеенные кандидаты."""
    exact: Dict[tuple, List[int]] = {}
    for index, record in enumerate(records):
        exact.setdefault(mc.group_key(record), []).append(index)

    buckets: Dict[tuple, List[tuple]] = defaultdict(list)
    for key, indices in exact.items():
        lemma = name_key(records[indices[0]]["name"])
        buckets[(lemma or key[0], key[1], key[2])].append(key)

    def group_energy(indices: Sequence[int]) -> Optional[float]:
        values = [e for e in (energy_of(records[i]) for i in indices) if e is not None]
        return statistics.median(values) if values else None

    def compatible(first: Sequence[int], second: Sequence[int]) -> bool:
        e1, e2 = group_energy(first), group_energy(second)
        if e1 is not None and e2 is not None:
            return energies_close(e1, e2)
        return macros_close(records[first[0]], records[second[0]])

    cluster_of: Dict[tuple, int] = {}
    clusters: List[List[tuple]] = []
    candidates: List[dict] = []
    for bucket in buckets.values():
        local: List[List[tuple]] = []
        for key in bucket:
            for cluster in local:
                if all(compatible(exact[key], exact[other]) for other in cluster):
                    cluster.append(key)
                    break
            else:
                local.append([key])
        if len(local) > 1:
            candidates.append(
                {
                    "names": [records[exact[c[0]][0]]["name"] for c in local],
                    "brand": bucket[0][1] or None,
                    "cook": bucket[0][2] or None,
                    "energy": [group_energy(exact[c[0]]) for c in local],
                    "lines": [exact[c[0]] for c in local],
                }
            )
        for cluster in local:
            for key in cluster:
                cluster_of[key] = len(clusters)
            clusters.append(cluster)

    # порядок каталога: по первой записи кластера
    ordered = sorted(
        clusters, key=lambda cluster: min(exact[key][0] for key in cluster)
    )
    result = [sorted(i for key in cluster for i in exact[key]) for cluster in ordered]
    return result, candidates


# ---------------------------------------------------------------------------
# Склейка кластера
# ---------------------------------------------------------------------------


def consensus(members: Sequence[dict]) -> Tuple[List[dict], bool]:
    """Согласованное по энергии подмножество группы и флаг «был конфликт»."""
    with_energy = [m for m in members if energy_of(m) is not None]
    if len(with_energy) < 2:
        return list(members), False

    def support(pivot: dict) -> int:
        return sum(
            1 for other in with_energy if energies_close(energy_of(pivot), energy_of(other))
        )

    best = max(
        enumerate(with_energy),
        key=lambda item: (support(item[1]), plausibility(item[1]), -item[0]),
    )[1]
    kept = [
        m
        for m in members
        if energy_of(m) is None or energies_close(energy_of(best), energy_of(m))
    ]
    return kept, len(kept) < len(members)


def pick_block_donor(members: Sequence[dict], fields: Sequence[str]) -> Optional[dict]:
    views = [scoring_view(m) for m in members]
    donor_view = mc.choose_block_donor(views, fields)
    if donor_view is None:
        return None
    return members[next(i for i, v in enumerate(views) if v is donor_view)]


def pick_field_donor(members: Sequence[dict], field: str) -> Optional[dict]:
    views = [scoring_view(m) for m in members]
    donor_view = mc.choose_donor(views, field)
    if donor_view is None:
        return None
    return members[next(i for i, v in enumerate(views) if v is donor_view)]


def merge_cluster(
    members: Sequence[dict], forced: Optional[dict] = None
) -> Tuple[dict, dict]:
    """Склеить записи одного блюда. ``forced`` — вручную выбранная запись."""
    names = Counter(mc.normalize(m["name"]) for m in members)
    canonical_norm = max(names, key=lambda n: (names[n], -[mc.normalize(m["name"]) for m in members].index(n)))
    canonical = next(m["name"] for m in members if mc.normalize(m["name"]) == canonical_norm)

    merged: dict = {"name": canonical}
    brand = brand_value(members)
    if brand:
        merged["brand"] = brand
    cook = cook_value(members)
    if cook:
        merged["cook"] = cook

    aliases: List[str] = []
    seen = {canonical_norm}
    for member in members:
        for alias in [member["name"], *(member.get("alternative_names") or [])]:
            key = mc.normalize(alias)
            if key and key not in seen:
                seen.add(key)
                aliases.append(alias)
    if aliases:
        merged["alternative_names"] = aliases

    if forced is not None:
        kept, conflict = [forced], True
    else:
        kept, conflict = consensus(members)

    for fields in BLOCKS:
        donor = pick_block_donor(kept, fields)
        if donor is None:
            continue
        for field in fields:
            source = donor
            values = sizes_of(source) if field == "sizes" else nums(source, field)
            if not values:
                source = pick_field_donor(kept, field)
                if source is None:
                    continue
                values = sizes_of(source) if field == "sizes" else nums(source, field)
            if values:
                merged[field] = dict(values)

    # недостающие ключи nutrients / sizes — медианой по согласованным записям
    if merged.get("nutrients"):
        extra: Dict[str, List[float]] = defaultdict(list)
        for member in kept:
            for key, value in nums(member, "nutrients").items():
                if key not in merged["nutrients"] and key not in FLAG_KEYS:
                    extra[key].append(value)
        for key, values in extra.items():
            merged["nutrients"][key] = round(float(statistics.median(values)), 4)
    if merged.get("sizes"):
        extra = defaultdict(list)
        for member in kept:
            for key, value in sizes_of(member).items():
                if key not in merged["sizes"]:
                    extra[key].append(value)
        for key, values in extra.items():
            merged["sizes"][key] = round(float(statistics.median(values)), 2)

    info = {
        "records": len(members),
        "conflict": conflict,
        "energies": [energy_of(m) for m in members],
        "chosen_energy": (merged.get("nutrients") or {}).get("energy"),
    }
    return merged, info


# ---------------------------------------------------------------------------
# Дозаполнение
# ---------------------------------------------------------------------------

MACROS = ("protein", "fat", "carbohydrate")
CORE = ("energy", *MACROS)
EXTRA_KEYS = ("fiber", "sugar", "water", "ash", "starch")
REFERENCE_BLOCKS = ("vitamins", "minerals", "amino_acids", "fatty_acids", "sugars", "sizes")


#: Компоненты, чья сумма на 100 г не может заметно превышать 100 г.
MASS_KEYS = ("protein", "fat", "carbohydrate", "water", "ash", "fiber")
MASS_LIMIT = 105.0


#: Состав на 100 г не может быть больше 100 г (вода 157 г в фаршах — ошибка исходных данных).
COMPOSITION_KEYS = ("water", "ash", "fiber", "sugar", "starch", "alcohol")
COMPOSITION_MAX = 100.5


def drop_impossible_composition(record: dict, stats: Counter) -> None:
    nutrients = record.get("nutrients")
    for key in COMPOSITION_KEYS:
        if nutrients and nutrients.get(key, 0) > COMPOSITION_MAX:
            del nutrients[key]
            stats[f"impossible_over_100g_dropped:{key}"] += 1


#: Блоки, значения которых заданы на 100 г блюда.
PER_100G_BLOCKS = ("nutrients", "vitamins", "minerals", "sugars", "amino_acids", "fatty_acids")
#: Вес порции, по которому можно пересчитать строку «на порцию» в «на 100 г».
SERVING_WEIGHT_KEY = "middle"
SERVING_WEIGHT_RANGE = (100.0, 1500.0)


def looks_per_serving(nutrients: dict) -> bool:
    """Значения не могут быть на 100 г: БЖУ > 110 г, энергия > 950 ккал, компонент > 100 г."""
    macro_sum = sum(nutrients.get(key, 0) for key in ("protein", "fat", "carbohydrate"))
    return (
        macro_sum > vc.MACRO_SUM_MAX
        or nutrients.get("energy", 0) > vc.ENERGY_MAX
        or any(nutrients.get(key, 0) > 100.5 for key in ("protein", "fat", "carbohydrate", "water"))
    )


def _scaled(values: dict, factor: float) -> dict:
    return {
        key: value if (key in FLAG_KEYS or value in (0, nu.PLACEHOLDER) or not isinstance(value, (int, float)))
        else round(value * factor, 4)
        for key, value in values.items()
    }


def rescale_per_serving(record: dict, stats: Counter, log: List[dict]) -> None:
    """Строки «на порцию» с известным весом порции (sizes.middle) -> на 100 г.

    Пересчёт принимается, только если результат правдоподобен на 100 г и сходится
    по энергии с БЖУ; иначе запись не трогается (строка остаётся помеченной валидатором).
    """
    nutrients = record.get("nutrients")
    weight = (record.get("sizes") or {}).get(SERVING_WEIGHT_KEY)
    if not nutrients or not isinstance(weight, (int, float)) or not looks_per_serving(nutrients):
        return
    if not SERVING_WEIGHT_RANGE[0] <= weight <= SERVING_WEIGHT_RANGE[1]:
        return
    factor = 100.0 / weight
    candidate = _scaled(nutrients, factor)
    error = energy_error(candidate)
    if looks_per_serving(candidate) or (error is not None and error > WEB_ENERGY_TOLERANCE):
        stats["per_serving_rescale_rejected"] += 1
        return
    for block in PER_100G_BLOCKS:
        if record.get(block):
            record[block] = _scaled(record[block], factor)
    stats["per_serving_rescaled_to_100g"] += 1
    log.append({"name": record["name"], "brand": record.get("brand"), "serving_g": weight, "factor": round(factor, 4)})


def mass_total(nutrients: dict) -> float:
    return sum(nutrients.get(key, 0) for key in MASS_KEYS)


def derive(record: dict, stats: Counter) -> None:
    """Атуотер: энергия из макросов, макрос из энергии, нулевой остаток."""
    nutrients = record.get("nutrients")
    if not nutrients:
        return
    if not any(key in nutrients for key in ("energy", *MACROS)):
        # вода, соль, минералка: состав есть, энергии и макросов нет по сути
        water, ash = nutrients.get("water"), nutrients.get("ash")
        if (isinstance(water, (int, float)) and water >= 95) or (
            isinstance(ash, (int, float)) and ash >= 95
        ):
            for key in ("energy", *MACROS):
                nutrients[key] = 0.0
            stats["zero_energy_water_or_salt"] += 1
            return

    # Один пропущенный макрос: остаток энергии в пределах шума (округление,
    # частные коэффициенты Атуотера) — это ноль, а не «1.5 г углеводов в говядине».
    energy = nutrients.get("energy")
    missing = [key for key in MACROS if key not in nutrients]
    if isinstance(energy, (int, float)) and len(missing) == 1:
        residual = (
            energy
            - mc.ALCOHOL_FACTOR * nutrients.get("alcohol", 0)
            - sum(mc.MACRO_FACTORS[k] * nutrients[k] for k in MACROS if k in nutrients)
        )
        if residual <= max(NOISE_REL * energy, NOISE_ABS):
            nutrients[missing[0]] = 0.0
            stats["zeroed_macros"] += 1
    mc._fill_derived_nutrients(nutrients, stats)


def fill_from_siblings(records: List[dict], stats: Counter) -> None:
    """Добрать пропуски у того же блюда (имя по леммам), только согласованное."""
    by_name: Dict[tuple, List[int]] = defaultdict(list)
    for index, record in enumerate(records):
        by_name[name_key(record["name"])].append(index)

    def same_cook(a: dict, b: dict) -> bool:
        return mc.cook_key(a) == mc.cook_key(b)

    for index, record in enumerate(records):
        siblings = [i for i in by_name[name_key(record["name"])] if i != index]
        if not siblings:
            continue

        # 1. целиком nutrients у записи без данных — только то же приготовление
        if not record.get("nutrients"):
            pool = [
                i for i in siblings
                if records[i].get("nutrients") and same_cook(record, records[i])
            ]
            if pool:
                donor = max(pool, key=lambda i: (len(nums(records[i], "nutrients")), -i))
                record["nutrients"] = dict(nums(records[donor], "nutrients"))
                stats["nutrients_block_from_sibling"] += 1

        nutrients = record.get("nutrients")
        if nutrients:
            compatible = [i for i in siblings if records[i].get("nutrients") and macros_close(record, records[i])]
            # 2. недостающие ядро и добавочные ключи; сначала то же приготовление
            for key in (*CORE, *EXTRA_KEYS):
                if key in nutrients:
                    continue
                pool = [i for i in compatible if key in nums(records[i], "nutrients")]
                preferred = [i for i in pool if same_cook(record, records[i])]
                pool = preferred or pool
                if not pool:
                    continue
                values = [nums(records[i], "nutrients")[key] for i in pool]
                value = round(float(statistics.median(values)), 4)
                # ключи из разных записей могут не сходиться по массе (73 г воды
                # от одной записи + 20 г жира от другой): такой добор отбрасываем
                if key in MASS_KEYS and mass_total(nutrients) + value > MASS_LIMIT:
                    stats["sibling_nutrient_rejected_mass"] += 1
                    continue
                nutrients[key] = value
                stats[f"sibling_nutrient:{key}"] += 1
            derive(record, stats)

        # 3. справочные блоки
        for field in REFERENCE_BLOCKS:
            if record.get(field):
                continue
            pool = [i for i in siblings if records[i].get(field)]
            if field != "sizes":
                if nutrients:
                    pool = [
                        i for i in pool
                        if macros_close(record, records[i])
                    ]
                else:
                    pool = [i for i in pool if same_cook(record, records[i])]
            preferred = [i for i in pool if same_cook(record, records[i])]
            pool = preferred or pool
            if not pool:
                continue
            donor = max(
                pool,
                key=lambda i: (len(sizes_of(records[i]) if field == "sizes" else nums(records[i], field)), -i),
            )
            values = sizes_of(records[donor]) if field == "sizes" else nums(records[donor], field)
            if values:
                record[field] = dict(values)
                record.setdefault("_filled", []).append(field)
                stats[f"sibling_block:{field}"] += 1


#: Крепкий алкоголь: белков, жиров и углеводов нет (кроме сладких коктейлей —
#: там заполняются только отсутствующие значения).
SPIRITS = frozenset("водка джин ром виски коньяк бренди бурбон спирт текила".split())
#: Категории, где жира нет, а белок мал: берём медиану по той же категории.
LOW_PROTEIN_CATEGORIES = {
    "пиво": (frozenset("пиво хейнекен ловенбрау сибирский золотой".split()), 0.3),
    "вино и ликёры": (
        frozenset("вино вермут ликер глинтвейн пунш шнапс настойка абсент".split()),
        0.0,
    ),
    "уксус": (frozenset({"уксус"}), 0.0),
    "энергетики": (frozenset({"энергетический"}), 0.0),
    "подсластители": (frozenset({"сахарозаменитель", "стевия"}), 0.0),
}
MIN_CATEGORY_POOL = 3


def _macros_fit_energy(nutrients: dict) -> bool:
    energy = nutrients.get("energy")
    if energy is None:
        return True
    calc = sum(
        factor * nutrients.get(key, 0) for key, factor in mc.MACRO_FACTORS.items()
    )
    return calc <= energy * 1.15 + 5


def fill_by_category(records: List[dict], stats: Counter) -> None:
    """Белок/жир напитков и подобного: нули или медиана по категории."""
    # леммы + исходные слова: pymorphy путает часть названий (например «джин»)
    lemmas = [
        set(name_key(record["name"])) | set(TOKEN.findall(mc.normalize(record["name"])))
        for record in records
    ]

    pools: Dict[str, List[int]] = {}
    for category, (heads, _) in LOW_PROTEIN_CATEGORIES.items():
        pools[category] = [
            i
            for i, record in enumerate(records)
            if lemmas[i] & heads
            and "protein" in nums(record, "nutrients")
            and "fat" in nums(record, "nutrients")
        ]

    for index, record in enumerate(records):
        nutrients = record.get("nutrients")
        if not nutrients or "energy" not in nutrients:
            continue
        missing = [key for key in MACROS if key not in nutrients]
        if not missing:
            continue
        proposal: Dict[str, float] = {}
        reason = None

        if nutrients.get("fat", 0) >= 99:  # чистые масла
            proposal = {key: 0.0 for key in missing if key != "fat"}
            reason = "pure_fat"
        elif lemmas[index] & SPIRITS:
            proposal = {key: 0.0 for key in missing}
            reason = "spirits"
        else:
            for category, (heads, default_protein) in LOW_PROTEIN_CATEGORIES.items():
                if not lemmas[index] & heads:
                    continue
                pool = [
                    i for i in pools[category]
                    if i != index and macros_close(record, records[i])
                ]
                values = [nums(records[i], "nutrients")["protein"] for i in pool]
                protein = (
                    round(float(statistics.median(values)), 2)
                    if len(values) >= MIN_CATEGORY_POOL
                    else default_protein
                )
                proposal = {"fat": 0.0, "protein": protein}
                if category == "уксус":
                    # энергия уксуса — от кислоты, а не от углеводов
                    proposal["carbohydrate"] = 0.3
                proposal = {key: v for key, v in proposal.items() if key in missing}
                reason = f"category:{category}"
                break
        if not proposal:
            continue
        candidate = {**nutrients, **proposal}
        if not _macros_fit_energy(candidate):
            stats["category_fill_rejected_by_energy"] += 1
            continue
        nutrients.update(proposal)
        stats[f"category_fill:{reason}"] += 1


def drop_inconsistent_filled(records: Sequence[dict], stats: Counter) -> None:
    """Убрать только что добавленные блоки, противоречащие макросам записи."""
    for record in records:
        for field in record.pop("_filled", []):
            if field in ("sugars", "fatty_acids", "amino_acids") and not mc._block_consistent_with_nutrients(record, field):
                record.pop(field, None)
                stats["dropped_inconsistent_filled_block"] += 1


# ---------------------------------------------------------------------------
# Значения из интернета
# ---------------------------------------------------------------------------


def energy_error(nutrients: dict) -> Optional[float]:
    energy = nutrients.get("energy")
    if not energy or not any(key in nutrients for key in MACROS):
        return None  # проверять нечем
    calc = (
        4 * nutrients.get("protein", 0)
        + 9 * nutrients.get("fat", 0)
        + 4 * nutrients.get("carbohydrate", 0)
        + 7 * nutrients.get("alcohol", 0)
    )
    return abs(energy - calc) / energy


def apply_web_fill(records: List[dict], web_fill: dict, stats: Counter) -> List[dict]:
    """Подставить найденные в интернете значения только в пустые места."""
    by_key: Dict[str, int] = {}
    for index, record in enumerate(records):
        key = "|".join(mc.group_key(record))
        by_key.setdefault(key, index)
    log = []
    for key, entry in web_fill.items():
        index = by_key.get(key)
        if index is None:
            stats["web_fill_unknown_key"] += 1
            log.append({"key": key, "status": "unknown_key"})
            continue
        record = records[index]
        nutrients = record.setdefault("nutrients", {})
        added = {}
        for nutrient, value in entry["nutrients"].items():
            if nutrient not in nutrients:
                nutrients[nutrient] = value
                added[nutrient] = value
        derive(record, stats)
        error = energy_error(nutrients)
        status = "ok" if error is None or error <= WEB_ENERGY_TOLERANCE else "energy_mismatch"
        stats[f"web_fill_{status}"] += 1
        log.append(
            {
                "key": key,
                "status": status,
                "added": added,
                "energy_error": None if error is None else round(error, 3),
                "source": entry.get("source"),
            }
        )
    return log


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------


def ordered(record: dict) -> dict:
    result = {key: record[key] for key in FIELD_ORDER if key in record}
    for key, value in record.items():
        if key not in result and not key.startswith("_"):
            result[key] = value
    return result


def load(path: str) -> List[dict]:
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def missing_core_summary(records: Sequence[dict]) -> Dict[str, int]:
    summary = Counter()
    for record in records:
        nutrients = nums(record, "nutrients")
        if not nutrients:
            summary["no_nutrients_at_all"] += 1
        for key in CORE:
            if nutrients and key not in nutrients:
                summary[f"missing_{key}"] += 1
    return dict(summary)


def clean_catalog(
    records: Sequence[dict],
    overrides: Optional[Dict[str, int]] = None,
    web_fill: Optional[dict] = None,
    schema: Optional[dict] = None,
    usda_foods: Optional[Sequence[dict]] = None,
) -> Tuple[List[dict], dict]:
    overrides = overrides or {}
    stats: Counter = Counter()

    # Единицы приводятся до слияния: доноры блоков тогда всегда в одних единицах.
    # Индексы записей (для overrides и отчёта) не меняются.
    schema = schema or nu.load_schema()
    unit_stats: Counter = Counter()
    records = [copy.deepcopy(record) for record in records]
    for record in records:
        nu.convert_record(record, schema, unit_stats)

    clusters, candidates = build_clusters(records)
    merged: List[dict] = []
    conflicts: List[dict] = []
    sizes = Counter()
    for indices in clusters:
        members = [records[i] for i in indices]
        key = "|".join(mc.group_key(members[0]))
        forced = records[overrides[key]] if key in overrides else None
        record, info = merge_cluster(members, forced)
        merged.append(record)
        sizes[len(members)] += 1
        if info["conflict"]:
            conflicts.append(
                {
                    "key": key,
                    "lines": indices,
                    "energies": info["energies"],
                    "chosen_energy": info["chosen_energy"],
                    "forced": forced is not None,
                }
            )

    rescaled: List[dict] = []
    for record in merged:
        rescale_per_serving(record, stats, rescaled)
    for record in merged:
        drop_impossible_composition(record, stats)

    # «энергия = 0.001» — заглушка «нет данных»: остальные 0.001 тоже заглушки
    for record in merged:
        nutrients = record.get("nutrients")
        if nutrients and nutrients.get("energy") == 0.001:
            for key in [k for k, v in nutrients.items() if v == 0.001]:
                del nutrients[key]
            stats["placeholder_nutrients_removed"] += 1

    before = missing_core_summary(merged)
    for record in merged:
        derive(record, stats)
    fill_from_siblings(merged, stats)
    fill_by_category(merged, stats)
    drop_inconsistent_filled(merged, stats)
    web_log = apply_web_fill(merged, web_fill or {}, stats)
    for record in merged:
        derive(record, stats)

    micro_stats: Counter = Counter()
    micro_before = micro.coverage(merged)
    micro_log = micro.fill_micronutrients(merged, usda_foods, micro_stats)

    out = [ordered(record) for record in merged]
    report = {
        "input_records": len(records),
        "output_records": len(out),
        "records_removed": len(records) - len(out),
        "merged_clusters": sum(c for s, c in sizes.items() if s > 1),
        "cluster_size_histogram": {str(s): c for s, c in sorted(sizes.items())},
        "missing_core_before_fill": before,
        "missing_core_after_fill": missing_core_summary(out),
        "fill_stats": dict(sorted(stats.items())),
        "unit_conversion": dict(sorted(unit_stats.items())),
        "per_serving_rescaled": rescaled,
        "conflicts": conflicts,
        "unmerged_candidates": candidates,
        "web_fill": web_log,
        "micronutrient_fill": {
            "stats": dict(sorted(micro_stats.items())),
            "coverage_before": micro_before,
            "coverage_after": micro.coverage(out),
        },
        "micronutrient_log": micro_log,
    }
    return out, report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Склейка дублей и дозаполнение foods.jsonl")
    parser.add_argument("--foods", default="foods.jsonl")
    parser.add_argument("--out", default="foods.clean.jsonl")
    parser.add_argument("--report", default="clean_report.json")
    parser.add_argument("--overrides", default="dedupe_overrides.json")
    parser.add_argument("--web-fill", default="web_fill.json")
    parser.add_argument(
        "--usda",
        default="usda_sr_reference.json",
        help="справочник USDA (build_usda_reference.py); если файла нет — только доноры каталога",
    )
    parser.add_argument("--micro-log", default="micronutrient_fill.json")
    args = parser.parse_args(argv)

    records = load(args.foods)
    overrides = (
        json.loads(Path(args.overrides).read_text(encoding="utf-8"))
        if Path(args.overrides).exists()
        else {}
    )
    web_fill = (
        json.loads(Path(args.web_fill).read_text(encoding="utf-8"))
        if Path(args.web_fill).exists()
        else {}
    )
    usda_foods = (
        json.loads(Path(args.usda).read_text(encoding="utf-8"))["foods"]
        if Path(args.usda).exists()
        else None
    )
    out, report = clean_catalog(records, overrides, web_fill, usda_foods=usda_foods)
    micro_log = report.pop("micronutrient_log")
    Path(args.micro_log).write_text(
        "[\n" + ",\n".join(json.dumps(e, ensure_ascii=False) for e in micro_log) + "\n]\n",
        encoding="utf-8",
    )
    with open(args.out, "w", encoding="utf-8") as handle:
        for record in out:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    Path(args.report).write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(
        f"{report['input_records']} -> {report['output_records']} records "
        f"(removed {report['records_removed']}), conflicts: {len(report['conflicts'])}, "
        f"unmerged candidates: {len(report['unmerged_candidates'])}"
    )
    print("missing before:", report["missing_core_before_fill"])
    print("missing after: ", report["missing_core_after_fill"])
    micro_report = report["micronutrient_fill"]
    print("micronutrients:", micro_report["stats"])
    print("  before:", micro_report["coverage_before"])
    print("  after: ", micro_report["coverage_after"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
