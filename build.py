"""Собрать архив облачной функции function.zip: код, таблицы и готовые блюда с индексом (search.CATALOG),
чтобы функция загружала индекс из файла (~0.2 с), а не собирала его из foods.jsonl при запуске (~2 с).
Запуск перед каждым деплоем: .venv/bin/python build.py"""
import pickle
import zipfile
from pathlib import Path

import search

ROOT = Path(__file__).parent
FILES = ['index.py', 'search.py', 'brands.json', 'cooks.json', 'requirements.txt']

with zipfile.ZipFile(ROOT / 'function.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in FILES:
        archive.write(ROOT / name, name)
    archive.writestr(search.CATALOG.name, pickle.dumps(search.build_catalog(search.read_foods()),protocol=pickle.HIGHEST_PROTOCOL))

print(f"function.zip: {(ROOT / 'function.zip').stat().st_size / 2 ** 20:.1f} МБ")
