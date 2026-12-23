"""Tests of the English build. Run: .venv/bin/python -m unittest discover -s en"""
import json
import re
import unittest
from pathlib import Path

import allergens
import build
import language
import search

ROOT = Path(__file__).parent.parent
build.update_catalog()


class LemmaTest(unittest.TestCase):
    def test_singular_and_plural_give_one_form(self):
        for singular, plural in (("berry", "berries"), ("cookie", "cookies"), ("potato", "potatoes"),
                                 ("sandwich", "sandwiches"), ("cheese", "cheeses"), ("glass", "glasses"),
                                 ("olive", "olives"), ("egg", "eggs"), ("turkey", "turkeys"), ("pie", "pies")):
            self.assertEqual(language.lemma(singular), language.lemma(plural), singular)

    def test_numbers_short_and_latin_singular_words_stay(self):
        for word in ("3.2", "7up", "ox", "couscous", "asparagus", "swiss"):
            self.assertEqual(language.lemma(word), word)


class NormalTokensTest(unittest.TestCase):
    def test_every_negation_becomes_no_before_its_word(self):
        self.assertEqual(language.normal_tokens(["fat", "free", "yogurt"]), ["no", "fat", "yogurt"])
        self.assertEqual(language.normal_tokens(["milk", "without", "sugar"]), ["milk", "no", "sugar"])
        self.assertEqual(language.normal_tokens(["non", "fat", "milk"]), ["no", "fat", "milk"])
        self.assertEqual(language.normal_tokens(["nonfat", "milk"]), ["no", "fat", "milk"])
        self.assertEqual(language.normal_tokens(["free", "range", "eggs"]), ["free", "range", "eggs"])

    def test_other_spellings_become_catalog_words(self):
        self.assertEqual(language.normal_tokens(["aubergines"]), ["eggplant"])
        self.assertEqual(language.normal_tokens(["yoghurt"]), ["yogurt"])
        self.assertEqual(language.normal_tokens(["scallion"]), ["green", "onion"])


class AmountRulesTest(unittest.TestCase):
    def test_unit_without_number_measures_what_follows_of(self):
        self.assertTrue(language.is_measured(["slice", "of", "bread"], 0))
        self.assertFalse(language.is_measured(["apple", "slices"], 1))
        self.assertFalse(language.is_measured(["pizza", "slice"], 1))

    def test_words_after_number_are_counted_when_their_number_agrees(self):
        self.assertTrue(language.is_counted(2, "2 boiled eggs".split(), 1))
        self.assertTrue(language.is_counted(1, "1 egg".split(), 1))
        self.assertTrue(language.is_counted(0.5, "half an avocado".split(), 2))
        self.assertFalse(language.is_counted(3, "3 bean salad".split(), 1))
        self.assertFalse(language.is_counted(4, "4 cheese pizza".split(), 1))
        self.assertFalse(language.is_counted(5, "5 grain porridge with apples".split(), 1))
        self.assertFalse(language.is_counted(2, "2 grade poults turkey".split(), 1))
        self.assertFalse(language.is_counted(1, "1 fries".split(), 1))


class LanguageFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.foods = {lang: [json.loads(line) for line in (ROOT / lang / "foods.jsonl").read_text(encoding="utf-8")
                                .splitlines()] for lang in ("ru", "en")}

    def test_both_languages_have_same_dishes_and_data(self):
        own = ("name", "names")  # brand, cooks, equipment, allergens - the same keys in both languages
        self.assertEqual(len(self.foods["ru"]), len(self.foods["en"]))
        for ru, en_food in zip(self.foods["ru"], self.foods["en"]):
            self.assertEqual({key: value for key, value in ru.items() if key not in own},
                             {key: value for key, value in en_food.items() if key not in own}, ru["name"])
            self.assertEqual([key for key in ru if key != "names"], [key for key in en_food if key != "names"],
                             ru["name"])  # same fields in the same order

    def test_brands_cooks_equipment_and_allergens_are_camel_case_keys(self):
        for food in self.foods["ru"]:
            keys = [food.get("brand", "key"), *food.get("cooks", []), food.get("equipment", "key"),
                    *food.get("allergens", [])]
            for key in keys:
                self.assertRegex(key, r"^[a-z0-9][a-zA-Z0-9]*$", food["name"])

    def test_english_names_have_no_cyrillic(self):
        for food in self.foods["en"]:
            self.assertFalse(any(re.search("[а-яё]", text) for text in [food["name"], *food.get("names", [])]),
                             food["name"])

    def test_tables_give_brands_cooks_and_equipment_of_their_catalog(self):
        for lang, foods in self.foods.items():
            for table, field in (("brands", "brand"), ("cooks", "cooks"), ("equipment", "equipment")):
                values = {value for food in foods for value in
                          (food.get(field, []) if field == "cooks" else [food.get(field)])}
                file = set(json.loads((ROOT / lang / "data" / f"{table}.json").read_text(encoding="utf-8"))
                           .values())
                if field == "equipment":  # the table may know equipment the catalog has not got
                    self.assertEqual(values - file, {None}, lang)
                else:
                    self.assertEqual(file - values, set(), (lang, table))

    def test_translations_name_every_key_of_catalogs_and_tables(self):
        def translations(lang):  # {lang}/translations.js: a JSON object after "export default"
            text = (ROOT / lang / "translations.js").read_text(encoding="utf-8")
            return json.loads(text[text.index("{"):text.rindex("}") + 1])
        keys = {"cooks": set(), "brand": set(), "equipment": set(), "allergens": set(allergens.ALLERGENS)}
        for lang, foods in self.foods.items():
            for food in foods:
                for field in keys:
                    value = food.get(field, [])
                    keys[field].update([value] if isinstance(value, str) else value)
            for table, field in (("cooks", "cooks"), ("brands", "brand"), ("equipment", "equipment")):
                keys[field].update(json.loads((ROOT / lang / "data" / f"{table}.json").read_text(encoding="utf-8"))
                                   .values())
        for lang in ("ru", "en"):
            names = translations(lang)
            self.assertEqual({field: set(values) for field, values in names.items()}, keys, lang)
            self.assertTrue(all(isinstance(name, str) and name for values in names.values()
                                for name in values.values()), lang)
            self.assertEqual(list(names["allergens"]), allergens.ALLERGENS, lang)

    def test_starter_sets_are_catalog_dishes_built_into_js(self):
        for lang, foods in self.foods.items():
            by_id = {food["id"]: food for food in foods}
            starter = json.loads((ROOT / lang / "starter.json").read_text(encoding="utf-8"))
            self.assertLessEqual(len(starter), 200, lang)
            self.assertEqual({id: by_id.get(int(id), {}).get("name") for id in starter}, starter, lang)
            text = (ROOT / lang / "starter.js").read_text(encoding="utf-8")  # a JSON array after "export default"
            self.assertEqual(json.loads(text[text.index("["):text.rindex("]") + 1]),
                             [by_id[int(id)] for id in starter], f"rebuild: build.py {lang}")

    def test_both_languages_have_same_units_and_sorted_colloquial_words(self):
        def table(lang, name):
            return json.loads((ROOT / lang / "data" / f"{name}.json").read_text(encoding="utf-8"))
        self.assertEqual(set(table("ru", "units").values()) - set(table("en", "units").values()), set())
        self.assertLessEqual(set(table("en", "units").values()) - set(table("ru", "units").values()),
                             set(search.UNIT_SCALE))
        for lang in ("ru", "en"):
            self.assertEqual(list(table(lang, "colloquial")), sorted(table(lang, "colloquial")), lang)


