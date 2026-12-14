import json
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import pymorphy3
from cityhash import CityHash64

# ---------------------------------------------------------------------------
# Параметры алгоритма
# ---------------------------------------------------------------------------

CONFIDENCE = {
    ('name',): 0.7,
    ('name', 'cook'): 0.8,
    ('name', 'brand'): 0.9,
    ('name', 'cook', 'brand'): 1
}

# Сколько слов названия можно отбросить в одном варианте: длинное название не должно давать 2^n вариантов
NAME_MAX_DROPPED = 2

# Служебные слова (предлоги, союзы, частицы) в название не входят: «суп с грибами» = «грибы суп»
FUNCTION_POS = {'PREP', 'CONJ', 'PRCL', 'INTJ'}

# Отрицания остаются при следующем слове: «кофе без сахара» -> "без сахар кофе", не "кофе сахар"
NEGATIONS = {'без', 'не'}

# Бренды запроса: {слова бренда через пробел: бренд, как он записан в каталоге}. Собирает build_brands.py
BRANDS = json.loads(Path(__file__).with_name('brands.json').read_text(encoding='utf-8'))

# Способы приготовления запроса: {слова фразы в начальной форме (см. lemma) через пробел: один этап из cooks каталога}.
# «жареная», «жареные» -> "жареный": "жареное"; «на гриле» -> "на гриль": "жареное на гриле".
COOKS = json.loads(Path(__file__).with_name('cooks.json').read_text(encoding='utf-8'))

# Лемматизатор слов запроса (для способов приготовления и названий)
MORPH = pymorphy3.MorphAnalyzer()

# ---------------------------------------------------------------------------
# Структуры данных
# ---------------------------------------------------------------------------


TOKEN_RE = re.compile(r"\d+[.,]\d+|[^\W_]+", re.UNICODE)

