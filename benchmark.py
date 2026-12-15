"""Бенчмарк качества поиска (search.search).

Наборы запросов:
- manual: benchmark.jsonl - запросы, как их пишут пользователи, и правило, какое блюдо - правильный ответ:
  регулярные выражения для ru, brand (целиком) и cook (ищется в ru и этапах cooks); ok - несколько правил на выбор;
- synthetic: из коротких названий каталога - название, альтернативное название (rus), опечатка, обратный порядок слов,
  + бренд, + способ приготовления (количество с единицами - «100 г» - приложение убирает до поиска). Правильный ответ - блюдо с тем же названием (тот же набор начальных
  форм слов в ru или rus), с брендом и этапом приготовления из запроса, если они в нем есть.
Каждый набор делится на dev (по нему подбираются улучшения) и test (проверка, что они не подогнаны под dev).

Метрики: точность - первое блюдо правильное; в кандидатах - правильное блюдо было среди кандидатов (иначе - ошибка
отбора, а не ранжирования); ничего - поиск ничего не вернул.

Запуск: .venv/bin/python benchmark.py [dev|test] - с ошибками этой части
"""
import json
import random
import re
import sys
import time
import zlib
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import search

SYNTHETIC_DISHES = 400  # блюд на часть синтетического набора


def normal(text: str) -> str:
    return text.lower().replace('ё', 'е')


def split_of(text: str) -> str:
    return 'test' if zlib.crc32(normal(text).encode()) % 2 else 'dev'


def fits(rule: dict, food: dict) -> bool:
    ru = normal(food['ru'])
    return bool(re.search(rule['ru'], ru)
                and re.fullmatch(rule.get('brand', '.*'), food.get('brand') or '')
                and re.search(rule.get('cook', ''), ' '.join([ru, *(food.get('cooks') or [])])))


def manual_cases():
    with open(Path(__file__).with_name('benchmark.jsonl'), encoding='utf-8') as file:
        for line in file:
            case = json.loads(line)
            rules = case.get('ok') or [case]
            yield case['query'], case['tag'], lambda food, rules=rules: any(fits(rule, food) for rule in rules)


@lru_cache(maxsize=None)
def name_key(text: str) -> frozenset:
    """Название с точностью до формы и порядка слов, без служебных слов, кроме отрицаний
    (независимо от search.name_words): «бутерброд с яйцом» = «бутерброд из яиц», но не «кофе без сахара»."""
    words = []
    for word in re.findall(r'\d+(?:[.,]\d+)?|[a-zа-я]+', normal(text)):
        parse = search.MORPH.parse(word)[0]
        if word in search.NEGATIONS or parse.tag.POS not in search.FUNCTION_POS:
            words.append(parse.normal_form.replace('ё', 'е').replace(',', '.'))
    return frozenset(words)


def dish_keys(food: dict) -> set:
    """Названия блюда: ru и rus, ru без слов бренда и с ними, ru со словами этапов приготовления."""
    keys = {name_key(text) for text in [food['ru'], *food.get('rus', [])]}
    ru = name_key(food['ru'])
    if food.get('brand'):
        keys |= {ru - name_key(food['brand']), ru | name_key(food['brand'])}
    for cook in food.get('cooks') or []:
        keys.add(ru | name_key(cook))
    return keys


def same_name(key: frozenset, brand: str | None = None, cook: str | None = None):
    def check(food):
        return (key in dish_keys(food)
                and (brand is None or food.get('brand') == brand)
                and (cook is None or cook in (food.get('cooks') or [])))
    return check


def typo(word: str, rng: random.Random) -> str:
    i = rng.randrange(1, len(word) - 1)
    return word[:i] + rng.choice([word[i + 1:], rng.choice('аеиоклнрст') + word[i + 1:], word[i + 1] + word[i] + word[i + 2:]])


def synthetic_cases(split: str):
    """Запросы из случайных коротких (до 4 слов) названий каталога этой части."""
    foods = search.load_foods()[0]
    brand_phrases, cook_phrases = defaultdict(list), defaultdict(list)
    for phrase, brand in search.BRANDS.items():
        brand_phrases[brand].append(phrase)
    for phrase, cook in search.COOKS.items():
        cook_phrases[cook].append(phrase)

    pool = sorted({food['ru'] for food in foods if len(food['ru'].split()) <= 4 and split_of(food['ru']) == split})
    rng = random.Random(split)
    chosen = set(rng.sample(pool, SYNTHETIC_DISHES))
    seen = set()
    for food in foods:
        name = food['ru']
        if name not in chosen or name in seen:
            continue
        seen.add(name)
        words, key = name.split(), name_key(name)
        yield name, 'name', same_name(key)
        if food.get('rus'):
            alternative = rng.choice(food['rus'])
            yield alternative, 'rus', same_name(name_key(alternative))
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
    return f"{food['ru']} | {food.get('brand') or ''} | {', '.join(food.get('cooks') or [])} ({food['confidence']:.2f})"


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
