import heapq
import json
import pickle
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from itertools import combinations, islice, product
from pathlib import Path

from rapidfuzz import fuzz, process
from rapidfuzz.distance import OSA

import language as LANG

# ---------------------------------------------------------------------------
# Язык и данные
# ---------------------------------------------------------------------------

# Правила языка (начальные формы, служебные слова, отрицания, числа) - модуль language: {язык}/language.py, папку
# языка в путь импорта добавляют build.py и benchmark.py по аргументу, тесты языка запускаются из нее; в архиве
# облачной функции (build.py) - language.py рядом с search.py. Рядом с правилами - папка data: таблицы фраз
# (brands.json, cooks.json, equipment.json, units.json, colloquial.json) и каталог catalog.pickle - блюда с индексом
# и словами названий, его собирает build.py. Таблицы, общие для языков (preps.json), - в папке data рядом
# с search.py; в архиве это та же папка data
DATA = Path(LANG.__file__).parent / 'data'
SHARED = Path(__file__).parent / 'data'
CATALOG = DATA / 'catalog.pickle'

# ---------------------------------------------------------------------------
# Параметры алгоритма
# ---------------------------------------------------------------------------

# Ключи поиска (подзапросы) - сочетания полей разбора запроса - и их вес: чем больше полей совпало, тем выше.
# Способ приготовления в ключе - общий (prep, см. PREPS): «жаренная на масле курица» находит и просто жареную.
# Бренд без названия - только для запроса из одного бренда («pringles», «ред булл»): блюдо бренда с любым названием
CONFIDENCE = {
    ('brand',): 0.5,
    ('name',): 0.7,
    ('name', 'prep'): 0.8,
    ('name', 'brand'): 0.9,
    ('name', 'prep', 'brand'): 1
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

# Совпадение с альтернативным названием (names) чуть хуже, чем с основным (name): «молоко» -> «молоко», а не
# «коровье молоко» (у него в names «молоко»), но лучше основного с лишним брендом (BRAND_EXTRA): «горошек» -> «зеленый
# горошек» (в names «горошек»), а не «горошек» bonduelle. Ближе к 1 - обходит основное у блюда с этапом или неполными
# данными: «индейка» -> сырое «мясо индейки»
ALTERNATIVE_NAME = 0.96

# Слово только из назначения блюда (LANG.PURPOSE_WORDS) засчитывается этой долей: «суп» ~ «приправа для супа» -
# слабо, «приправа суп» -> «приправа для супа», а не «приправа»
PURPOSE_WORD = 0.3

# Слово с опечаткой засчитывается долей похожести (rapidfuzz), если она не меньше порога и первые буквы совпадают:
# «грутка» ~ «грудка» (0.83), но не «калина» ~ «малина». Числа и отрицания - только точно: «3.2» != «2.5»
FUZZY_MIN = 0.8

# Множители, если бренд не совпал: в запросе бренд, у блюда другой / бренда нет; в запросе бренда нет, у блюда есть.
# Без бренда в запросе одноименная запись без бренда первая (BRAND_EXTRA меньше этапов и полноты данных, см.
# DATA_WEIGHT), а общей записи с другим названием нужно то же название в names (см. ALTERNATIVE_NAME): «латте».
# Сильнее не снижать: длинные названия без бренда обходят точные - «вареники с творогом» -> «вареники от ильиной...»
BRAND_OTHER = 0.3
BRAND_MISSING = 0.5
BRAND_EXTRA = 0.95

# То же для способа приготовления: у блюда этап с тем же общим способом (prep, см. PREPS: «жареное на масле»
# на «жареное») / другие этапы / этапов нет. В запросе способа нет, у блюда есть - лучше
# готовое к еде: исходное состояние (PLAIN_COOKS: свежее, сырое) готового как есть продукта - свежие овощи,
# фрукты, зелень / другие этапы / исходное состояние продукта, который едят приготовленным (raw_food: мясо, рыба,
# крупы). Из одноименных записей, которые отличаются только этапами: «помидор» -> свежий, а не вяленый или жареный,
# «камбала» -> вареная, а не сырая, «пшено» -> вареное
COOK_PREP = 0.85
COOK_OTHER = 0.5
COOK_MISSING = 0.7
COOK_PLAIN = 0.99
COOK_EXTRA = 0.98
COOK_RAW = 0.97
PLAIN_COOKS = {'fresh', 'raw'}

# Продукт, который едят приготовленным (по составу в 100 г): мясо, рыба, морепродукты, яйца - белка не меньше
# RAW_PROTEIN г и не меньше RAW_PROTEIN_SHARE энергии (не шпинат: 3 г); сухие крупы, бобовые, макароны, мука - воды
# не больше DRY_WATER г при жире не больше DRY_FAT г (не орехи и не финики)
RAW_PROTEIN = 9
RAW_PROTEIN_SHARE = 0.3
DRY_WATER = 15
DRY_FAT = 15

# То же для оборудования (в чем готовили: духовка, гриль, мультиварка): у блюда другое оборудование или его нет,
# а этапов нет или они не те, что с этим оборудованием бывают в каталоге (сырая или вареная курица на «курицу
# в духовке»); у блюда оборудования нет, но этапы обычные для него (запеченая курица); в запросе оборудования нет,
# у блюда есть
EQUIPMENT_OTHER = 0.8
EQUIPMENT_MISSING = 0.95
EQUIPMENT_EXTRA = 0.99

# «без X» запроса выполняется данными блюда (free_from) и засчитывается долей FREE_FROM_WORD, даже если в названии
# этих слов нет: аллергена X нет в allergens (LANG.FREE_FROM) или, для «без сахара» (LANG.SUGAR_WORDS), добавленного
# сахара (nutrients.free_sugar) не больше SUGAR_FREE г в 100 г. «кола без сахара» -> «кола лайт»; названное в блюде
# лучше: «молоко без лактозы» -> безлактозное молоко, а не кокосовое
SUGAR_FREE = 0.5
FREE_FROM_WORD = 0.9
UNKNOWN = 0.001  # значение «неизвестно» в данных каталога

# Из одинаковых блюд лучше то, где есть все разделы данных: без витаминов и минералов - до 2% меньше.
# Раздел только из оценок (поля из списка блюда estimated) не считается. Меньше BRAND_EXTRA вместе с этапами
# (COOK_*): в запросе бренда нет - одноименная запись без бренда первая, даже с неполными данными
DATA_SECTIONS = ('nutrients', 'vitamins', 'minerals')
DATA_WEIGHT = 0.02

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


# Слова, которые остаются при следующем слове: отрицания и назначение
ATTACHED_WORDS = LANG.NEGATIONS | LANG.PURPOSE_WORDS


def name_words(tokens: list[str]) -> list[str]:
    """Слова названия: начальные формы без служебных слов и повторов (числительные - цифрами, LANG.NUMERALS),
    отрицание и назначение при следующем слове, по алфавиту. «кофе без сахара» -> ["без сахар", "кофе"];
    «приправа для супа» -> ["для суп", "приправа"]; «торт три шоколада» -> ["3", "торт", "шоколад"]."""
    words, attached = set(), ''
    for token in tokens:
        if token in ATTACHED_WORDS:
            attached = token + ' '
        elif not LANG.is_function_word(token):
            lemma = LANG.lemma(token)
            words.add(attached + LANG.NUMERALS.get(lemma, lemma))
            attached = ''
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
    smallest = max(len(words) - NAME_MAX_DROPPED, 1)
    return {' '.join(combination): size / len(words)
            for size in range(len(words), smallest - 1, -1) for combination in combinations(words, size)}


# ---------------------------------------------------------------------------
# Разбор запроса
# ---------------------------------------------------------------------------


def read_table(name: str) -> dict:
    return json.loads((DATA / f'{name}.json').read_text(encoding='utf-8'))


def lemma_table(name: str) -> dict:
    """Таблица языка с фразами в начальной форме: {слова фразы в начальной форме: значение}."""
    return {' '.join(map(LANG.lemma, tokenize(phrase))): value for phrase, value in read_table(name).items()}


# Бренды запроса: {слова бренда: ключ бренда каталога}; фразы файла - в токенах запроса (см. tokenize).
# Бренды, этапы, оборудование и аллергены каталога - ключи camelCase, общие для языков: перевод - в приложении
BRANDS = {' '.join(tokenize(phrase)): brand for phrase, brand in read_table('brands').items()}
BRAND_WORDS = {word for phrase in BRANDS for word in phrase.split()}

# Способы приготовления запроса: {фраза: один этап из cooks каталога}; фразы файла - в любой форме:
# «жареная», «жареные» -> "жареный": "fried"; «на пару» -> "на пара": "steamed"
COOKS = lemma_table('cooks')

# Общий способ этапа (prep) - ключ camelCase, общий для языков: {этап: prep}; общий этап - сам себе prep:
# "ovenBaked": "baked", "baked": "baked". Не способы приготовления (сухое вино, пастеризованное) - сами по себе
PREPS = json.loads((SHARED / 'preps.json').read_text(encoding='utf-8'))

# Оборудование запроса - так же: {фраза: equipment каталога}; «в духовке» -> "в духовка": "oven".
# Способ и оборудование - разные фразы: «жареная на гриле» -> fried + grill
EQUIPMENT = lemma_table('equipment')

# Единицы количества запроса - так же: {фраза: единица}; «стакана» -> "стакан": "cup", «ч. л.» -> "ч л": "tsp"
UNITS = lemma_table('units')
UNIT_WORDS_MAX = max(len(phrase.split()) for phrase in UNITS)

# Разговорные слова запроса: {слово как в файле и в начальной форме: обычное название}; заменяются, как исправленная
# опечатка (correct_word): «пельмешки» -> «пельмени», «чайку» -> «чай»
COLLOQUIAL = {form: name for word, name in read_table('colloquial').items() for form in (word, LANG.lemma(word))}


def find_phrases(words: list[str], table: dict) -> list:
    """Найти фразы таблицы в словах (слова фразы подряд и целиком).
    Список пар (set индексов слов фразы, значение из таблицы), первая - «ничего» (set(), None)."""
    found = [(set(), None)]
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            value = table.get(' '.join(words[start:end]))
            if value:
                found.append((set(range(start, end)), value))
    return found


def find_brands(tokens: list[str]) -> list:
    """Бренды в токенах запроса (как в каталоге), без лемматизации: «лейс» -> lays. Формат - как в find_phrases."""
    return find_phrases(tokens, BRANDS)


def find_cooks(tokens: list[str]) -> list:
    """Способы приготовления в токенах запроса (этап из cooks каталога), слова в любой форме: «жареная» -> fried."""
    return find_phrases(list(map(LANG.lemma, tokens)), COOKS)


def find_equipment(tokens: list[str]) -> list:
    """Оборудование в токенах запроса (equipment каталога), слова в любой форме: «в мультиварке» -> мультиварка."""
    return find_phrases(list(map(LANG.lemma, tokens)), EQUIPMENT)


# Количество: токены запроса до normalize - числа (дробные, «1/2»), слова и % (число с % - часть названия)
AMOUNT_TOKEN_RE = re.compile(r'\d+(?:[.,]\d+)?(?:/\d+)?|[^\W\d_]+|%')

# Единицы ответа: кг, л, унции и фунты - в г и мл
UNIT_SCALE = {'kg': ('g', 1000), 'l': ('ml', 1000), 'oz': ('g', 28.35), 'lb': ('g', 453.6), 'fl oz': ('ml', 29.57)}

# Вес единицы у блюда - первое из полей sizes, какое у него есть (вес в граммах). Миллилитры - по плотности:
# sizes.cup - вес стакана в CUP_ML мл, без него - как у воды. Штука (piece) - целое: яйцо, банан, курица; без piece -
# порция (middle): «2 борща», «3 сырника»; у мелких блюд, у которых порция - несколько штук, свой piece: пельмень.
# Кусок (chunk) - часть: свой вес куска (у курицы кусок - не ломтик), ломоть, piece или порция, если они не тяжелее
# CHUNK_MAX (тяжелее - это целое: тушка курицы 1500 г, буханка 600 г); ломтик и долька (slice) и горсть (handful) -
# только свой вес: piece апельсина - целый апельсин. Упаковка (pack) - свой вес (типичная упаковка у фасованных
# продуктов: молоко, творог, крупы, консервы), без него - большая порция (large), самое близкое к упаковке из других
# полей (на 38 запросах с известным весом упаковки до своего pack: large - 23 верно и 8 неверно, стакан (cup) - 17
# и 16, остальные хуже). Бокал (glass) - свой вес (бокал вина 150 г, пивной 500 г), без него - стакан: «бокал сока».
# Нет веса - None
UNIT_SIZES = {'piece': ('piece', 'middle'), 'chunk': ('chunk', 'slice', 'piece', 'middle'), 'slice': ('slice',),
              'portion': ('middle', 'medium'), 'cup': ('cup',), 'glass': ('glass', 'cup'), 'tbsp': ('tbsp',),
              'tsp': ('tsp',), 'plate': ('plate', 'middle'), 'pack': ('pack', 'large'), 'handful': ('handful',)}
CHUNK_MAX = 400
CUP_ML = 240

# Целое число в конце запроса - штуки («яйца 2», «пицца 4»), если оно от 1 до COUNT_MAX: штук обычно немного,
# а «гречка 200» - скорее граммы (такое число, как и 0 - «кола 0», - остается в названии)
COUNT_MAX = 20


def number_value(token: str) -> float | None:
    """Число запроса: «200», «0,5», «1/2» или словом (LANG.NUMBER_WORDS): «две», «полтора»; иначе None."""
    if not token[0].isdigit():
        return LANG.NUMBER_WORDS.get(LANG.lemma(token))
    top, _, bottom = token.replace(',', '.').partition('/')
    if not bottom:
        return float(top)
    return float(top) / int(bottom) if int(bottom) else None


def find_unit(words: list[str], start: int) -> tuple[int, str | None]:
    """Единица, которая начинается словом start: (число ее слов, единица) - длинная фраза первой («столовая ложка»)
    или (0, None)."""
    for end in range(min(len(words), start + UNIT_WORDS_MAX), start, -1):
        unit = UNITS.get(' '.join(map(LANG.lemma, words[start:end])))
        if unit:
            return end - start, unit
    return 0, None


def amount_text(text: str) -> str:
    """Текст для разбора количества: «Ёлка 1⁄2» -> «елка 1/2»."""
    return unicodedata.normalize('NFKC', text).lower().replace('ё', 'е').replace('⁄', '/')


@lru_cache(maxsize=None)
def numbered_names() -> set[str]:
    """Первые два слова названий каталога, которые начинаются числом: «8 grain» (8 grain buns), «9 унцевый»."""
    found = set()
    for food in load_foods()[0]:
        for name in [food['name'], *food.get('names', [])]:
            words = AMOUNT_TOKEN_RE.findall(amount_text(name))
            if words and (words[0][0].isdigit() or words[0] in LANG.NUMBER_WORDS):
                found.add(' '.join(words[:2]))
    return found


@lru_cache(maxsize=None)
def numbered_ends() -> set[str]:
    """Пары «слово число» из названий каталога, в которых число - часть названия, а не счет следующего слова:
    в конце названия, перед %, служебным словом или словом, которое оно не считает (LANG.is_counted). Слово -
    в начальной форме: «балтика 3» (пиво балтика 3 классическое), «творог 5» (творог 5%), «в 1» (кофе 3 в 1);
    но не «пицца 4» (пицца 4 сыра - четыре сыра)."""
    found = set()
    for food in load_foods()[0]:
        for name in [food['name'], *food.get('names', [])]:
            words = AMOUNT_TOKEN_RE.findall(amount_text(name))
            for i in range(1, len(words)):
                if (words[i][0].isdigit() and words[i - 1].isalpha()
                        and (i + 1 == len(words) or not words[i + 1].isalpha() or LANG.is_function_word(words[i + 1])
                             or not LANG.is_counted(number_value(words[i]), words, i + 1))):
                    found.add(f'{LANG.lemma(words[i - 1])} {words[i]}')
    return found


def in_brand(words: list[str], i: int) -> bool:
    """Слово i - часть бренда, который есть в словах: «4» в «4 сезона овощи», «штучка» в «пельмени горячая штучка»."""
    text = f" {' '.join(words)} "
    return words[i] in BRAND_WORDS and any(f' {phrase} ' in text for phrase in BRANDS if words[i] in phrase.split())


def word_end(text: str, matches: list, i: int) -> int:
    """Последний токен слова через дефис, начиная с токена i: «хот-дог» - «дог» (склоняется последняя часть)."""
    while i + 1 < len(matches) and text[matches[i].end():matches[i + 1].start()] == '-':
        i += 1
    return i


def amount_at(text: str, matches: list, words: list[str], i: int) -> tuple | None:
    """Количество, которое начинается словом i: (начало, конец, число, единица) - число None у единицы без числа
    (см. parse_amount) - или None."""
    word, number = words[i], number_value(words[i])
    if number is not None:
        next_word = words[i + 1] if i + 1 < len(words) else ''
        if next_word == '%':
            return None
        after = i + 1 + (next_word in LANG.ARTICLES)  # артикль - часть количества: «half a cup», «half an apple»
        size, unit = find_unit(words, after)
        if unit:
            return i, after + size, number, unit
        if (i == 0 and after < len(words) and words[after].isalpha() and matches[0].end() < matches[1].start()
                and not LANG.is_function_word(words[after])
                and LANG.is_counted(number, words, word_end(text, matches, after))
                and not in_brand(words, 0) and ' '.join(words[:2]) not in numbered_names()):
            return 0, after, number, 'piece'
        if (i and i + 1 == len(words) and word.isdigit() and 1 <= number <= COUNT_MAX and words[i - 1].isalpha()
                and text[matches[i - 1].end():matches[i].start()].isspace() and not LANG.is_function_word(words[i - 1])
                and not in_brand(words, i)  # слово перед числом - и с опечаткой: «куица 2» - курица 2 категория
                and not any(f'{LANG.lemma(form)} {word}' in numbered_ends()
                            for form in {words[i - 1], *correct_word(words[i - 1])})):
            return i, i + 1, number, 'piece'
    half = LANG.HALF_PREFIX
    if half and word.startswith(half) and len(word) > len(half):
        unit = find_unit([word[len(half):]], 0)[1]
        if unit:
            return i, i + 1, 0.5, unit
    size, unit = find_unit(words, i)
    if (unit and len(word) >= 3 and word.isalpha() and LANG.is_measured(words, i + size - 1)
            and text[matches[i + size - 1].end():matches[i + size].start()].isspace()  # не «кусочки, мягкое»
            and (not i or words[i - 1] in LANG.ARTICLES or not LANG.is_function_word(words[i - 1]))  # «и кусочками»
            and not in_brand(words, i)):
        return i, i + size, None, unit
    return None


def parse_amount(query: str) -> tuple[str, dict | None]:
    """Количество в запросе (первое): запрос без него и {'value': число, 'unit': единица units.json} или None.
    - число с единицей до или после названия: «200 г гречки», «гречка 200г», «2 стакана молока», «полстакана»;
    - единица без числа перед тем, что она измеряет (LANG.is_measured), - одна: «стакан молока», «кусок пиццы»;
    - число в начале запроса перед тем, что считают (LANG.is_counted), - штуки: «2 яйца», «пара бананов»;
    - целое число в конце запроса (от 1 до COUNT_MAX) - тоже штуки: «яйца 2», «пицца 4».
    Остальные числа - часть названия: с % («кефир 2%»), в конце, если в каталоге оно - часть названия после того же
    слова (numbered_ends: «балтика 3», «творог 5», «кофе 3 в 1»), слитные со словом («7up»), в начале или в конце
    бренда («4 сезона») или названия каталога («8 grain buns»), перед словом не в том падеже («5 творог»). Единица и
    число после предлога - количество другого: «печенье с кусочками шоколада», «чай с двумя ложками сахара». Единица
    без числа - только если в запросе нет числа с единицей: «ломтики филе 50 г» - 50 г."""
    text = amount_text(query)
    matches = list(AMOUNT_TOKEN_RE.finditer(text))
    words = [match[0] for match in matches]
    other = 0  # конец количества другого (после предлога): его слова - не количество
    alone = None  # первая единица без числа
    for i in range(len(words)):
        found = i >= other and amount_at(text, matches, words, i)
        if not found:
            continue
        start, end, value, unit = found
        if value is None and alone:
            continue
        if start and LANG.is_preposition(words[start - 1]):
            other = end
            continue
        rest = text[:matches[start].start()] + ' ' + text[matches[end - 1].end():]
        if value is not None:
            return rest, {'value': value, 'unit': unit}
        alone = rest, {'value': 1, 'unit': unit}
    return alone or (query, None)


def amount_of(amount: dict, food: dict) -> dict:
    """Количество для ответа: {'value', 'unit', 'grams'} - кг и л в г и мл (UNIT_SCALE), вес в граммах - по sizes
    блюда (UNIT_SIZES, CUP_ML) или None, если веса единицы у блюда нет."""
    unit, scale = UNIT_SCALE.get(amount['unit'], (amount['unit'], 1))
    value = amount['value'] * scale
    sizes = food.get('sizes', {})
    if unit == 'g':
        grams = value
    elif unit == 'ml':
        grams = value * sizes.get('cup', CUP_ML) / CUP_ML
    else:
        grams = next((value * sizes[key] for key in UNIT_SIZES[unit]
                      if key in sizes and (unit != 'chunk' or sizes[key] <= CHUNK_MAX)), None)
    value = int(value) if value == int(value) else round(value, 3)
    return {'value': value, 'unit': unit, 'grams': None if grams is None else round(grams, 1)}


def correct_word(token: str) -> list[str]:
    """Варианты слова запроса, лучший первым (см. SPELLING_*): обычное название разговорного слова (COLLOQUIAL),
    исправления опечатки или слово как есть. «толты» -> ["торт", "тост", "тосты"]; слово словаря остается первым:
    «поник» -> ["поник", "пончик"]; разговорное слово - тоже, если оно есть в названиях каталога:
    «пельмешки» -> ["пельмени"], «котлетки» -> ["котлетки", "котлета"]."""
    index = load_foods()[1]
    in_catalog = token in index or LANG.lemma(token) in index
    colloquial = COLLOQUIAL.get(token) or COLLOQUIAL.get(LANG.lemma(token))
    if colloquial:
        return [token, colloquial] if in_catalog else [colloquial]
    if (in_catalog or not token.isalpha() or len(token) < 4 or token in BRAND_WORDS
            or LANG.lemma(token) in LANG.NUMERALS):
        return [token]
    known = LANG.is_known(token)
    forms = [[token, LANG.lemma(token)]]
    if LANG.TRANSLIT:
        forms.append([token.translate(LANG.TRANSLIT)])  # латиница - если не нашлось кириллицей
    for group in forms:
        words = closest_words(group, known)
        if words:
            return ([token] if known else []) + words
    return [token]


def closest_words(forms: list[str], known: bool) -> list[str]:
    """Слова названий каталога на ту же букву с наименьшим числом правок до одной из форм слова (см. SPELLING_*):
    не больше SPELLING_WORDS, из равных - самые частые."""
    vocabulary = load_foods()[2]
    # (правки, слово короче набранного, место по частоте): буквы чаще пропускают, чем добавляют лишние
    matches = sorted((edits, len(word) < len(form), place, word)
                     for form in forms
                     for word, edits, place in process.extract(
                         form, vocabulary.get(form[0], []), scorer=OSA.distance, limit=10,
                         score_cutoff=SPELLING_KNOWN_EDITS if known else round(len(form) * SPELLING_EDITS)))
    best = [word for edits, *_, word in matches if edits == matches[0][0]]
    return list(dict.fromkeys(best))[:SPELLING_WORDS]


def correct_spelling(query: str) -> list[str]:
    """Варианты запроса с исправленными опечатками, лучший первым (см. SPELLING_*):
    «гричка на воде» -> ["гречка на воде"]; «хлеб толты» -> ["хлеб торт", "хлеб тост", "хлеб тосты"]."""
    words = [correct_word(token) for token in tokenize(query)]
    return [' '.join(variant) for variant in islice(product(*words), SPELLING_VARIANTS)]


def parse_foods(query: str) -> list[dict]:
    """Разобрать запрос: все сочетания найденных бренда, способа приготовления и оборудования (их слова
    не пересекаются), из остальных слов - варианты названия (compile_names). Запрос из одного бренда и/или способа
    («кока кола») дает пустое название: для отбора кандидатов оно не годится, но нужно get_confidence."""
    tokens = tokenize(query)
    cooks, equipments = find_cooks(tokens), find_equipment(tokens)
    foods = []
    for brand_span, brand in find_brands(tokens):
        for cook_span, cook in cooks:
            for equipment_span, equipment in equipments:
                if brand_span & cook_span or (brand_span | cook_span) & equipment_span:
                    continue
                used = brand_span | cook_span | equipment_span
                rest = [token for index, token in enumerate(tokens) if index not in used]
                for name, confidence in (compile_names(rest) or {'': 1.0}).items():
                    foods.append({'name': name, 'brand': brand, 'cook': cook, 'equipment': equipment,
                                  'confidence': confidence})
    return foods


def subquery_keys(name: str, cook: str | None, brand: str | None):
    """Ключи поиска из названия, общего способа этапа cook (PREPS) и бренда с весами CONFIDENCE (ключи с пустыми
    полями пропускаются, ключи без названия - только при пустом названии): "грудка куриный", 0.7;
    "грудка куриный fried", 0.8 (и для cook "friedInOil"); ..."""
    fields = {'name': name, 'prep': PREPS.get(cook), 'brand': brand}
    for keys, confidence in CONFIDENCE.items():
        if all(fields[key] for key in keys) and ('name' in keys or not name):
            yield ' '.join(fields[key] for key in keys), confidence


def generate_subqueries(foods: list[dict]) -> dict:
    """Подзапросы {ключ: вес}: вес = confidence разбора x вес CONFIDENCE ключа (лучший из разборов)."""
    subqueries = {}
    for food in foods:
        for key, confidence in subquery_keys(food['name'], food['cook'], food['brand']):
            subqueries[key] = max(subqueries.get(key, 0), food['confidence'] * confidence)
    return subqueries


# ---------------------------------------------------------------------------
# Отбор кандидатов
# ---------------------------------------------------------------------------


@lru_cache(maxsize=None)
def load_foods() -> tuple:
    """Каталог, один раз на процесс (~0.2 с): блюда, их индекс {ключ: [(номер блюда, вес ключа у блюда)]} с ключами
    как в generate_subqueries и слова названий для исправления опечаток {первая буква: [слова, начиная с частых]}."""
    return pickle.loads(CATALOG.read_bytes())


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
    """Слова названия из строки parse_foods (отрицание и назначение - вместе со словом):
    "без сахар кофе" -> ["без сахар", "кофе"]."""
    words = []
    for word in name.split():
        if words and words[-1] in ATTACHED_WORDS:
            words[-1] += ' ' + word
        else:
            words.append(word)
    return words


@lru_cache(maxsize=100_000)
def dish_names(text: str, brand: str | None, cooks: tuple, equipment: str | None = None) -> tuple:
    """Слова названия блюда (как в name_words): все и без слов его собственных бренда, этапов приготовления
    и оборудования. «жареная куриная грудка» с cooks ("fried",) -> ({"грудка", "жареный", "куриный"},
    {"грудка", "куриный"}); «курица-гриль» с оборудованием grill -> ({"гриль", "курица"}, {"курица"})."""
    tokens = tokenize(text)
    own = set()
    for span, cook in find_cooks(tokens):
        if cook in cooks:
            own |= span
    for span, found in find_equipment(tokens):
        if found == equipment:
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
    (a_head, _, a_word), (b_head, _, b_word) = a.partition(' '), b.partition(' ')
    a_purpose, b_purpose = a_head in LANG.PURPOSE_WORDS, b_head in LANG.PURPOSE_WORDS
    if a_purpose != b_purpose:  # слово только из назначения: «суп» и «для суп»
        return PURPOSE_WORD * word_similarity(a_word if a_purpose else a, b_word if b_purpose else b)
    if not (a.isalpha() and b.isalpha()) or a[0] != b[0] or a in BRAND_WORDS or b in BRAND_WORDS:
        return 0.0
    similarity = fuzz.ratio(a, b) / 100
    return similarity if similarity >= FUZZY_MIN else 0.0


def name_similarity(query: list[str], dish: frozenset, free: frozenset = frozenset()) -> float:
    """F-мера слов запроса и блюда: полнота - доля найденных слов запроса (слова free - «без X», которые блюдо
    выполняет по данным, см. free_from, - не меньше FREE_FROM_WORD), точность - доля нужных слов блюда.
    Пустое с пустым - 1: запрос из одного бренда («кока кола») и блюдо, название которого - только этот бренд;
    пустой запрос с названием - EMPTY_NAME: «pringles» и «barbecue chips» бренда pringles."""
    if not query:
        return EMPTY_NAME if dish else 1.0
    if not dish:
        return 0.0
    recall = sum(max(max(word_similarity(q, d) for d in dish), FREE_FROM_WORD if q in free else 0.0)
                 for q in query) / len(query)
    precision = sum(max(word_similarity(q, d) for q in query) for d in dish) / len(dish)
    return f_score(precision, recall)


def free_from(word: str, food: dict) -> bool:
    """Слово запроса «без X» выполняется данными блюда (см. LANG.FREE_FROM, SUGAR_FREE): «без лактоза» - у блюда
    без лактозы в allergens, «без сахар» - у блюда с free_sugar не больше SUGAR_FREE."""
    negation, _, what = word.partition(' ')
    if negation not in LANG.NEGATIONS:
        return False
    if what in LANG.FREE_FROM:
        return LANG.FREE_FROM[what] not in food.get('allergens', ())
    sugar = food.get('nutrients', {}).get('free_sugar')
    return what in LANG.SUGAR_WORDS and sugar not in (None, UNKNOWN) and sugar <= SUGAR_FREE


def brand_factor(brand: str | None, dish_brand: str | None) -> float:
    """Совпадение бренда разбора запроса и блюда (см. BRAND_*)."""
    if brand:
        return 1.0 if dish_brand == brand else BRAND_OTHER if dish_brand else BRAND_MISSING
    return BRAND_EXTRA if dish_brand else 1.0


def raw_food(nutrients: dict) -> bool:
    """Продукт едят приготовленным (см. RAW_PROTEIN, DRY_WATER): сырая камбала, пшено - да, помидор, орехи - нет."""
    protein, water = nutrients.get('protein', 0), nutrients.get('water')
    return (protein >= RAW_PROTEIN and protein * 4 >= RAW_PROTEIN_SHARE * nutrients.get('energy', 0)
            or water is not None and water <= DRY_WATER and nutrients.get('fat', 0) <= DRY_FAT)


def cook_factor(cook: str | None, dish_cooks: list, raw: bool = False) -> float:
    """Совпадение способа приготовления разбора запроса с одним из этапов блюда - этапа или его общего способа
    (PREPS, см. COOK_*); raw - продукт едят приготовленным (raw_food). Без способа в запросе исходное состояние
    вместе с другими этапами (свежее и замороженное) - COOK_EXTRA."""
    if cook:
        if cook in dish_cooks:
            return 1.0
        return COOK_PREP if PREPS[cook] in {PREPS[dish_cook] for dish_cook in dish_cooks} else \
            COOK_OTHER if dish_cooks else COOK_MISSING
    if not dish_cooks:
        return 1.0
    if set(dish_cooks) <= PLAIN_COOKS:
        return COOK_RAW if raw else COOK_PLAIN
    return COOK_EXTRA


@lru_cache(maxsize=None)
def equipment_cooks() -> dict:
    """Обычные этапы оборудования - те, с которыми оно встречается в каталоге: {"oven": {"ovenBaked", ...}}."""
    usual = defaultdict(set)
    for food in load_foods()[0]:
        if 'equipment' in food:
            usual[food['equipment']].update(food.get('cooks', []))
    return usual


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
    Для каждого разбора запроса с полным названием: похожесть названия (лучшая по name и names, см. ALTERNATIVE_NAME;
    «без X», которые блюдо выполняет по данным, - найдены, см. free_from)
    x совпадение бренда x совпадение способа приготовления x совпадение оборудования (x spelling у разборов
    исправленного варианта запроса, см. rank); лучший разбор умножается
    на полноту данных блюда."""
    brand, cooks, equipment = candidate.get('brand'), candidate.get('cooks', []), candidate.get('equipment')
    raw = raw_food(candidate.get('nutrients', {}))
    texts = [(candidate['name'], 1.0)] + [(text, ALTERNATIVE_NAME) for text in candidate.get('names', [])]
    names = [(words, weight) for text, weight in texts for words in dish_names(text, brand, tuple(cooks), equipment)]

    best = 0.0
    for food in foods:
        if food['confidence'] < 1:  # варианты с отброшенными словами нужны только для отбора кандидатов
            continue
        query = split_name(food['name'])
        free = frozenset(word for word in query if free_from(word, candidate))
        name = max(weight * name_similarity(query, words, free) for words, weight in names)
        best = max(best, name * brand_factor(food['brand'], brand) * cook_factor(food['cook'], cooks, raw)
                   * equipment_factor(food['equipment'], equipment, cooks) * food.get('spelling', 1.0))

    estimated = set(candidate.get('estimated', ()))
    data = sum(any(f'{section}.{key}' not in estimated for key in candidate.get(section, ()))
               for section in DATA_SECTIONS) / len(DATA_SECTIONS)
    return best * (1 - DATA_WEIGHT * (1 - data))


# ---------------------------------------------------------------------------
# Поиск
# ---------------------------------------------------------------------------


def rank(query: str) -> list[dict]:
    """Кандидаты с confidence, лучшие первыми (из равных - в порядке отбора). Количество (parse_amount) в название
    не входит и уверенность не снижает. Разборы всех вариантов запроса (correct_spelling) вместе; у разборов
    не первого варианта - множитель spelling (SPELLING_VARIANT)."""
    query = parse_amount(query)[0]
    foods = [{**food, 'spelling': SPELLING_VARIANT} if i else food
             for i, variant in enumerate(correct_spelling(query)) for food in parse_foods(variant)]
    candidates = retrieve_candidates(generate_subqueries(foods))
    for candidate in candidates:
        candidate['confidence'] = get_confidence(foods, candidate)
    return sorted(candidates, key=lambda candidate: -candidate['confidence'])


def search(query: str) -> dict | None:
    """Самое подходящее блюдо каталога (с confidence и, если в запросе есть количество, amount - см. amount_of)
    или None, если ничего не нашлось."""
    candidates = rank(query)
    if not candidates:
        return None
    food, amount = candidates[0], parse_amount(query)[1]
    if amount:
        food['amount'] = amount_of(amount, food)
    return food