def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().replace("ё", "е").replace(":", " ")
    text = re.sub(r'[^a-zа-я0-9.,_\s-]', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def tokenize(text: str) -> tuple:
    # дробное число - один токен (3.2, 0,6 -> 0.6): «молоко 3.2%» != «молоко 2.3%»
    return tuple(token.replace(',', '.') for token in TOKEN_RE.findall(normalize(text)))


@lru_cache(maxsize=100_000)
def lemma(token: str) -> str:
    """Начальная форма слова (лучший разбор), без «ё»: «жареные» -> «жареный»."""
    return MORPH.parse(token)[0].normal_form.replace('ё', 'е')


@lru_cache(maxsize=100_000)
def is_function_word(token: str) -> bool:
    """Служебное слово (лучший разбор): «с», «и», «для» - да; «3.2», «kfc», «грибами» - нет."""
    return MORPH.parse(token)[0].tag.POS in FUNCTION_POS


# ---------------------------------------------------------------------------
# Бренд и способ приготовления в запросе
# ---------------------------------------------------------------------------


def find_brands(tokens: list[str]) -> list:
    """Найти все варианты брендов по нормализованным токенам запроса.
    Список пар (set индексов токенов бренда, бренд), первая - «без бренда» (set(), None).
    Бренд - как в каталоге; слова бренда подряд и целиком, без лемматизации."""
    dst = [(set(), None)]
    for start in range(len(tokens)):
        for end in range(start + 1, len(tokens) + 1):
            brand = BRANDS.get(' '.join(tokens[start:end]))
            if brand:
                dst.append((set(range(start, end)), brand))

    return dst


def find_cooks(tokens: list[str]) -> list:
    """Найти в токенах запроса способы приготовления.
    Список пар (set индексов токенов способа, способ), первая - «без способа» (set(), None).
    Способ - как в каталоге; слова фразы подряд и целиком, в любой форме (сравниваются начальные формы)."""
    lemmas = [lemma(token) for token in tokens]

    dst = [(set(), None)]
    for start in range(len(tokens)):
        for end in range(start + 1, len(tokens) + 1):
            cook = COOKS.get(' '.join(lemmas[start:end]))
            if cook:
                dst.append((set(range(start, end)), cook))

    return dst


def compile_names(tokens: list[str]) -> dict:
    """Составить всевозможные варианты названия блюда (с точностью до порядка слов - отсортировать лексикографически).
    Словарь {название-строка: confidence} без повторов, первым - полное название с confidence 1.
    Слова - в начальной форме, без служебных; вариант - подмножество слов (отброшено не больше NAME_MAX_DROPPED),
    confidence - доля оставшихся слов: «суп с грибами» -> {"гриб суп": 1, "гриб": 0.5, "суп": 0.5}."""
    words, negation = set(), None
    for token in tokens:
        if token in NEGATIONS:
            negation = token
        elif not is_function_word(token):
            words.add(f'{negation} {lemma(token)}' if negation else lemma(token))
            negation = None
    words = sorted(words)

    dst = {}
    smallest = max(len(words) - NAME_MAX_DROPPED, 1)
    for size in range(len(words), smallest - 1, -1):
        for combination in combinations(words, size):
            dst[' '.join(combination)] = size / len(words)

    return dst


def parse_foods(query: str) -> list[dict]:
    """Разобрать запрос: название блюда, бренд, способ приготовления."""
    tokens = tokenize(query)

    cooks = find_cooks(tokens)
    brands = find_brands(tokens)

    dst = []
    for i, brand in brands:
        for j, cook in cooks:
            k = i | j
            if len(i) + len(j) == len(k):
                for name, confidence in compile_names([token for index, token in enumerate(tokens) if index not in k]).items():
                    dst.append({
                        'name': name,
                        'brand': brand,
                        'cook': cook,
                        'confidence': confidence
                    })

    return dst


def generate_subqueries(foods: list[dict]) -> dict:
    dst = {}

    for food in foods:
        for keys, confidence in CONFIDENCE.items():
            if all(food[key] for key in keys):
                hash = CityHash64(' '.join([food[key] for key in keys]))
                dst[hash] = max(dst.get(hash, 0), food['confidence'] * confidence)

    return dst


# ---------------------------------------------------------------------------
# Отбор кандидатов
# ---------------------------------------------------------------------------

def build_index(foods: list[dict]) -> list[tuple]:
    """Индекс блюд {хеш ключа: {номер блюда: вес этого ключа у блюда}}.
    Ключи - как в generate_subqueries: вариант названия (compile_names от name и alternative_names) с каждым этапом cooks и/или brand блюда.
    Вес ключа - confidence варианта названия, то есть доля слов названия блюда в ключе."""
    dst = defaultdict(list)
    for id, food in enumerate(foods):
        cooks = food.get('cooks') or [None]  # без этапов приготовления - только ключи name и name+brand
        names = [food['name'], *food.get('alternative_names', [])]  # не дописывать в список самого блюда
        brand = food.get('brand')
        weights = defaultdict(float)

        for text in names:
            for name, weight in compile_names(list(tokenize(text))).items():
                for cook in cooks:
                    key = {'name': name, 'cook': cook, 'brand': brand}
                    for keys in CONFIDENCE:
                        if all(key[k] for k in keys):
                            hash = CityHash64(' '.join([key[k] for k in keys]))
                            weights[hash] = max(weights[hash], weight)

        for hash, weight in weights.items():
            dst[hash].append((id, weight))

    return dst


@lru_cache(maxsize=None)
def load_foods() -> tuple:
    """Блюда каталога и их индекс. Собирается один раз, при первом поиске."""
    with open(Path(__file__).with_name('foods.jsonl'), encoding='utf-8') as file:
        foods = [json.loads(line) for line in file]
    return foods, build_index(foods)


def retrieve_candidates(subqueries: dict) -> list[dict]:
    """Вернуть кандидатов из базы блюд.
    Каждый кандидат - блюдо из базы и 'matched': {хеш: subqueries[хеш] * вес этого ключа у блюда}.
    Кандидат - копия блюда (search дописывает в него confidence), в порядке каталога."""
    foods, index = load_foods()

    matched = defaultdict(float)
    for hash, confidence in subqueries.items():
        for id, weight in index.get(hash, []):
            matched[id] = max(matched[id], weight * confidence)

    return [{**foods[id], 'matched': matched[id]} for id in sorted(matched)]


# ---------------------------------------------------------------------------
# Точное ранжирование
# ---------------------------------------------------------------------------


def get_confidence(foods: list[dict], candidate: dict) -> float:
    """Оценить кандидата по компонентам (значения в [0, 1])"""
    # ─── ПИШИТЕ ЗДЕСЬ ───────────────────────────────────────────────────
    raise NotImplementedError


# ---------------------------------------------------------------------------
# Готовые формула уверенности и поток поиска
# ---------------------------------------------------------------------------


def search(query: str) -> dict | None:
    assert query

    foods = parse_foods(query)
    subqueries = generate_subqueries(foods)

    candidates = retrieve_candidates(subqueries)
    if not candidates:
        return None

    for candidate in candidates:
        candidate['confidence'] = get_confidence(foods, candidate)

    return max(candidates, key=lambda q: q['confidence'])