class EnglishSearchTest(unittest.TestCase):
    def found(self, query):
        food = search.search(query)
        return food and (food["name"], food.get("brand"), food.get("cooks"))

    def test_cook_and_equipment_phrases_of_files_are_in_lemma_form(self):
        self.assertEqual(search.COOKS["fri"], "fried")  # "fry"
        self.assertEqual(search.COOKS["fried no oil"], "friedWithoutOil")
        self.assertEqual(search.EQUIPMENT["deep fried"], "deepFryer")
        self.assertEqual(search.EQUIPMENT["grilled"], "grill")
        self.assertNotIn("grilled", search.COOKS)  # equipment is in EQUIPMENT

    def test_cooks_have_no_equipment_and_equipment_is_found_apart_from_cook(self):
        for phrase in search.COOKS:
            self.assertEqual([value for _, value in search.find_equipment(list(search.tokenize(phrase)))], [None],
                             phrase)
        parsed = {(food["cook"], food["equipment"]) for food in search.parse_foods("pan fried chicken")}
        self.assertIn(("fried", "pan"), parsed)
        self.assertEqual(self.found("grilled chicken breast")[2], ["fried"])
        self.assertEqual(search.search("grilled chicken breast")["equipment"], "grill")

    def test_amounts(self):
        def parse(query):
            rest, amount = search.parse_amount(query)
            return list(search.tokenize(rest)), amount and (amount["value"], amount["unit"])
        self.assertEqual(parse("200 g buckwheat"), (["buckwheat"], (200, "g")))
        self.assertEqual(parse("rice 150g"), (["rice"], (150, "g")))
        self.assertEqual(parse("2 cups of milk"), (["of", "milk"], (2, "cup")))
        self.assertEqual(parse("a slice of bread"), (["a", "of", "bread"], (1, "slice")))
        self.assertEqual(parse("half a cup of rice"), (["of", "rice"], (0.5, "cup")))
        self.assertEqual(parse("half an avocado"), (["avocado"], (0.5, "piece")))
        self.assertEqual(parse("two boiled eggs"), (["boiled", "eggs"], (2, "piece")))
        self.assertEqual(parse("8 oz steak"), (["steak"], (8, "oz")))
        self.assertEqual(parse("piece of cake"), (["of", "cake"], (1, "chunk")))  # a piece is not the whole cake
        for name in ("3 bean salad", "4 cheese pizza", "apple slices", "milk 2%", "7up", "baltika 3",
                     "8 grain buns", "eight grain croutons", "three-color spirals",  # catalog names start so
                     "tea with two spoons of sugar", "yogurt with pieces of peach"):  # amount of another food
            self.assertEqual(parse(name), (list(search.tokenize(name)), None), name)
        names = {name for food in search.load_foods()[0] for name in [food["name"], *(food.get("names") or [])]}
        amounts = {"piece of chicken", "slice of energy", "9-ounce homemade fillet steak", "mass gainer rule 1 r1 lbs",
                   "bulb and lower leaf portion of leeks", "fried pieces of pork legs, fillet, shoulder and ribs"}
        self.assertEqual({name for name in names if search.parse_amount(name)[1]}, amounts)  # names read as amounts
        steak = search.amount_of({"value": 8, "unit": "oz"}, {})
        self.assertEqual(steak, {"value": 226.8, "unit": "g", "grams": 226.8})

    def test_without_allergen_and_purpose(self):
        self.assertNotIn("lactose", search.search("lactose free milk")["allergens"])
        self.assertNotIn("gluten", search.search("gluten-free bread")["allergens"])
        self.assertEqual(search.name_words(list(search.tokenize("seasoning for soup"))),
                         ["for soup", "seasoning"])

    def test_numerals_are_digits(self):
        self.assertEqual(search.name_words(list(search.tokenize("three cheese pizza"))), ["3", "cheese", "pizza"])

    def test_colloquial_word_becomes_usual_name(self):
        self.assertEqual(search.correct_word("spuds"), ["potatoes"])
        self.assertEqual(search.correct_word("fries"), ["fries", "french fries"])  # catalog word stays first
        for word, name in search.read_table("colloquial").items():
            with self.subTest(word):
                self.assertNotEqual(search.rank(name), [])

    def test_name_brand_and_cook_are_found(self):
        self.assertEqual(self.found("chicken breast"), ("chicken breast", None, None))
        self.assertIn("fried", self.found("fried chicken breast")[2])
        self.assertEqual(self.found("big mac")[:2], ("big mac", "mcdonalds"))
        self.assertEqual(self.found("coke")[1], "cocaCola")
        self.assertEqual(self.found("pringles")[1], "pringles")

    def test_amounts_negations_plurals_and_typos(self):
        self.assertEqual(self.found("a cup of coffee")[0], "coffee")
        self.assertEqual(search.search("a cup of coffee")["amount"]["unit"], "cup")
        self.assertEqual(self.found("bread")[0], "bread")
        self.assertEqual(search.search("eggs 2")["amount"], {"value": 2, "unit": "piece", "grams": 102.0})
        self.assertIn("fat-free", self.found("fat free yogurt")[0])
        self.assertEqual(self.found("strawberies")[0], "strawberries")
        self.assertEqual(self.found("potato")[0], "potatoes")


if __name__ == "__main__":
    unittest.main()
