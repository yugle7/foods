import heapq
import json
import pickle
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import pymorphy3
from rapidfuzz import fuzz

# ---------------------------------------------------------------------------
# Параметры алгоритма
# ---------------------------------------------------------------------------

# Ключи поиска (подзапросы) - сочетания полей разбора запроса - и их вес: чем больше полей совпало, тем выше
CONFIDENCE = {
    ('name',): 0.7,
    ('name', 'cook'): 0.8,
    ('name', 'brand'): 0.9,
    ('name', 'cook', 'brand'): 1
}

# Сколько слов названия можно отбросить в одном варианте: длинное название не должно давать 2^n вариантов
NAME_MAX_DROPPED = 2

# Первый отсев: точно (get_confidence) оцениваются только столько лучших кандидатов по matched
# и все с тем же matched, что у последнего из них: из равных не выбрасывается случайный
CANDIDATES_MAX = 100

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

# Точное ранжирование (get_confidence): уверенность = название x бренд x способ приготовления x полнота данных.
# Название - F-мера слов запроса и блюда; пропущенное слово запроса хуже лишнего слова блюда:
# «куриная грудка» -> «куриная грудка без кожи» (лишнее слово) лучше, чем «грудка» (пропущено слово)
NAME_RECALL_BETA = 2

# Слово с опечаткой засчитывается долей похожести (rapidfuzz), если она не меньше порога и первые буквы совпадают:
# «грутка» ~ «грудка» (0.83), но не «калина» ~ «малина». Числа и отрицания - только точно: «3.2» != «2.5»
FUZZY_MIN = 0.8

# Множители, если бренд не совпал: в запросе бренд, у блюда другой / бренда нет; в запросе бренда нет, у блюда есть
BRAND_OTHER = 0.3
BRAND_MISSING = 0.5
BRAND_EXTRA = 0.95

# То же для способа приготовления: у блюда другие этапы / этапов нет; в запросе способа нет, у блюда есть
COOK_OTHER = 0.5
COOK_MISSING = 0.7
COOK_EXTRA = 0.9

# Из одинаковых блюд лучше то, где есть все разделы данных: без витаминов и минералов - до 5% меньше
DATA_SECTIONS = ('nutrients', 'vitamins', 'minerals')
DATA_WEIGHT = 0.05

# ---------------------------------------------------------------------------
# Слова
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


def name_words(tokens: list[str]) -> list[str]:
    """Слова названия: начальные формы без служебных слов и повторов, отрицание при следующем слове, по алфавиту.
    «кофе без сахара» -> ["без сахар", "кофе"]."""
    words, negation = set(), None
    for token in tokens:
        if token in NEGATIONS:
            negation = token
        elif not is_function_word(token):
            words.add(f'{negation} {lemma(token)}' if negation else lemma(token))
            negation = None
    return sorted(words)


def compile_names(tokens: list[str]) -> dict:
    """Составить всевозможные варианты названия блюда (с точностью до порядка слов - отсортировать лексикографически).
    Словарь {название-строка: confidence} без повторов, первым - полное название с confidence 1.
    Слова - как в name_words; вариант - подмножество слов (отброшено не больше NAME_MAX_DROPPED),
    confidence - доля оставшихся слов: «суп с грибами» -> {"гриб суп": 1, "гриб": 0.5, "суп": 0.5}."""
    words = name_words(tokens)

    dst = {}
    smallest = max(len(words) - NAME_MAX_DROPPED, 1)
    for size in range(len(words), smallest - 1, -1):
        for combination in combinations(words, size):
            dst[' '.join(combination)] = size / len(words)

    return dst


# ---------------------------------------------------------------------------
# Разбор запроса
# ---------------------------------------------------------------------------


def find_phrases(words: list[str], table: dict) -> list:
    """Найти фразы таблицы в словах (слова фразы подряд и целиком).
    Список пар (set индексов слов фразы, значение из таблицы), первая - «ничего» (set(), None)."""
    dst = [(set(), None)]
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            value = table.get(' '.join(words[start:end]))
            if value:
                dst.append((set(range(start, end)), value))

    return dst


def find_brands(tokens: list[str]) -> list:
    """Бренды в токенах запроса (как в каталоге), без лемматизации: «лейс» -> lays. Формат - как в find_phrases."""
    return find_phrases(tokens, BRANDS)


