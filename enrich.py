"""Дополнить состав блюд оценками для расчета полезности: недостающие поля - по похожим блюдам каталога,
свободные сахара и добавленная соль - по правилам. Оценки помечаются у блюда списком estimated
("fatty_acids.saturated", ...), настоящие значения не меняются (кроме натрия несоленых рецептов, см. HOME_SALT).
Дописываются только недостающие поля: чтобы пересчитать поле, удалите его у блюда (и из estimated).
Запуск после изменения каталога: .venv/bin/python enrich.py"""
import json
import re
import statistics
import sys

import search

PLACEHOLDER = 0.001  # «неизвестно» в исходных данных

# Похожие блюда - результаты поиска по названию блюда с уверенностью не ниже порога; значение - медиана лучших
NEIGHBOURS = 5
CONFIDENCE_MIN = 0.5

# Поле -> на что делится у соседей и умножается у блюда: доля жиров, углеводов, на килокалорию или как есть (None).
# Способ выбран проверкой на 2500 блюдах со скрытыми настоящими значениями: уровень (мало / средне / много)
# угадывается в 81-93%, высокие насыщенные жиры и сахар - в 94-98%, высокие витамины и минералы - в 51-79%
FIELDS = {
    ('fatty_acids', 'saturated'): 'fat', ('nutrients', 'fat_trans'): 'fat',
    ('nutrients', 'sugar'): 'carbohydrate', ('nutrients', 'fiber'): 'carbohydrate',
    ('minerals', 'na'): None, ('minerals', 'k'): None, ('minerals', 'ca'): 'energy', ('minerals', 'mg'): 'energy',
    ('minerals', 'fe'): None, ('vitamins', 'a'): 'energy', ('vitamins', 'c'): None, ('vitamins', 'e'): 'energy',
}

# Свободные сахара (упрощенный метод Louie et al., 2015): у сладостей, напитков, соков, сиропов, выпечки и хлопьев
# свободен весь сахар (у молочных - кроме лактозы), у молочных продуктов - сахар сверх лактозы, у хлеба - почти весь,
# у остального (фрукты, овощи, крупы, мясо, рыба и блюда из них) свободных сахаров нет
SWEET = re.compile(
    r'сок|нектар|морс|компот|лимонад|кола\b|газирован|энергетическ|напиток|сироп|\bмед\b|\bмеда\b|медов|сахар|'
    r'рафинад|варень|джем|конфитюр|повидл|мармелад|зефир|пастил|халв|конфет|карамел|леденц|ирис|шоколад|батончик|'
    r'торт|пирожн|печенье|пряник|вафл|кекс|маффин|пончик|донат|круассан|чизкейк|десерт|пудинг|морожен|желе|сгущ|'
    r'глазир|глазур|топпинг|кетчуп|барбекю|терияки|хлопья|мюсли|гранол|сладк|засахар|цукат|в сиропе|nutella|нутелл|'
    r'шербет|щербет|нуга|трюфел|безе|меренг|эклер|профитрол|штрудел|слойк[аи] с (яблок|вишн|джем|повидл)|булочк|'
    r'сдоб|пирог с (яблок|вишн|ягод|черник|творог)|ватрушк|плюшк|синнабон|коктейль|смузи|кисель|какао')
DAIRY = re.compile(r'молок|молоч|кефир|ряженк|йогурт|творог|творож|сырок|простокваш|айран|\bтан\b|сливк|сметан|'
                   r'морожен|сгущ|ацидофил|бифидок|варенец|снежок|латте|капучино|какао')
BREAD = re.compile(r'хлеб|батон|булк|багет|лаваш|бублик|баранк|сушк|сухар|хлебц|блин|оладь|сырник|панкейк|тост')
NO_SUGAR = re.compile(r'без сахара|несладк|не сладк|без добавления сахара|натуральн[а-я]* йогурт|zero|зеро|диет')
SUGAR_PLANTS = re.compile(r'сахарн[а-я]* (кукуруз|горош|свекл|тростник)|(кукуруз|горош|свекл)[а-я]* сахарн[а-я]*')
LACTOSE = (('сгущ', 12.0), ('творог|творож|сырок', 2.8), ('сметан|сливк', 3.0), ('морожен', 5.0), ('', 4.8))

