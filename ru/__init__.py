"""Русский язык поиска (search.LANG при LANGUAGE=ru): начальные формы и служебные слова (pymorphy3), отрицания,
порции, транслитерация."""
from functools import lru_cache

import pymorphy3

MORPH = pymorphy3.MorphAnalyzer()

# Служебные слова (предлоги, союзы, частицы) в название не входят: «суп с грибами» = «грибы суп»
FUNCTION_POS = {'PREP', 'CONJ', 'PRCL'}

# Отрицания остаются при следующем слове: «кофе без сахара» -> "без сахар кофе", не "кофе сахар"
NEGATIONS = {'без', 'не'}

# Порции и посуда перед словом в родительном падеже - не часть названия: «стакан молока», «тарелка борща» -> молоко,
# борщ; но «яблочные дольки», «ананас кусочки» - название (слова в начальной форме, см. lemma). Число с единицей
# («100 г», «2 штуки») приложение убирает до вызова функции, здесь - число перед порцией: «2 стакана молока»
SERVING_WORDS = {'порция', 'тарелка', 'стакан', 'чашка', 'кружка', 'ложка', 'кусок', 'кусочек', 'ломтик', 'долька',
                 'миска', 'пачка', 'упаковка', 'банк', 'бутылка', 'горсть'}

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
    """Служебное слово (лучший разбор): «с», «и», «для» - да; «3.2», «kfc», «грибами» - нет."""
    return MORPH.parse(token)[0].tag.POS in FUNCTION_POS


def is_known(token: str) -> bool:
    """Слово есть в словаре: его не исправляют как опечатку («вкусный»)."""
    return MORPH.word_is_known(token)


def normal_tokens(tokens: list[str]) -> list[str]:
    """Токены названия и запроса в общем виде - в русском как есть."""
    return tokens


def is_serving(tokens: list[str], i: int) -> bool:
    """Токен i - порция (см. SERVING_WORDS): за ним слово в родительном падеже - «ломтик хлеба», но не «яблочные дольки»."""
    return (i + 1 < len(tokens) and lemma(tokens[i]) in SERVING_WORDS
            and any(parse.tag.case == 'gent' for parse in MORPH.parse(tokens[i + 1])))


def strip_servings(tokens: list[str]) -> list[str]:
    """Токены запроса без порций и числа перед ними: «2 стакана молока» -> ["молока"]."""
    return [token for i, token in enumerate(tokens)
            if not (is_serving(tokens, i) or token.isdigit() and is_serving(tokens, i + 1))]
