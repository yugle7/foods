import json
import re
import unittest
from pathlib import Path

import en
import search

ROOT = Path(__file__).parent.parent


class LemmaTest(unittest.TestCase):
    def test_singular_and_plural_give_one_form(self):
        for singular, plural in (("berry", "berries"), ("cookie", "cookies"), ("potato", "potatoes"),
                                 ("sandwich", "sandwiches"), ("cheese", "cheeses"), ("glass", "glasses"),
                                 ("olive", "olives"), ("egg", "eggs"), ("turkey", "turkeys"), ("pie", "pies")):
            self.assertEqual(en.lemma(singular), en.lemma(plural), singular)

    def test_numbers_short_and_latin_singular_words_stay(self):
        for word in ("3.2", "7up", "ox", "couscous", "asparagus", "swiss"):
            self.assertEqual(en.lemma(word), word)


class NormalTokensTest(unittest.TestCase):
    def test_every_negation_becomes_no_before_its_word(self):
        self.assertEqual(en.normal_tokens(["fat", "free", "yogurt"]), ["no", "fat", "yogurt"])
        self.assertEqual(en.normal_tokens(["milk", "without", "sugar"]), ["milk", "no", "sugar"])
        self.assertEqual(en.normal_tokens(["non", "fat", "milk"]), ["no", "fat", "milk"])
        self.assertEqual(en.normal_tokens(["nonfat", "milk"]), ["no", "fat", "milk"])
        self.assertEqual(en.normal_tokens(["free", "range", "eggs"]), ["free", "range", "eggs"])

    def test_other_spellings_become_catalog_words(self):
        self.assertEqual(en.normal_tokens(["aubergines"]), ["eggplant"])
        self.assertEqual(en.normal_tokens(["yoghurt"]), ["yogurt"])
        self.assertEqual(en.normal_tokens(["scallion"]), ["green", "onion"])


class StripServingsTest(unittest.TestCase):
    def strip(self, query):
        return en.strip_servings(query.split())

    def test_serving_before_of_with_its_number_or_article_is_dropped(self):
        self.assertEqual(self.strip("2 cups of coffee"), ["coffee"])
        self.assertEqual(self.strip("a slice of bread"), ["bread"])
        self.assertEqual(self.strip("bowl of oatmeal with milk"), ["oatmeal", "with", "milk"])

    def test_serving_words_of_dish_names_stay(self):
        self.assertEqual(self.strip("apple slices"), ["apple", "slices"])
        self.assertEqual(self.strip("pizza slice"), ["pizza", "slice"])


class LanguageFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.foods = {language: [json.loads(line) for line in (ROOT / language / "foods.jsonl").read_text(encoding="utf-8")
                                .splitlines()] for language in ("ru", "en")}

    def test_both_languages_have_same_dishes_and_data(self):
        own = ("name", "names", "brand", "cooks", "equipment")
        self.assertEqual(len(self.foods["ru"]), len(self.foods["en"]))
        for ru, en_food in zip(self.foods["ru"], self.foods["en"]):
            self.assertEqual({key: value for key, value in ru.items() if key not in own},
                             {key: value for key, value in en_food.items() if key not in own}, ru["name"])
            self.assertEqual(bool(ru.get("brand")), bool(en_food.get("brand")), ru["name"])
            self.assertEqual(bool(ru.get("cooks")), bool(en_food.get("cooks")), ru["name"])
            self.assertEqual(bool(ru.get("equipment")), bool(en_food.get("equipment")), ru["name"])

    def test_english_names_brands_and_cooks_have_no_cyrillic(self):
        for food in self.foods["en"]:
            texts = [food["name"], *food.get("names", []), food.get("brand") or "", *food.get("cooks", [])]
            self.assertFalse(any(re.search("[а-яё]", text) for text in texts), food["name"])

    def test_tables_give_brands_and_cooks_of_their_catalog(self):
        for language, foods in self.foods.items():
            brands = {food.get("brand") for food in foods}
            cooks = {cook for food in foods for cook in food.get("cooks", [])}
            self.assertEqual(set(json.loads((ROOT / language / "brands.json").read_text(encoding="utf-8")).values())
                             - brands, set(), language)
            self.assertEqual(set(json.loads((ROOT / language / "cooks.json").read_text(encoding="utf-8")).values())
                             - cooks, set(), language)


@unittest.skipUnless(search.LANGUAGE == "en", "tests of the English build (LANGUAGE=en)")
class EnglishSearchTest(unittest.TestCase):
    def found(self, query):
        food = search.search(query)
        return food and (food["name"], food.get("brand"), food.get("cooks"))

    def test_cook_phrases_of_file_are_in_lemma_form(self):
        self.assertEqual(search.COOKS["fri"], "fried")  # "fry"
        self.assertEqual(search.COOKS["deep fried"], "deep-fried")
        self.assertEqual(search.COOKS["fried no oil"], "fried without oil")

    def test_name_brand_and_cook_are_found(self):
        self.assertEqual(self.found("chicken breast"), ("chicken breast", None, None))
        self.assertIn("fried", self.found("fried chicken breast")[2])
        self.assertEqual(self.found("big mac")[:2], ("big mac", "mcdonald's"))
        self.assertEqual(self.found("coke")[1], "coca-cola")
        self.assertEqual(self.found("pringles")[1], "pringles")

    def test_servings_negations_plurals_and_typos(self):
        self.assertEqual(self.found("a cup of coffee")[0], "coffee")
        self.assertIn("fat-free", self.found("fat free yogurt")[0])
        self.assertEqual(self.found("strawberies")[0], "strawberries")
        self.assertEqual(self.found("potato")[0], "potatoes")


if __name__ == "__main__":
    unittest.main()