# Добавленная соль - натрий сверх естественного для сырых продуктов (у морепродуктов он выше), в граммах соли
SODIUM_NATURAL, SODIUM_NATURAL_SEAFOOD = 120, 400
SEAFOOD = re.compile(r'краб|креветк|мид[иі]|устриц|кальмар|осьминог|гребеш|\bрак|лобстер|омар|лангуст|'
                     r'морская капуста|ламинари|водоросл|икра|трепанг|морской еж|каракатиц')
NO_SALT = re.compile(r'без соли|несолен|не солен|низк[а-я]* содержани[а-я]* (натрия|соли)|без заправки')

# В рецептах соль «по вкусу» не считается: у несладкого домашнего блюда с натрием как у несоленых продуктов
# натрий повышается на типичную соль - 0.75 г на 100 г (медиана натрия готовых блюд USDA FNDDS, 348 мг,
# минус натрий несоленых рецептов). Натрий из источника (usda, off, этикетка бренда) не трогается.
# Повышенный натрий помечен как оценка: если его удалить для пересчета, натрий рецепта оценится заново по соседям
HOME_SALT = 300
HOME_DISH = re.compile(
    r'суп|борщ|\bщи\b|солянк|рассольник|\bуха\b|окрошк|харчо|шурп|лагман|рамен|рагу|плов|ризотто|паэль|котлет(?!н)|'
    r'тефтел|фрикадел|биточк|зраз|запеканк|жарк|гуляш|азу|бефстроганов|отбивн|шницел|'
    r'(паст[аы]|спагетти|макарон[ыа]?|лапш[аи]) (с|по|в)\b|'
    r'пицц|(пирог|пирожк)[а-я]* с (мяс|кур|рыб|капуст|картоф|гриб|сыр|лук|яйц|ветчин|печен)|пельмен|вареник|манты|'
    r'хинкали|беляш|чебурек|самс|голубц|долм|омлет|яичниц|'
    r'шакшук|картофельн[а-я]* пюре|пюре картофельн|пюре с|гарнир|фарширован|салат(?!н)|винегрет|шаурм|бургер|сэндвич|'
    r'бутерброд|соус|подлив|'
    r'лобио|сациви|пхали|кесадиль|буррито|тако|\bвок\b|чахохбили|шашлык|кебаб|гирос|холодец|заливн|рататуй|'
    r'с мясом|с курицей|с грибами|с овощами|по-')
NOT_HOME_DISH = re.compile(  # фрукты, орехи, листовой салат, детское питание - не солятся
    r'фрукт|ягод|яблок|яблоч|груш|банан|апельсин|мандарин|персик|абрикос|чернослив|изюм|вишн|черешн|клубник|малин|'
    r'черник|голубик|смородин|виноград|ананас|манго|киви|финик|инжир|орех|арахис|миндал|кешью|фундук|семечк|'
    r'листов|айсберг|ромэн|романо|латук|дуболист|лолло|фриз[еи]|в горш|детск|для детей|кофе|\bчай')


def value(food: dict, field: tuple, real: bool = True):
    """Значение поля или None, если его нет, это заглушка или (при real) оценка."""
    found = (food.get(field[0]) or {}).get(field[1])
    if real and f'{field[0]}.{field[1]}' in food.get('estimated', ()):
        return None
    return found if isinstance(found, (int, float)) and found != PLACEHOLDER else None


def neighbours(food: dict) -> list[dict]:
    """Похожие блюда - поиск по названию блюда (без него самого), лучшие первыми."""
    own = (food['name'], food.get('brand'), str(food.get('nutrients')))
    return [candidate for candidate in search.rank(food['name']) if candidate['confidence'] >= CONFIDENCE_MIN
            and (candidate['name'], candidate.get('brand'), str(candidate.get('nutrients'))) != own]


def estimate(food: dict, field: tuple, near: list[dict]):
    """Медиана настоящих значений соседей (доли - на том же основании, что у блюда) или None."""
    base = FIELDS[field]
    own_base = value(food, ('nutrients', base)) if base else None
    if base and own_base is None:
        return None
    found = []
    for candidate in near:
        if (amount := value(candidate, field)) is None:
            continue
        if not base:
            found.append(amount)
        elif candidate_base := value(candidate, ('nutrients', base)):
            found.append(amount / candidate_base if base == 'energy' else min(amount / candidate_base, 1.0))
        elif candidate_base == 0 and own_base == 0:
            found.append(0.0)
        if len(found) == NEIGHBOURS:
            break
    if not found:
        return None
    result = statistics.median(found) * (own_base if base else 1)
    return 0.0 if result < 2 * PLACEHOLDER else round(result, 3 if result < 1 else 1)  # не путать с заглушкой


