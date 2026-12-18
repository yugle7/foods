"""Бенчмарк качества поиска (search.search) на языке сборки (переменная окружения LANGUAGE, см. search.py).

Наборы запросов:
- manual: {язык}/benchmark.jsonl - запросы, как их пишут пользователи, и правило, какое блюдо - правильный ответ:
  регулярные выражения для name, brand (целиком) и cook (ищется в name, этапах cooks и equipment); ok - несколько
  правил на выбор;
- synthetic: из коротких названий каталога - название, альтернативное название (names), опечатка, обратный порядок
  слов, + бренд, + способ приготовления, + оборудование (количество с единицами - «100 г» - приложение убирает
  до поиска). Правильный ответ - блюдо с тем же названием (тот же набор начальных форм слов в name или names),
  с брендом, этапом приготовления и оборудованием из запроса, если они в нем есть.
Каждый набор делится на dev (по нему подбираются улучшения) и test (проверка, что они не подогнаны под dev).

Метрики: точность - первое блюдо правильное; в кандидатах - правильное блюдо было среди кандидатов (иначе - ошибка
отбора, а не ранжирования); ничего - поиск ничего не вернул.

Запуск: [LANGUAGE=en] .venv/bin/python benchmark.py [dev|test] - с ошибками этой части
"""
import json
import random
import re
import sys
import time
import zlib
from collections import defaultdict
from functools import lru_cache

import search

SYNTHETIC_DISHES = 2000  # блюд на часть синтетического набора (из ~6700 коротких названий части)
TYPO_LETTERS = {'ru': 'аеиоклнрст', 'en': 'aeioulnrst'}  # частые буквы - для вставки и замены в опечатках


def normal(text: str) -> str:
    return text.lower().replace('ё', 'е')


def split_of(text: str) -> str:
    return 'test' if zlib.crc32(normal(text).encode()) % 2 else 'dev'


def fits(rule: dict, food: dict) -> bool:
    name = normal(food['name'])
    cooks = ' '.join([name, *(food.get('cooks') or []), food.get('equipment') or ''])
    return bool(re.search(rule['name'], name)
                and re.fullmatch(rule.get('brand', '.*'), food.get('brand') or '')
                and re.search(rule.get('cook', ''), cooks))


def manual_cases():
    with open(search.DIR / 'benchmark.jsonl', encoding='utf-8') as file:
        for line in file:
            case = json.loads(line)
            rules = case.get('ok') or [case]
            yield case['query'], case['tag'], lambda food, rules=rules: any(fits(rule, food) for rule in rules)


@lru_cache(maxsize=None)
def name_key(text: str) -> frozenset:
    """Название с точностью до формы и порядка слов, без служебных слов, кроме отрицаний
    (независимо от search.name_words): «бутерброд с яйцом» = «бутерброд из яиц», но не «кофе без сахара»."""
    language = search.LANG
    return frozenset(language.lemma(token) for token in search.tokenize(text)
                     if token in language.NEGATIONS or not language.is_function_word(token))


def dish_keys(food: dict) -> set:
    """Названия блюда: name и names, name без слов бренда и с ними, name со словами этапов приготовления
    и оборудования."""
    keys = {name_key(text) for text in [food['name'], *food.get('names', [])]}
    name = name_key(food['name'])
    if food.get('brand'):
        keys |= {name - name_key(food['brand']), name | name_key(food['brand'])}
    for cook in food.get('cooks') or []:
        keys.add(name | name_key(cook))
    if food.get('equipment'):
        keys.add(name | name_key(food['equipment']))
    return keys


def same_name(key: frozenset, brand: str | None = None, cook: str | None = None, equipment: str | None = None):
    def check(food):
        return (key in dish_keys(food)
                and (brand is None or food.get('brand') == brand)
                and (cook is None or cook in (food.get('cooks') or []))
                and (equipment is None or food.get('equipment') == equipment))
    return check


def typo(word: str, rng: random.Random) -> str:
    i = rng.randrange(1, len(word) - 1)
    letter = rng.choice(TYPO_LETTERS[search.LANGUAGE])
    return word[:i] + rng.choice([word[i + 1:], letter + word[i + 1:], word[i + 1] + word[i] + word[i + 2:]])


