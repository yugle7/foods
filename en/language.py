"""English search language (search.LANG in the en build): one form for singular and plural, function words,
negations (sugar free = without sugar = no sugar), amounts (2 cups of coffee, 2 eggs)."""
from itertools import takewhile

# Function words are not part of a name: "soup with mushrooms" = "mushroom soup"
FUNCTION_WORDS = {'a', 'an', 'the', 'and', 'or', 'with', 'of', 'in', 'on', 'for', 'to', 'from', 'at', 'by', 'as',
                  'into', 'onto', 'over', 'plus', 'w'}
PREPOSITIONS = FUNCTION_WORDS - {'a', 'an', 'the', 'and', 'or', 'plus'}

# Negation stays with the next word: "coffee without sugar" -> "coffee", "no sugar"; normal_tokens makes every
# negation "no": "without", "non" and "sugar free", "nonfat"
NEGATIONS = {'no'}
NEGATION_WORDS = {'without': ['no'], 'non': ['no'], 'nonfat': ['no', 'fat']}

# Other spellings and British words -> words of the catalog (keys in lemma form): "aubergines" = "eggplant"
SYNONYMS = {'omelette': ['omelet'], 'yoghurt': ['yogurt'], 'yoghourt': ['yogurt'], 'aubergine': ['eggplant'],
            'courgette': ['zucchini'], 'crisp': ['chip'], 'prawn': ['shrimp'], 'cilantro': ['coriander'],
            'scallion': ['green', 'onion'], 'minced': ['ground'], 'garbanzo': ['chickpea'], 'beetroot': ['beet'],
            'chilli': ['chili'], 'decaf': ['decaffeinated'], 'flavour': ['flavor'], 'flavoured': ['flavored'],
            'fibre': ['fiber'], 'savoury': ['savory']}

# "without X" (search.free_from): dishes without the allergen X (values - keys of allergens; FREE_FROM below -
# the same with words in lemma form); "without sugar" - dishes with almost no added sugar
FREE_FROM_WORDS = {'lactose': 'lactose', 'gluten': 'gluten', 'milk': 'cowsMilk', 'dairy': 'cowsMilk', 'egg': 'eggs',
                   'nut': 'treeNuts', 'peanut': 'peanuts', 'soy': 'soy', 'fish': 'fish', 'honey': 'honey',
                   'sesame': 'sesame', 'mustard': 'mustard', 'celery': 'celery', 'pork': 'pork'}
SUGAR_WORDS = {'sugar'}

# Purpose stays with the next word too: "seasoning for soup" -> "for soup", "seasoning" - a seasoning, not a soup
PURPOSE_WORDS = {'for'}

# An amount in a query (search.parse_amount) is not part of a name: "200 g buckwheat", "2 eggs", "a cup of milk".
# Numbers in words (lemma form, see lemma); an article after a number is part of the amount: "half a cup"
NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9,
                'ten': 10, 'dozen': 12, 'couple': 2, 'pair': 2, 'half': 0.5}

# Numerals among name words (search.name_words) are digits: "three cheese pizza" = "3 cheese pizza"
NUMERALS = {'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8',
            'nine': '9', 'ten': '10'}
ARTICLES = {'a', 'an'}
HALF_PREFIX = None

# Catalog and queries are in one script: nothing to transliterate
TRANSLIT = None


def lemma(token: str) -> str:
    """One form for singular and plural, not always a word: berries, berry -> berri; cookies, cookie -> cooki;
    potatoes -> potato; sandwiches -> sandwich; olives -> olive. Numbers and short words stay."""
    if not token.isalpha() or len(token) < 3:
        return token
    if token.endswith('ies'):
        return token[:-3] + 'i'
    if token.endswith(('oes', 'ches', 'shes', 'sses', 'xes')):
        token = token[:-2]
    elif token.endswith('s') and not token.endswith(('ss', 'us')):
        token = token[:-1]
    if token.endswith('ie'):
        return token[:-2] + 'i'
    if len(token) > 2 and token.endswith('y') and token[-2] not in 'aeiou':
        return token[:-1] + 'i'
    return token


def is_function_word(token: str) -> bool:
    return token in FUNCTION_WORDS


def is_preposition(token: str) -> bool:
    return token in PREPOSITIONS


def is_known(token: str) -> bool:
    """No dictionary: a word that is not in the catalog may be corrected as a typo."""
    return False


def normal_tokens(tokens: list[str]) -> list[str]:
    """Tokens of names and queries in one form: negations are "no" before their word ("fat free" -> "no fat"),
    other spellings - words of the catalog (see SYNONYMS)."""
    normal = []
    for token in tokens:
        if token == 'free' and normal:
            normal.insert(-1, 'no')
        else:
            normal += NEGATION_WORDS.get(token) or SYNONYMS.get(lemma(token), [token])
    return normal


def is_measured(tokens: list[str], i: int) -> bool:
    """A unit without a number (token i) measures what follows "of": "slice of bread", "cup of milk";
    but not "apple slices", "pizza slice" - these are names."""
    return i + 1 < len(tokens) and tokens[i + 1] == 'of'


def is_plural(token: str) -> bool:
    return len(token) > 3 and token.endswith('s') and not token.endswith(('ss', 'us'))


def is_counted(number: float, tokens: list[str], i: int) -> bool:
    """Words after a number (from token i to a function word) are what is counted when the number of the last one
    agrees: "1 egg", "2 boiled eggs", "half an apple"; but not "3 bean salad", "4 cheese pizza", "2 percent milk".
    Borrowed words in -i are singular and plural: "5 pelmeni", "2 sushi"."""
    words = list(takewhile(lambda token: token.isalpha() and not is_function_word(token), tokens[i:]))
    return words[-1].endswith('i') or is_plural(words[-1]) == (number > 1)


FREE_FROM = {lemma(word): allergen for word, allergen in FREE_FROM_WORDS.items()}
