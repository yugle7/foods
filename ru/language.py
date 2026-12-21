"""Русский язык поиска (search.LANG в сборке ru): начальные формы и служебные слова (pymorphy3), отрицания,
числа и падежи количества (единицы - units.json), транслитерация."""
from functools import lru_cache

import pymorphy3

MORPH = pymorphy3.MorphAnalyzer()

# Служебные слова (предлоги, союзы, частицы) в название не входят: «суп с грибами» = «грибы суп»
FUNCTION_POS = {'PREP', 'CONJ', 'PRCL'}

# Слова названий, которые pymorphy разбирает как служебные: «эль» - частица «ль», а «пиво эль» - не просто «пиво»
CONTENT_WORDS = {'эль'}

# Отрицания остаются при следующем слове: «кофе без сахара» -> "без сахар кофе", не "кофе сахар"
NEGATIONS = {'без', 'не'}

# Прилагательное с «без» - отрицание перед словом (normal_tokens): «безлактозное молоко» = «молоко без лактозы».
# {начало слова после «без»: слово}; «безе», «беззародышевая» - не отрицания
NEGATED_STEMS = {'лактоз': 'лактоза', 'глютен': 'глютен', 'алкогол': 'алкоголь', 'молоч': 'молоко', 'дрожжев': 'дрожжи'}

# «без X» в запросе выполняют блюда без аллергена X (search.free_from): {X в начальной форме: ключ из allergens}
FREE_FROM = {'лактоза': 'lactose', 'глютен': 'gluten', 'клейковина': 'gluten', 'молоко': 'cowsMilk', 'яйцо': 'eggs',
             'орех': 'treeNuts', 'арахис': 'peanuts', 'соя': 'soy', 'рыба': 'fish', 'мед': 'honey', 'кунжут': 'sesame',
             'горчица': 'mustard', 'сельдерей': 'celery', 'свинина': 'pork'}

# «без сахара» - блюда почти без добавленного сахара (search.free_from)
SUGAR_WORDS = {'сахар'}

# Назначение - тоже при следующем слове: «приправа для супа» -> "для суп приправа" - это приправа, а не суп
PURPOSE_WORDS = {'для'}

# Количество в запросе (search.parse_amount) - не часть названия: «200 г гречки», «2 яйца», «стакан молока».
# Числа словами (слова в начальной форме, см. lemma): «две ложки», «пара бананов», «полтора литра»
NUMBER_WORDS = {'один': 1, 'два': 2, 'три': 3, 'четыре': 4, 'пять': 5, 'шесть': 6, 'семь': 7, 'восемь': 8,
                'девять': 9, 'десять': 10, 'пара': 2, 'парочка': 2, 'полтора': 1.5, 'половина': 0.5, 'половинка': 0.5,
                'пол': 0.5, 'четверть': 0.25, 'треть': 1 / 3}

# Половина, слитная с единицей: «полстакана», «пол-литра», «поллитра», «полкило»
HALF_PREFIX = 'пол'

# Артиклей нет (в английском артикль после числа - часть количества: «half a cup»)
ARTICLES = set()

# Латиница в названиях каталога сравнивается с кириллицей запроса после транслитерации: «киндер» = kinder, «зеро» = zero
TRANSLIT = str.maketrans({
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
    'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h',
    'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya'})


@lru_cache(maxsize=100_000)
def lemma(token: str) -> str:
    """Начальная форма слова (лучший разбор), без «ё»: «жареные» -> «жареный»."""
    return MORPH.parse(token)[0].normal_form.replace('ё', 'е')


@lru_cache(maxsize=100_000)
def is_function_word(token: str) -> bool:
    """Служебное слово (лучший разбор, кроме CONTENT_WORDS): «с», «и», «для» - да; «3.2», «kfc», «грибами», «эль» - нет."""
    return token not in CONTENT_WORDS and MORPH.parse(token)[0].tag.POS in FUNCTION_POS


def is_preposition(token: str) -> bool:
    """Предлог (лучший разбор): «с», «в», «для» - да; «и», «так», «плюс» - нет."""
    return token not in CONTENT_WORDS and MORPH.parse(token)[0].tag.POS == 'PREP'


def is_known(token: str) -> bool:
    """Слово есть в словаре: его не исправляют как опечатку («вкусный»)."""
    return MORPH.word_is_known(token)


def normal_tokens(tokens: list[str]) -> list[str]:
    """Токены названия и запроса в общем виде: прилагательное с «без» - отрицание перед словом (NEGATED_STEMS):
    «безлактозное» -> «без», «лактоза»; остальные - как есть."""
    normal = []
    for token in tokens:
        stem = next((stem for stem in NEGATED_STEMS if token.startswith('без' + stem)), None)
        normal += ['без', NEGATED_STEMS[stem]] if stem else [token]
    return normal


def is_measured(tokens: list[str], i: int) -> bool:
    """За единицей без числа (токен i) - то, что она измеряет, в родительном падеже: «ломтик хлеба», «стакан молока»;
    но не «яблочные дольки», «ананас кусочки», «дольки в кожуре» - это названия («в» - и сокращение в любом падеже)."""
    return (i + 1 < len(tokens) and not is_function_word(tokens[i + 1])
            and any(parse.tag.case == 'gent' for parse in MORPH.parse(tokens[i + 1])))


def is_counted(number: float, tokens: list[str], i: int) -> bool:
    """Слово после числа (токен i) - то, что считают: падеж по числу - «1 яйцо», «2 яйца», «5 яиц», «пол яблока»;
    у слова без единственного числа после 2-4 - и именительный: «3 тефтели»; но не «5 творог» (творог 5%)."""
    n = int(number)
    whole = number == n
    one = whole and n % 10 == 1 and n % 100 != 11
    few = whole and n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    cases = {'nomn', 'accs'} if one else {'gent'}
    return any(parse.tag.case in cases or few and 'Pltm' in parse.tag and parse.tag.case in ('nomn', 'accs')
               for parse in MORPH.parse(tokens[i]))