def find_cooks(tokens: list[str]) -> list:
    """Способы приготовления в токенах запроса (этап из cooks каталога), слова в любой форме: «жареная» -> жареное."""
    return find_phrases([lemma(token) for token in tokens], COOKS)


def parse_foods(query: str) -> list[dict]:
    """Разобрать запрос: все сочетания найденных бренда и способа приготовления (их слова не пересекаются),
    из остальных слов - варианты названия (compile_names). Запрос из одного бренда и/или способа («кока кола»)
    дает пустое название: для отбора кандидатов оно не годится, но нужно get_confidence."""
    tokens = tokenize(query)
    cooks = find_cooks(tokens)

    dst = []
    for brand_span, brand in find_brands(tokens):
        for cook_span, cook in cooks:
            if brand_span & cook_span:
                continue
            rest = [token for index, token in enumerate(tokens) if index not in brand_span | cook_span]
            for name, confidence in (compile_names(rest) or {'': 1.0}).items():
                dst.append({'name': name, 'brand': brand, 'cook': cook, 'confidence': confidence})

    return dst


def subquery_keys(name: str, cook: str | None, brand: str | None):
    """Ключи поиска из названия, способа и бренда с весами CONFIDENCE (ключи с пустыми полями пропускаются):
    "грудка куриный", 0.7; "грудка куриный жареное", 0.8; ..."""
    fields = {'name': name, 'cook': cook, 'brand': brand}
    for keys, confidence in CONFIDENCE.items():
        if all(fields[key] for key in keys):
            yield ' '.join(fields[key] for key in keys), confidence


def generate_subqueries(foods: list[dict]) -> dict:
    """Подзапросы {ключ: вес}: вес = confidence разбора x вес CONFIDENCE ключа (лучший из разборов)."""
    dst = {}
    for food in foods:
        for key, confidence in subquery_keys(food['name'], food['cook'], food['brand']):
            dst[key] = max(dst.get(key, 0), food['confidence'] * confidence)

    return dst


# ---------------------------------------------------------------------------
# Отбор кандидатов
# ---------------------------------------------------------------------------


def build_index(foods: list[dict]) -> dict:
    """Индекс блюд {ключ: [(номер блюда, вес ключа у блюда)]}.
    Ключи - как в generate_subqueries: варианты названий блюда (compile_names от ru и rus) с каждым этапом cooks и брендом;
    вес - доля слов названия блюда в ключе."""
    index = defaultdict(list)
    for id, food in enumerate(foods):
        weights = defaultdict(float)
        for text in [food['ru'], *food.get('rus', [])]:
            for name, weight in compile_names(tokenize(text)).items():
                for cook in food.get('cooks') or [None]:
                    for key, _ in subquery_keys(name, cook, food.get('brand')):
                        weights[key] = max(weights[key], weight)

        for key, weight in weights.items():
            index[key].append((id, weight))

    return index


# Готовые блюда и индекс: build.py кладет этот файл в архив облачной функции. Локально его нет - каталог собирается
CATALOG = Path(__file__).with_name('catalog.pickle')


def build_catalog() -> tuple:
    """Блюда из foods.jsonl и их индекс (~2 с)."""
    with open(Path(__file__).with_name('foods.jsonl'), encoding='utf-8') as file:
        foods = [json.loads(line) for line in file]
    return foods, build_index(foods)


@lru_cache(maxsize=None)
def load_foods() -> tuple:
    """Блюда каталога и их индекс, один раз на процесс: из CATALOG (~0.2 с), если он есть, иначе build_catalog."""
    if CATALOG.exists():
        return pickle.loads(CATALOG.read_bytes())
    return build_catalog()


def retrieve_candidates(subqueries: dict) -> list[dict]:
    """Блюда, у которых есть ключ хотя бы одного подзапроса: CANDIDATES_MAX лучших по matched.
    Кандидат - копия блюда (search дописывает в нее confidence, каталог не меняется)
    с 'matched' - лучшим весом подзапроса x вес ключа у блюда."""
    foods, index = load_foods()

    matched = defaultdict(float)
    for key, confidence in subqueries.items():
        for id, weight in index.get(key, []):
            matched[id] = max(matched[id], confidence * weight)

    cutoff = min(heapq.nlargest(CANDIDATES_MAX, matched.values()), default=0)
    return [{**foods[id], 'matched': score} for id, score in matched.items() if score >= cutoff]


# ---------------------------------------------------------------------------
# Точное ранжирование
# ---------------------------------------------------------------------------


