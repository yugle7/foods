"""Спирт в граммах на 100 г у спиртных напитков по русскому названию (nutrients.alcohol, его дописывает enrich.py
как оценку). Спирт, записанный в источнике как жир (энергия посчитана как от жира), переносится в alcohol:
г = жир * 9 / 7."""
import re

# плотность водно-спиртовой смеси по крепости (% об.); сахар (углеводы) утяжеляет: +0.004 на 1 г / 100 г
DENSITY = [(0, .998), (10, .985), (20, .973), (30, .962), (40, .948), (50, .930), (60, .910), (70, .887), (80, .862),
           (96, .807)]


def density(abv: float, carbs: float) -> float:
    for (a0, d0), (a1, d1) in zip(DENSITY, DENSITY[1:]):
        if abv <= a1:
            return d0 + (d1 - d0) * (abv - a0) / (a1 - a0) + 0.004 * carbs
    return DENSITY[-1][1]


def grams(abv: float, carbs: float) -> float:
    """Граммы спирта на 100 г по крепости."""
    return abv * 0.789 / density(abv, carbs)


def abv_of(g: float, carbs: float) -> float:
    abv = g * 100 / 79
    for _ in range(5):
        abv = g * density(abv, carbs) / 0.789
    return abv


# крепость известных ликеров (по этикеткам)
LIQUEURS = {'amaretto': 28, 'amarula': 17, 'baileys': 17, 'becherovka': 38, 'blue curacao': 21, 'brogans': 17,
            'campari': 25, 'cointreau': 40, 'don amaretto': 28, 'drambuie': 40, 'frangelico': 20, 'galliano': 30,
            'grand marnier': 40, 'irish mist': 35, 'jagermeister': 35, 'kahlua': 20, 'limoncello': 30, 'malibu': 21,
            'maraschino': 32, 'midori': 20, 'mozart': 17, 'sambuca': 40, 'sheridans': 15.5, 'southern comfort': 35,
            'vana tallinn': 40, 'wild africa': 17, 'xuxu': 15}
BRANDS = {'asti': 7, 'riunite': 8, 'martini extra dry': 18}

# вид напитка: (шаблон, обычная крепость, мин, макс); крепость по энергии в пределах вида предпочтительнее обычной
KINDS = [
    (r'спирт этиловый', 96, 90, 97),
    (r'абсент', 70, 55, 89),
    (r'(?<![а-я])(сливовиц|ракия|граппа|чача|самогон)', 45, 38, 65),
    (r'(?<![а-я])(водк|джин(?!-)|ром(?![а-я])|виски|бурбон|бренди|коньяк|текил|кальвадос|шнапс)', 40, 30, 50),
    (r'настойк|(?<![а-я])бальзам(?!ич)', 40, 20, 45),
    (r'ликер', 25, 15, 40),
    (r'вермут', 16, 14, 19),
    (r'портвейн|херес|марсал|мадер|кагор|(десертн|ликерн|крепк).*вин[оа]|вин[оа].*(десертн|ликерн|крепк)', 17, 14, 21),
    (r'шампанск|игрист|просекко', 11, 6.5, 13.5),
    (r'(?<![а-я])вин[оа](?![а-я])', 12, 9, 15),
    (r'(?<![а-я])саке(?![а-я])', 15, 13, 20),
    (r'^сидр', 5.5, 4, 8),
    (r'^пиво .*крепкое', 8, 6, 12),
    (r'^пиво|^хейнекен|^ловенбрау|^сибирская корона', 4.8, 2.5, 7.5),
]
# напитки по рецепту: спирт - только по энергии (рецепт может быть и без алкоголя)
RECIPES = re.compile(r'глинтвейн|сангри|(?<![а-я])пунш|(?<![а-я])грог|крюшон|мохито|дайкири|пина колад|кровавая мэри|'
                     r'джин-тоник|коктейль с campary|пряный яблочный сидр')
NON_ALCOHOLIC = re.compile(r'безалкогольн|без алкоголя|детское шампанское')
NOT_DRINK = re.compile(r'уксус|соус|конфет|карамел|мармелад|торт|шоколад|пирож|морожен|колбас|суджук|курица|блины|'
                       r'мандарины в|в вермуте|вишня|набор для|экстракт|эссенц|ромов|ромаш|ромштекс|ромб|романо|'
                       r'батончик|тарталетк|лимонад|7up|эскимо|йогурт|салат|пломбир|ваниль|печенье')
CREAM = re.compile(r'baileys|amarula|sheridans|mozart|brogans|wild africa|сливочн|молочн|пина колад|эгг-ног')
MISFILED_FAT = ('fatty_acids', 'saturated'), ('nutrients', 'fat_trans')  # оценки, сделанные по ошибочному жиру


def number(food, key):
    """Значение nutrients или 0, если его нет или оно неизвестно (0.001)."""
    v = food.get('nutrients', {}).get(key, 0)
    return 0.0 if v == 0.001 else v


def kind_of(name):
    for pattern, typical, low, high in KINDS:
        if re.search(pattern, name):
            return typical, low, high
    return None


def alcohol(food: dict) -> tuple[float, bool, str] | None:
    """(граммы спирта, перенесен ли жир, как найдено) или None, если это не спиртной напиток
    или спирт у него уже есть."""
    name, brand = food['name'], food.get('brand')
    kind, recipe, non_alcoholic = kind_of(name), RECIPES.search(name), NON_ALCOHOLIC.search(name)
    known = food.get('nutrients', {}).get('alcohol', 0.001) != 0.001  # спирт уже есть, и 0 у безалкогольных
    if known or NOT_DRINK.search(name) or not (recipe or kind or non_alcoholic):
        return None
    if brand in ('kfc', 'макдоналдс') and recipe or brand == 'макдоналдс' and not kind:
        return None  # мохито, пунши, дайкири фастфуда - лимонады
    energy, protein, fat, carbs = (number(food, k) for k in ('energy', 'protein', 'fat', 'carbohydrate'))
    rest = (energy - 4 * protein - 9 * fat - 4 * carbs) / 7
    moved = abs(rest) <= 1 and fat >= 0.5 and not CREAM.search(name)
    if moved:
        rest = fat * 9 / 7
    if non_alcoholic:
        return (grams(0.5, carbs) if 'пиво' in name else 0.0), moved, 'безалкогольный'
    if m := re.search(r'(\d+(?:[.,]\d+)?)\s*(%|градус)', name):
        return grams(float(m[1].replace(',', '.')), carbs), moved, f'крепость в названии {m[1]}%'
    for brand, abv in {**LIQUEURS, **BRANDS}.items():
        if brand in name:
            return grams(abv, carbs), moved, f'крепость {brand} {abv}%'
    if recipe and (not kind or 'глинтвейн' in name):
        return (rest, moved, 'по энергии рецепта') if rest >= 1.5 else None
    typical, low, high = kind
    abv = abv_of(rest, carbs) if rest > 0 else 0
    if rest > 0 and low <= abv <= high:
        return rest, moved, f'по энергии ({abv:.1f}%)'
    return grams(typical, carbs), moved, f'обычная крепость {typical}%'
