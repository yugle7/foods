"""Сборка поиска языка: каталог {язык}/data/catalog.pickle - блюда {язык}/foods.jsonl с индексом и словами названий
(поиск загружает его ~0.2 с, а не собирает ~2 с) - и архив облачной функции {язык}/function.zip: код поиска, правила
языка {язык}/language.py и папка data - таблицы языка и общие (data/*.json). Язык - аргумент: функция работает
только на нем, настраивать ее не нужно. Заодно - стартовый набор приложения {язык}/starter.js (см. save_starter).
Локальные тесты и бенчмарк ищут по тому же каталогу: update_catalog пересобирает его, если блюда или код новее.
Запуск перед каждым деплоем: .venv/bin/python build.py ru|en"""
import json
import pickle
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
if __name__ == '__main__':
    if sys.argv[1:] not in (['ru'], ['en']):
        sys.exit(__doc__.splitlines()[-1])
    sys.path.insert(0, str(ROOT / sys.argv[1]))  # папка языка: из нее search берет language.py и data

import search  # noqa: E402

DIR = search.DATA.parent  # папка языка
LANGUAGE = DIR.name
FOODS = DIR / 'foods.jsonl'
ARCHIVE = DIR / 'function.zip'
STARTER = DIR / 'starter.json'  # стартовый набор приложения: {id: название} блюд каталога
STARTER_JS = DIR / 'starter.js'
CODE = ['index.py', 'search.py', 'requirements.txt']


def read_foods() -> list[dict]:
    with open(FOODS, encoding='utf-8') as file:
        return [json.loads(line) for line in file]


def build_index(foods: list[dict]) -> dict:
    """Индекс блюд {ключ: [(номер блюда, вес ключа у блюда)]}.
    Ключи - как в search.generate_subqueries: варианты названий блюда (compile_names от name и names) и каждое слово
    названия (длинное название находится и по одному редкому слову: «твикс»), с общим способом (search.PREPS)
    каждого этапа cooks и брендом;
    вес - похожесть названий (как в search.name_similarity), если в запросе ровно слова ключа: лишние слова блюда
    снижают ее не так сильно, как пропущенные слова запроса. Бренд без названия - с весом 1."""
    index = defaultdict(list)
    for id, food in enumerate(foods):
        brand = food.get('brand')
        weights = defaultdict(float, {key: 1.0 for key, _ in search.subquery_keys('', None, brand)})
        for text in [food['name'], *food.get('names', [])]:
            tokens = search.tokenize(text)
            words = search.name_words(tokens)
            for name, share in ({word: 1 / len(words) for word in words} | search.compile_names(tokens)).items():
                for cook in food.get('cooks', [None]):
                    for key, _ in search.subquery_keys(name, cook, brand):
                        weights[key] = max(weights[key], search.f_score(share, 1.0))
        for key, weight in weights.items():
            index[key].append((id, weight))
    return index


def build_vocabulary(foods: list[dict]) -> dict:
    """Слова названий каталога (name и names) для исправления опечаток - как записаны (до LANG.normal_tokens:
    «безгютеновые» исправляется на «безглютеновые») и в начальной форме: {первая буква: [слова, начиная с частых]}."""
    counts = Counter()
    for food in foods:
        for text in [food['name'], *food.get('names', [])]:
            for token in search.TOKEN_RE.findall(search.normalize(text)):
                if token.isalpha():
                    counts.update([token, search.LANG.lemma(token)])

    vocabulary = defaultdict(list)
    for word, _ in counts.most_common():
        vocabulary[word[0]].append(word)
    return vocabulary


def build_catalog(foods: list[dict]) -> tuple:
    """Каталог (см. search.load_foods): блюда, их индекс и слова названий. Для всего каталога - ~2 с."""
    return foods, build_index(foods), build_vocabulary(foods)


def save_catalog():
    search.CATALOG.write_bytes(pickle.dumps(build_catalog(read_foods()), protocol=pickle.HIGHEST_PROTOCOL))


def update_catalog():
    """Пересобрать каталог, если его нет или блюда и код, от которого зависит индекс, новее."""
    sources = [FOODS, Path(__file__), ROOT / 'search.py', Path(search.LANG.__file__), search.SHARED / 'preps.json']
    if not search.CATALOG.exists() or search.CATALOG.stat().st_mtime < max(path.stat().st_mtime for path in sources):
        save_catalog()


def save_starter():
    """Стартовый набор приложения {язык}/starter.js: блюда каталога из {язык}/starter.json - записи целиком, как в ответе
    функции, в порядке списка: из них пользователь выбирает без сети."""
    foods = {food['id']: food for food in read_foods()}
    lines = ',\n'.join(json.dumps(foods[int(id)], ensure_ascii=False)
                       for id in json.loads(STARTER.read_text(encoding='utf-8')))
    STARTER_JS.write_text(f'// Стартовый набор блюд приложения: собирает build.py из starter.json - список правится там.\n'
                          f'export default [\n{lines}\n];\n', encoding='utf-8')


def main():
    save_catalog()
    save_starter()
    with zipfile.ZipFile(ARCHIVE, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in CODE:
            archive.write(ROOT / name, name)
        archive.write(search.LANG.__file__, 'language.py')
        for path in [*sorted(search.DATA.glob('*.json')), *sorted(search.SHARED.glob('*.json')), search.CATALOG]:
            archive.write(path, f'data/{path.name}')
    print(f'{ARCHIVE.name}: {ARCHIVE.stat().st_size / 2 ** 20:.1f} МБ')


if __name__ == '__main__':
    main()
