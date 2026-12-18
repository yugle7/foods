import heapq
import importlib
import json
import os
import pickle
import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations, islice, product
from pathlib import Path

from rapidfuzz import fuzz, process
from rapidfuzz.distance import OSA

# ---------------------------------------------------------------------------
# Язык
# ---------------------------------------------------------------------------

# Язык сборки (переменная окружения LANGUAGE, по умолчанию ru): всё, что относится к языку, лежит в папке {язык}/ -
# каталог foods.jsonl, таблицы brands.json, cooks.json и equipment.json и правила языка - пакет {язык}
# (начальные формы, служебные слова, отрицания, порции)
LANGUAGE = os.environ.get('LANGUAGE', 'ru')
LANG = importlib.import_module(LANGUAGE)
ROOT = Path(__file__).parent
DIR = ROOT / LANGUAGE  # папка языка сборки

# ---------------------------------------------------------------------------
# Параметры алгоритма
# ---------------------------------------------------------------------------

# Ключи поиска (подзапросы) - сочетания полей разбора запроса - и их вес: чем больше полей совпало, тем выше.
# Бренд без названия - только для запроса из одного бренда («pringles», «ред булл»): блюдо бренда с любым названием
CONFIDENCE = {
    ('brand',): 0.5,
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

# Опечатки (исправляется только запрос): слово, которого нет ни в брендах, ни в названиях каталога, заменяется
# ближайшим словом названий на ту же букву - с наименьшим числом правок (замена, пропуск или перестановка буквы;
# из равных - самое частое), если правок не больше этой доли длины слова (сравнивается и начальная форма слова):
# «гричка» -> «гречка», «шоколат» -> «шоколад» (а не «шоколайт»), «оливъе» -> «оливье»
SPELLING_EDITS = 0.25

# Слово словаря языка (LANG.is_known), которого нет в каталоге, тоже может быть опечаткой: «поник» -> «пончик»,
# «мало» -> «масло». Оно исправляется, только если правок не больше этого числа, и само остается первым вариантом
SPELLING_KNOWN_EDITS = 1

# Из одинаково близких слов берутся несколько («толты» -> торт, тост, тосты), а какое подходит, решает ранжирование
# по всему запросу: «яичный хлеб, толты» -> «яичный хлеб, тосты». Вариантов запроса не больше SPELLING_VARIANTS;
# разборы всех, кроме первого (лучшие слова), умножаются на SPELLING_VARIANT - он меньше мелких множителей (COOK_EXTRA,
# EQUIPMENT_EXTRA), и при равном совпадении остается первый вариант: «слат» -> салат (свежее), а не скат
SPELLING_WORDS = 3
SPELLING_VARIANTS = 6
SPELLING_VARIANT = 0.95

# Точное ранжирование (get_confidence): уверенность = название x бренд x способ приготовления x полнота данных.
# Название - F-мера слов запроса и блюда; пропущенное слово запроса хуже лишнего слова блюда:
# «куриная грудка» -> «куриная грудка без кожи» (лишнее слово) лучше, чем «грудка» (пропущено слово)
NAME_RECALL_BETA = 2

# Запрос без названия (только бренд или способ приготовления) похож на любое название блюда настолько
EMPTY_NAME = 0.5

# Совпадение с альтернативным названием (names) чуть хуже, чем с основным (name):
# «молоко» -> «молоко», а не «коровье молоко» (у него в names «молоко»)
ALTERNATIVE_NAME = 0.95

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
COOK_EXTRA = 0.98

# То же для оборудования (в чем готовили: духовка, гриль, мультиварка): у блюда другое оборудование или его нет,
# а этапов нет или они не те, что с этим оборудованием бывают в каталоге (сырая или вареная курица на «курицу
# в духовке»); у блюда оборудования нет, но этапы обычные для него (запеченая курица); в запросе оборудования нет,
# у блюда есть
EQUIPMENT_OTHER = 0.8
EQUIPMENT_MISSING = 0.95
EQUIPMENT_EXTRA = 0.99

# Из одинаковых блюд лучше то, где есть все разделы данных: без витаминов и минералов - до 5% меньше.
# Раздел только из оценок (поля из списка блюда estimated) не считается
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
    """Токены в общем виде языка (LANG.normal_tokens); дробное число - один токен (3.2, 0,6 -> 0.6):
    «молоко 3.2%» != «молоко 2.3%»."""
    return tuple(LANG.normal_tokens([token.replace(',', '.') for token in TOKEN_RE.findall(normalize(text))]))


def name_words(tokens: list[str]) -> list[str]:
    """Слова названия: начальные формы без служебных слов и повторов, отрицание при следующем слове, по алфавиту.
    «кофе без сахара» -> ["без сахар", "кофе"]."""
    words, negation = set(), None
    for token in tokens:
        if token in LANG.NEGATIONS:
            negation = token
        elif not LANG.is_function_word(token):
            words.add(f'{negation} {LANG.lemma(token)}' if negation else LANG.lemma(token))
            negation = None
    return sorted(words)


def f_score(precision: float, recall: float) -> float:
    """F-мера с весом NAME_RECALL_BETA: полнота важнее точности."""
    beta2 = NAME_RECALL_BETA ** 2
    return (1 + beta2) * precision * recall / (beta2 * precision + recall) if recall else 0.0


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


def read_table(name: str) -> dict:
    return json.loads((DIR / f'{name}.json').read_text(encoding='utf-8'))


# Бренды запроса: {слова бренда: бренд, как он записан в каталоге}; фразы файла - в токенах запроса (см. tokenize)
BRANDS = {' '.join(tokenize(phrase)): brand for phrase, brand in read_table('brands').items()}
BRAND_WORDS = {word for phrase in BRANDS for word in phrase.split()}

# Способы приготовления запроса: {слова фразы в начальной форме: один этап из cooks каталога}; фразы файла - в любой
# форме: «жареная», «жареные» -> "жареный": "жареное"; «на пару» -> "на пара": "на пару"
COOKS = {' '.join(map(LANG.lemma, tokenize(phrase))): cook for phrase, cook in read_table('cooks').items()}

# Оборудование запроса - так же: {слова фразы в начальной форме: equipment каталога}; «в духовке» -> "в духовка":
# "духовка". Способ и оборудование - разные фразы: «жареная на гриле» -> жареное + гриль. Нет таблицы - нет оборудования
EQUIPMENT = ({' '.join(map(LANG.lemma, tokenize(phrase))): equipment
              for phrase, equipment in read_table('equipment').items()} if (DIR / 'equipment.json').exists() else {})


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
    return find_phrases([LANG.lemma(token) for token in tokens], COOKS)


def find_equipment(tokens: list[str]) -> list:
    """Оборудование в токенах запроса (equipment каталога), слова в любой форме: «в мультиварке» -> мультиварка."""
    return find_phrases([LANG.lemma(token) for token in tokens], EQUIPMENT)


def correct_word(token: str) -> list[str]:
    """Варианты слова запроса, лучший первым (см. SPELLING_*): исправления опечатки или слово как есть.
    «толты» -> ["торт", "тост", "тосты"]; слово словаря остается первым: «поник» -> ["поник", "пончик"]."""
    if not token.isalpha() or len(token) < 4 or token in BRAND_WORDS:
        return [token]
    _, index, vocabulary = load_foods()
    if token in index or LANG.lemma(token) in index:
        return [token]
    known = LANG.is_known(token)
    translit = [[token.translate(LANG.TRANSLIT)]] if LANG.TRANSLIT else []  # латиница - если не нашлось кириллицей
    for forms in [[token, LANG.lemma(token)], *translit]:
        # (правки, слово короче набранного, место по частоте): буквы чаще пропускают, чем добавляют лишние
        matches = sorted((edits, len(word) < len(form), place, word)
                         for form in forms
                         for word, edits, place in process.extract(
                             form, vocabulary.get(form[0], []), scorer=OSA.distance, limit=10,
                             score_cutoff=SPELLING_KNOWN_EDITS if known else round(len(form) * SPELLING_EDITS)))
        if matches:
            words = list(dict.fromkeys(word for edits, *_, word in matches if edits == matches[0][0]))
            return ([token] if known else []) + words[:SPELLING_WORDS]
    return [token]


def correct_spelling(query: str) -> list[str]:
    """Варианты запроса с исправленными опечатками, лучший первым (см. SPELLING_*):
    «гричка на воде» -> ["гречка на воде"]; «хлеб толты» -> ["хлеб торт", "хлеб тост", "хлеб тосты"]."""
    words = [correct_word(token) for token in tokenize(query)]
    return [' '.join(variant) for variant in islice(product(*words), SPELLING_VARIANTS)]


def parse_foods(query: str) -> list[dict]:
    """Разобрать запрос: все сочетания найденных бренда, способа приготовления и оборудования (их слова
    не пересекаются), из остальных слов - варианты названия (compile_names). Запрос из одного бренда и/или способа
    («кока кола») дает пустое название: для отбора кандидатов оно не годится, но нужно get_confidence."""
    tokens = LANG.strip_servings(list(tokenize(query)))
    cooks, equipments = find_cooks(tokens), find_equipment(tokens)

    dst = []
    for brand_span, brand in find_brands(tokens):
        for cook_span, cook in cooks:
            for equipment_span, equipment in equipments:
                if brand_span & cook_span or (brand_span | cook_span) & equipment_span:
                    continue
                used = brand_span | cook_span | equipment_span
                rest = [token for index, token in enumerate(tokens) if index not in used]
                for name, confidence in (compile_names(rest) or {'': 1.0}).items():
                    dst.append({'name': name, 'brand': brand, 'cook': cook, 'equipment': equipment,
                                'confidence': confidence})

    return dst


def subquery_keys(name: str, cook: str | None, brand: str | None):
    """Ключи поиска из названия, способа и бренда с весами CONFIDENCE (ключи с пустыми полями пропускаются,
    ключи без названия - только при пустом названии): "грудка куриный", 0.7; "грудка куриный жареное", 0.8; ..."""
    fields = {'name': name, 'cook': cook, 'brand': brand}
    for keys, confidence in CONFIDENCE.items():
        if all(fields[key] for key in keys) and ('name' in keys or not name):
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
    Ключи - как в generate_subqueries: варианты названий блюда (compile_names от name и names) и каждое слово названия
    (длинное название находится и по одному редкому слову: «твикс»), с каждым этапом cooks и брендом;
    вес - похожесть названий (как в name_similarity), если в запросе ровно слова ключа: лишние слова блюда
    снижают ее не так сильно, как пропущенные слова запроса. Бренд без названия - с весом 1."""
    index = defaultdict(list)
    for id, food in enumerate(foods):
        weights = defaultdict(float, {key: 1.0 for key, _ in subquery_keys('', None, food.get('brand'))})
        for text in [food['name'], *food.get('names', [])]:
            tokens = tokenize(text)
            words = name_words(tokens)
            for name, share in ({word: 1 / len(words) for word in words} | compile_names(tokens)).items():
                weight = f_score(share, 1.0)
                for cook in food.get('cooks') or [None]:
                    for key, _ in subquery_keys(name, cook, food.get('brand')):
                        weights[key] = max(weights[key], weight)

        for key, weight in weights.items():
            index[key].append((id, weight))

    return index


def build_vocabulary(foods: list[dict]) -> dict:
    """Слова названий каталога (name и names) для исправления опечаток - как записаны и в начальной форме:
    {первая буква: [слова, начиная с частых]}."""
    counts = Counter()
    for food in foods:
        for text in [food['name'], *food.get('names', [])]:
            for token in tokenize(text):
                if token.isalpha():
                    counts.update([token, LANG.lemma(token)])

    vocabulary = defaultdict(list)
    for word, _ in counts.most_common():
        vocabulary[word[0]].append(word)
    return dict(vocabulary)


# Блюда языка и готовый каталог из них: build.py кладет его в архив облачной функции. Локально его нет - собирается
FOODS = DIR / 'foods.jsonl'
CATALOG = DIR / 'catalog.pickle'


def read_foods() -> list[dict]:
    with open(FOODS, encoding='utf-8') as file:
        return [json.loads(line) for line in file]


def build_catalog(foods: list[dict]) -> tuple:
    """Каталог: блюда, их индекс (build_index) и слова названий (build_vocabulary). Для всего каталога - ~2 с."""
    return foods, build_index(foods), build_vocabulary(foods)


@lru_cache(maxsize=None)
def load_foods() -> tuple:
    """Каталог (см. build_catalog), один раз на процесс: из CATALOG (~0.2 с), если он есть, иначе собирается."""
    if CATALOG.exists():
        return pickle.loads(CATALOG.read_bytes())
    return build_catalog(read_foods())


def retrieve_candidates(subqueries: dict) -> list[dict]:
    """Блюда, у которых есть ключ хотя бы одного подзапроса: CANDIDATES_MAX лучших по matched.
    Кандидат - копия блюда (rank дописывает в нее confidence, каталог не меняется)
    с 'matched' - лучшим весом подзапроса x вес ключа у блюда."""
    foods, index, _ = load_foods()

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
        if words and words[-1] in LANG.NEGATIONS:
            words[-1] += ' ' + word
        else:
            words.append(word)
    return words


@lru_cache(maxsize=100_000)
def dish_names(text: str, brand: str | None, cooks: tuple, equipment: str | None = None) -> tuple:
    """Слова названия блюда (как в name_words): все и без слов его собственных бренда, этапов приготовления
    и оборудования. «жареная куриная грудка» с cooks ("жареное",) -> ({"грудка", "жареный", "куриный"},
    {"грудка", "куриный"}); «курица-гриль» с оборудованием гриль -> ({"гриль", "курица"}, {"курица"})."""
    tokens = tokenize(text)
    own = set()
    for span, cook in find_cooks(tokens):
        if cook in cooks:
            own |= span
    for span, found in find_equipment(tokens):
        if found and found == equipment:
            own |= span
    for span, found in find_brands(tokens):
        if found == brand:
            own |= span

    rest = [token for index, token in enumerate(tokens) if index not in own]
    return frozenset(name_words(tokens)), frozenset(name_words(rest))


@lru_cache(maxsize=1_000_000)
def word_similarity(a: str, b: str) -> float:
    """Похожесть слов в [0, 1]: 1 - одинаковые, доля похожести - опечатка (см. FUZZY_MIN), иначе 0.
    Кириллица с латиницей сравнивается после транслитерации (LANG.TRANSLIT)."""
    if LANG.TRANSLIT and a.isascii() != b.isascii():
        a, b = a.translate(LANG.TRANSLIT), b.translate(LANG.TRANSLIT)
    if a == b:
        return 1.0
    if not (a.isalpha() and b.isalpha()) or a[0] != b[0] or a in BRAND_WORDS or b in BRAND_WORDS:
        return 0.0
    similarity = fuzz.ratio(a, b) / 100
    return similarity if similarity >= FUZZY_MIN else 0.0


def name_similarity(query: list[str], dish: frozenset) -> float:
    """F-мера слов запроса и блюда: полнота - доля найденных слов запроса, точность - доля нужных слов блюда.
    Пустое с пустым - 1: запрос из одного бренда («кока кола») и блюдо, название которого - только этот бренд;
    пустой запрос с названием - EMPTY_NAME: «pringles» и «barbecue chips» бренда pringles."""
    if not query or not dish:
        return 1.0 if not query and not dish else EMPTY_NAME if not query else 0.0
    recall = sum(max(word_similarity(q, d) for d in dish) for q in query) / len(query)
    precision = sum(max(word_similarity(q, d) for q in query) for d in dish) / len(dish)
    return f_score(precision, recall)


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


@lru_cache(maxsize=None)
def equipment_cooks() -> dict:
    """Обычные этапы оборудования - те, с которыми оно встречается в каталоге: {"духовка": {"запеченное", ...}}."""
    usual = defaultdict(set)
    for food in load_foods()[0]:
        if food.get('equipment'):
            usual[food['equipment']].update(food.get('cooks') or [])
    return dict(usual)


def equipment_factor(equipment: str | None, dish_equipment: str | None, dish_cooks: list) -> float:
    """Совпадение оборудования разбора запроса и блюда (см. EQUIPMENT_*). Оборудование, которого нет в каталоге
    (обычные этапы неизвестны), у блюда без оборудования - EQUIPMENT_MISSING."""
    if not equipment:
        return EQUIPMENT_EXTRA if dish_equipment else 1.0
    if dish_equipment:
        return 1.0 if dish_equipment == equipment else EQUIPMENT_OTHER
    usual = equipment_cooks().get(equipment)
    return EQUIPMENT_MISSING if not usual or usual & set(dish_cooks) else EQUIPMENT_OTHER


def get_confidence(foods: list[dict], candidate: dict) -> float:
    """Оценить кандидата по компонентам (значения в [0, 1]).
    Для каждого разбора запроса с полным названием: похожесть названия (лучшая по name и names, см. ALTERNATIVE_NAME)
    x совпадение бренда x совпадение способа приготовления x совпадение оборудования (x spelling у разборов
    исправленного варианта запроса, см. rank); лучший разбор умножается
    на полноту данных блюда."""
    brand, cooks, equipment = candidate.get('brand'), candidate.get('cooks') or [], candidate.get('equipment')
    texts = [(candidate['name'], 1.0)] + [(text, ALTERNATIVE_NAME) for text in candidate.get('names', [])]
    names = [(words, weight) for text, weight in texts for words in dish_names(text, brand, tuple(cooks), equipment)]

    best = 0.0
    for food in foods:
        if food['confidence'] < 1:  # варианты с отброшенными словами нужны только для отбора кандидатов
            continue
        name = max(weight * name_similarity(split_name(food['name']), words) for words, weight in names)
        best = max(best, name * brand_factor(food['brand'], brand) * cook_factor(food['cook'], cooks)
                   * equipment_factor(food['equipment'], equipment, cooks) * food.get('spelling', 1.0))

    estimated = set(candidate.get('estimated', ()))
    data = sum(any(f'{section}.{key}' not in estimated for key in candidate.get(section) or ())
               for section in DATA_SECTIONS) / len(DATA_SECTIONS)
    return best * (1 - DATA_WEIGHT * (1 - data))


# ---------------------------------------------------------------------------
# Поиск
# ---------------------------------------------------------------------------


def rank(query: str) -> list[dict]:
    """Кандидаты с confidence, лучшие первыми (из равных - в порядке отбора). Разборы всех вариантов запроса
    (correct_spelling) вместе; у разборов не первого варианта - множитель spelling (SPELLING_VARIANT)."""
    foods = [{**food, 'spelling': SPELLING_VARIANT} if i else food
             for i, variant in enumerate(correct_spelling(query)) for food in parse_foods(variant)]
    candidates = retrieve_candidates(generate_subqueries(foods))

    for candidate in candidates:
        candidate['confidence'] = get_confidence(foods, candidate)

    return sorted(candidates, key=lambda candidate: -candidate['confidence'])


def search(query: str) -> dict | None:
    """Самое подходящее блюдо каталога (с confidence) или None, если ничего не нашлось."""
    candidates = rank(query)
    return candidates[0] if candidates else None