def split_name(name: str) -> list[str]:
    """Слова названия из строки parse_foods (отрицание - вместе со словом): "без сахар кофе" -> ["без сахар", "кофе"]."""
    words = []
    for word in name.split():
        if words and words[-1] in NEGATIONS:
            words[-1] += ' ' + word
        else:
            words.append(word)
    return words


@lru_cache(maxsize=100_000)
def dish_names(text: str, brand: str | None, cooks: tuple) -> tuple:
    """Слова названия блюда (как в name_words): все и без слов его собственных бренда и этапов приготовления.
    «жареная куриная грудка» с cooks ("жареное",) -> ({"грудка", "жареный", "куриный"}, {"грудка", "куриный"})."""
    tokens = tokenize(text)
    own = set()
    for span, cook in find_cooks(tokens):
        if cook in cooks:
            own |= span
    for span, found in find_brands(tokens):
        if found == brand:
            own |= span

    rest = [token for index, token in enumerate(tokens) if index not in own]
    return frozenset(name_words(tokens)), frozenset(name_words(rest))


@lru_cache(maxsize=1_000_000)
def word_similarity(a: str, b: str) -> float:
    """Похожесть слов в [0, 1]: 1 - одинаковые, доля похожести - опечатка (см. FUZZY_MIN), иначе 0."""
    if a == b:
        return 1.0
    if not (a.isalpha() and b.isalpha()) or a[0] != b[0]:
        return 0.0
    similarity = fuzz.ratio(a, b) / 100
    return similarity if similarity >= FUZZY_MIN else 0.0


def name_similarity(query: list[str], dish: frozenset) -> float:
    """F-мера слов запроса и блюда: полнота - доля найденных слов запроса, точность - доля нужных слов блюда.
    Пустое с пустым - 1: запрос из одного бренда («кока кола») и блюдо, название которого - только этот бренд."""
    if not query or not dish:
        return float(not query and not dish)
    recall = sum(max(word_similarity(q, d) for d in dish) for q in query) / len(query)
    precision = sum(max(word_similarity(q, d) for q in query) for d in dish) / len(dish)
    beta2 = NAME_RECALL_BETA ** 2
    return (1 + beta2) * precision * recall / (beta2 * precision + recall) if recall else 0.0


def brand_factor(brand: str | None, dish_brand: str | None) -> float:
    """Совпадение бренда разбора запроса и блюда (см. BRAND_*)."""
    if brand:
        return 1.0 if dish_brand == brand else BRAND_OTHER if dish_brand else BRAND_MISSING
    return BRAND_EXTRA if dish_brand else 1.0


def cook_factor(cook: str | None, dish_cooks: list) -> float:
    """Совпадение способа приготовления разбора запроса с одним из этапов блюда (см. COOK_*)."""
    if cook:
        return 1.0 if cook in dish_cooks else COOK_OTHER if dish_cooks else COOK_MISSING
    return COOK_EXTRA if dish_cooks else 1.0


def get_confidence(foods: list[dict], candidate: dict) -> float:
    """Оценить кандидата по компонентам (значения в [0, 1]).
    Для каждого разбора запроса с полным названием: похожесть названия (лучшая по ru и rus блюда)
    x совпадение бренда x совпадение способа приготовления; лучший разбор умножается на полноту данных блюда."""
    brand, cooks = candidate.get('brand'), candidate.get('cooks') or []
    names = [words for text in [candidate['ru'], *candidate.get('rus', [])]
             for words in dish_names(text, brand, tuple(cooks))]

    best = 0.0
    for food in foods:
        if food['confidence'] < 1:  # варианты с отброшенными словами нужны только для отбора кандидатов
            continue
        name = max(name_similarity(split_name(food['name']), words) for words in names)
        best = max(best, name * brand_factor(food['brand'], brand) * cook_factor(food['cook'], cooks))

    data = sum(section in candidate for section in DATA_SECTIONS) / len(DATA_SECTIONS)
    return best * (1 - DATA_WEIGHT * (1 - data))


# ---------------------------------------------------------------------------
# Поиск
# ---------------------------------------------------------------------------


def search(query: str) -> dict | None:
    """Самое подходящее блюдо каталога (с confidence) или None, если ничего не нашлось."""
    foods = parse_foods(query)
    candidates = retrieve_candidates(generate_subqueries(foods))

    for candidate in candidates:
        candidate['confidence'] = get_confidence(foods, candidate)

    return max(candidates, key=lambda q: q['confidence'], default=None)