def free_sugar(name: str, sugar: float) -> float:
    name = SUGAR_PLANTS.sub(' ', name.lower().replace('ё', 'е'))
    if NO_SUGAR.search(name) and not SWEET.search(name.replace('без сахара', '')):
        return 0.0
    if SWEET.search(name) or DAIRY.search(name):
        lactose = next(amount for pattern, amount in LACTOSE if re.search(pattern, name)) if DAIRY.search(name) else 0
        return round(sugar - lactose, 1) if sugar - lactose >= 1 else 0.0  # до 1 г - разброс лактозы
    if BREAD.search(name):
        return round(max(0.0, sugar - 0.5), 1)
    return 0.0


def free_salt(name: str, sodium: float) -> float:
    name = name.lower().replace('ё', 'е')
    if NO_SALT.search(name):
        return 0.0
    natural = SODIUM_NATURAL_SEAFOOD if SEAFOOD.search(name) else SODIUM_NATURAL
    return round(max(0.0, sodium - natural) * 2.5 / 1000, 2)


def unsalted_home_dish(food: dict, sodium: float, estimated: bool) -> bool:
    """Несладкое блюдо с натрием как у несоленых продуктов: натрий - оценка по соседям (они - рецепты без соли)
    или из рецепта без источника и бренда."""
    name = food['name'].lower().replace('ё', 'е')
    return bool(sodium < SODIUM_NATURAL and HOME_DISH.search(name) and not SWEET.search(name)
                and not DAIRY.search(name) and not NOT_HOME_DISH.search(name) and not NO_SALT.search(name)
                and 'сырое' not in (food.get('cooks') or ())
                and (estimated or not any(food.get(key) for key in ('brand', 'usda', 'off'))))


def enrich(food: dict) -> dict:
    """Оценки недостающих полей блюда: {(раздел, поле): значение}."""
    if not all(value(food, ('nutrients', key)) is not None for key in ('energy', 'protein', 'fat', 'carbohydrate')):
        return {}
    missing = [field for field in FIELDS if value(food, field, real=False) is None]
    near = neighbours(food) if missing else []
    found = {field: amount for field in missing if (amount := estimate(food, field, near)) is not None}

    sodium = found.get(('minerals', 'na'), value(food, ('minerals', 'na'), real=False))
    if value(food, ('nutrients', 'free_salt'), real=False) is None and sodium is not None:
        if unsalted_home_dish(food, sodium, estimated=value(food, ('minerals', 'na')) is None):
            sodium = found['minerals', 'na'] = round(sodium + HOME_SALT, 1)
        found['nutrients', 'free_salt'] = free_salt(food['name'], sodium)
    sugar = found.get(('nutrients', 'sugar'), value(food, ('nutrients', 'sugar'), real=False))
    if value(food, ('nutrients', 'free_sugar'), real=False) is None and sugar is not None:
        found['nutrients', 'free_sugar'] = free_sugar(food['name'], sugar)
    return found


def main():
    if search.LANGUAGE != 'ru':
        sys.exit('правила - для русских названий: запуск без LANGUAGE или с LANGUAGE=ru')
    foods = search.read_foods()
    catalog = search.build_catalog(foods)
    search.load_foods = lambda: catalog  # соседи - по дополняемым данным, а не по старому catalog.pickle
    estimates = [enrich(food) for food in foods]

    for food, found in zip(foods, estimates):
        for (block, key), amount in found.items():
            food.setdefault(block, {})[key] = amount
        if found:
            food['estimated'] = sorted({*food.get('estimated', ()), *(f'{block}.{key}' for block, key in found)})
    search.FOODS.write_text(''.join(json.dumps(food, ensure_ascii=False) + '\n' for food in foods), encoding='utf-8')
    print(f'блюд с новыми оценками: {sum(map(bool, estimates))}, оценок: {sum(map(len, estimates))}')


if __name__ == '__main__':
    main()
