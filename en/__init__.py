"""English search language (search.LANG with LANGUAGE=en): one form for singular and plural, function words,
negations (sugar free = without sugar = no sugar), servings (2 cups of coffee)."""

# Function words are not part of a name: "soup with mushrooms" = "mushroom soup"
FUNCTION_WORDS = {'a', 'an', 'the', 'and', 'or', 'with', 'of', 'in', 'on', 'for', 'to', 'from', 'at', 'by', 'as',
                  'into', 'onto', 'over', 'plus', 'w'}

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

# A serving before "of" is not part of a name: "2 cups of coffee", "slice of bread" -> coffee, bread;
# but "apple slices", "pizza slice" are names. Words in lemma form (see lemma)
SERVING_WORDS = {'serving', 'portion', 'plate', 'bowl', 'cup', 'mug', 'glass', 'spoon', 'spoonful', 'tablespoon',
                 'teaspoon', 'piece', 'slice', 'bar', 'pack', 'packet', 'package', 'can', 'tin', 'jar', 'bottle',
                 'handful', 'box', 'bag', 'scoop', 'stick', 'pinch', 'bunch', 'sachet', 'carton', 'pot'}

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
    if token.endswith('ie') or len(token) > 2 and token.endswith('y') and token[-2] not in 'aeiou':
        return token[:-2 if token.endswith('ie') else -1] + 'i'
    return token


def is_function_word(token: str) -> bool:
    return token in FUNCTION_WORDS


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


def strip_servings(tokens: list[str]) -> list[str]:
    """Query tokens without servings before "of", their article and number: "2 cups of coffee" -> ["coffee"]."""
    drop = set()
    for i in range(len(tokens) - 1):
        if lemma(tokens[i]) in SERVING_WORDS and tokens[i + 1] == 'of':
            drop |= {i, i + 1} | ({i - 1} if i and (tokens[i - 1].replace('.', '').isdigit()
                                                     or tokens[i - 1] in ('a', 'an')) else set())
    return [token for i, token in enumerate(tokens) if i not in drop]