def synthetic_cases(split: str):
    """Запросы из случайных коротких (до 4 слов) названий каталога этой части."""
    foods = search.load_foods()[0]
    brand_phrases, cook_phrases, equipment_phrases = defaultdict(list), defaultdict(list), defaultdict(list)
    for phrase, brand in search.read_table('brands').items():  # фразы как в файле, а не в начальной форме
        brand_phrases[brand].append(phrase)
    for phrase, cook in search.read_table('cooks').items():
        cook_phrases[cook].append(phrase)
    if (search.DIR / 'equipment.json').exists():
        for phrase, equipment in search.read_table('equipment').items():
            equipment_phrases[equipment].append(phrase)

    pool = sorted({food['name'] for food in foods if len(food['name'].split()) <= 4 and split_of(food['name']) == split})
    rng = random.Random(split)
    equipment_rng = random.Random(f'{split} equipment')  # свой: запросы остальных видов не зависят от оборудования
    chosen = set(rng.sample(pool, SYNTHETIC_DISHES))
    seen = set()
    for food in foods:
        name = food['name']
        if name not in chosen or name in seen:
            continue
        seen.add(name)
        words, key = name.split(), name_key(name)
        yield name, 'name', same_name(key)
        if food.get('names'):
            alternative = rng.choice(food['names'])
            yield alternative, 'names', same_name(name_key(alternative))
        long = [i for i, word in enumerate(words) if len(word) >= 5 and word.isalpha()]
        if long:
            i = rng.choice(long)
            yield ' '.join(typo(word, rng) if j == i else word for j, word in enumerate(words)), 'typo', same_name(key)
        if len(words) > 1:
            yield ' '.join(reversed(words)), 'order', same_name(key)
        phrases = [phrase for phrase in brand_phrases.get(food.get('brand'), []) if phrase not in normal(name)]
        if phrases:
            yield f'{name} {rng.choice(phrases)}', 'brand', same_name(key, brand=food['brand'])
        cooks = [cook for cook in food.get('cooks') or [] if cook_phrases.get(cook)]
        if cooks:
            cook = rng.choice(cooks)
            yield f'{rng.choice(cook_phrases[cook])} {name}', 'cook', same_name(key, cook=cook)
        if equipment_phrases.get(food.get('equipment')):
            phrase = equipment_rng.choice(equipment_phrases[food['equipment']])
            yield f'{name} {phrase}', 'equipment', same_name(key, equipment=food['equipment'])


def evaluate(cases) -> list[dict]:
    results = []
    for query, tag, correct in cases:
        candidates = search.rank(query)
        right = [i for i, candidate in enumerate(candidates) if correct(candidate)]
        results.append({'query': query, 'tag': tag, 'candidates': candidates, 'right': right})
    return results


def report(title: str, results: list[dict]):
    groups = defaultdict(list)
    for result in results:
        groups['всего'].append(result)
        groups[result['tag']].append(result)
    print(f'\n{title}: {len(results)} запросов')
    print(f"  {'':12} {'n':>5} {'точность':>9} {'в кандидатах':>13} {'ничего':>7}")
    for tag, group in groups.items():
        n = len(group)
        top = sum(bool(r['right']) and r['right'][0] == 0 for r in group) / n
        found = sum(bool(r['right']) for r in group) / n
        empty = sum(not r['candidates'] for r in group) / n
        print(f'  {tag:12} {n:5} {top:9.1%} {found:13.1%} {empty:7.1%}')


def describe(food: dict | None) -> str:
    if not food:
        return '-'
    cooks = ', '.join([*(food.get('cooks') or []), *([f"[{food['equipment']}]"] if food.get('equipment') else [])])
    return f"{food['name']} | {food.get('brand') or ''} | {cooks} ({food['confidence']:.2f})"


def failures(results: list[dict]):
    for r in results:
        if r['right'] and r['right'][0] == 0:
            continue
        got = describe(r['candidates'][0] if r['candidates'] else None)
        best = f"#{r['right'][0] + 1} {describe(r['candidates'][r['right'][0]])}" if r['right'] else 'нет в кандидатах'
        print(f"  [{r['tag']}] {r['query']!r}: {got}  ->  {best}")


if __name__ == '__main__':
    shown = sys.argv[1] if len(sys.argv) > 1 else None
    search.load_foods()
    manual = list(manual_cases())
    start = time.perf_counter()
    count = 0
    for split in ('dev', 'test'):
        for title, cases in (('manual', [case for case in manual if split_of(case[0]) == split]),
                             ('synthetic', list(synthetic_cases(split)))):
            results = evaluate(cases)
            count += len(results)
            report(f'{title} {split}', results)
            if split == shown:
                failures(results)
    print(f'\n{(time.perf_counter() - start) / count * 1000:.1f} мс/запрос')
