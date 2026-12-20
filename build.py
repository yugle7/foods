"""Собрать архив облачной функции {язык}/function.zip: код, правила и таблицы языка и готовые блюда с индексом
(search.CATALOG), чтобы функция загружала индекс из файла (~0.2 с), а не собирала его при запуске (~2 с).
У функции в облаке должна быть переменная окружения LANGUAGE с тем же языком.
Запуск перед каждым деплоем: .venv/bin/python build.py ru|en"""
import os
import pickle
import sys
import zipfile

if len(sys.argv) != 2 or sys.argv[1] not in ('ru', 'en'):
    sys.exit(__doc__.splitlines()[-1])
os.environ['LANGUAGE'] = sys.argv[1]  # язык выбирается при импорте search

import search  # noqa: E402

LANGUAGE = search.LANGUAGE
FILES = ['index.py', 'search.py', 'requirements.txt', f'{LANGUAGE}/__init__.py',
         *(f'{LANGUAGE}/{table}.json' for table in ('brands', 'cooks', 'equipment', 'units', 'colloquial'))]
ARCHIVE = search.DIR / 'function.zip'

catalog = search.build_catalog(search.read_foods())
with zipfile.ZipFile(ARCHIVE, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in FILES:
        archive.write(search.ROOT / name, name)
    archive.writestr(f'{LANGUAGE}/{search.CATALOG.name}', pickle.dumps(catalog, protocol=pickle.HIGHEST_PROTOCOL))

print(f'{ARCHIVE.name}: {ARCHIVE.stat().st_size / 2 ** 20:.1f} МБ')
