"""Справочник USDA FoodData Central (SR Legacy) в единицах ``nutrient_schema.json``.

SR Legacy — общедоступная (public domain) база USDA: 7 793 продукта, значения на
100 г. Скрипт скачивает архив (если его нет), берёт из него только нужные для
дозаполнения нутриенты, минералы и витамины и пишет компактный JSON, который
использует ``micronutrient_fill.py``. Единицы USDA уже совпадают со схемой
(минералы — мг, селен — мкг; витамины A/B9/B12/D/K — мкг, остальные — мг).

    python build_usda_reference.py --out usda_sr_reference.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.request
import zipfile
from collections import defaultdict
from typing import Dict, Optional, Sequence

URL = "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip"

#: nutrient_nbr USDA -> (блок каталога, ключ каталога, единица USDA, единица схемы)
NUTRIENTS = {
    "208": ("nutrients", "energy", "KCAL", "kcal"),
    "203": ("nutrients", "protein", "G", "g"),
    "204": ("nutrients", "fat", "G", "g"),
    "205": ("nutrients", "carbohydrate", "G", "g"),
    "255": ("nutrients", "water", "G", "g"),
    "291": ("nutrients", "fiber", "G", "g"),
    "301": ("minerals", "ca", "MG", "mg"),
    "303": ("minerals", "fe", "MG", "mg"),
    "304": ("minerals", "mg", "MG", "mg"),
    "305": ("minerals", "p", "MG", "mg"),
    "306": ("minerals", "k", "MG", "mg"),
    "307": ("minerals", "na", "MG", "mg"),
    "309": ("minerals", "zn", "MG", "mg"),
    "312": ("minerals", "cu", "MG", "mg"),
    "315": ("minerals", "mn", "MG", "mg"),
    "317": ("minerals", "se", "UG", "µg"),
    "320": ("vitamins", "a", "UG", "µg"),
    "323": ("vitamins", "e", "MG", "mg"),
    "328": ("vitamins", "d", "UG", "µg"),
    "401": ("vitamins", "c", "MG", "mg"),
    "404": ("vitamins", "b1", "MG", "mg"),
    "405": ("vitamins", "b2", "MG", "mg"),
    "406": ("vitamins", "pp", "MG", "mg"),
    "410": ("vitamins", "b5", "MG", "mg"),
    "415": ("vitamins", "b6", "MG", "mg"),
    "417": ("vitamins", "b9", "UG", "µg"),
    "418": ("vitamins", "b12", "UG", "µg"),
    "430": ("vitamins", "k", "UG", "µg"),  # витамин K (филлохинон), НЕ калий
}


def read_zip(path: Optional[str]) -> zipfile.ZipFile:
    if path:
        return zipfile.ZipFile(path)
    with urllib.request.urlopen(URL, timeout=120) as response:
        return zipfile.ZipFile(io.BytesIO(response.read()))


def table(archive: zipfile.ZipFile, name: str):
    member = next(n for n in archive.namelist() if n.endswith("/" + name) or n == name)
    with archive.open(member) as handle:
        yield from csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8"))


def build(archive: zipfile.ZipFile) -> dict:
    wanted: Dict[str, tuple] = {}
    for row in table(archive, "nutrient.csv"):
        spec = NUTRIENTS.get(row["nutrient_nbr"])
        if spec:
            if row["unit_name"] != spec[2]:
                raise ValueError(f"unexpected unit for {row['name']}: {row['unit_name']}")
            wanted[row["id"]] = spec
    categories = {r["id"]: r["description"] for r in table(archive, "food_category.csv")}
    foods = {
        r["fdc_id"]: {"id": int(r["fdc_id"]), "name": r["description"],
                      "category": categories.get(r["food_category_id"], "")}
        for r in table(archive, "food.csv")
    }
    values: Dict[str, dict] = defaultdict(lambda: defaultdict(dict))
    for row in table(archive, "food_nutrient.csv"):
        spec = wanted.get(row["nutrient_id"])
        if spec and row["amount"] != "" and row["fdc_id"] in foods:
            values[row["fdc_id"]][spec[0]][spec[1]] = float(row["amount"])
    result = []
    for fdc_id, blocks in values.items():
        entry = dict(foods[fdc_id])
        for block in ("nutrients", "vitamins", "minerals"):
            if blocks.get(block):
                entry[block] = dict(blocks[block])
        result.append(entry)
    result.sort(key=lambda e: e["id"])
    return {
        "source": "USDA FoodData Central, SR Legacy (April 2018)",
        "url": URL,
        "license": "public domain (USDA)",
        "basis": "per 100 g, nutrient_schema.json units",
        "foods": result,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zip", help="локальный архив SR Legacy (иначе скачивается)")
    parser.add_argument("--out", default="usda_sr_reference.json")
    args = parser.parse_args(argv)
    data = build(read_zip(args.zip))
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(data['foods'])} foods -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
