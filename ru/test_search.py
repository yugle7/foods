"""Тесты русской сборки. Запуск: .venv/bin/python -m unittest discover -s ru"""
import json
import os
import tempfile
import unicodedata
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import build
import language
import search

build.update_catalog()
KEY = r"^[a-z0-9][a-zA-Z0-9]*$"  # бренды, этапы, оборудование и аллергены каталога - ключи camelCase


class NormalizeTest(unittest.TestCase):
    def test_extra_chars_are_deleted_not_replaced_by_space(self):
        self.assertEqual(search.normalize("McDonald's"), "mcdonalds")
        self.assertEqual(search.normalize("McDonald’s"), "mcdonalds")
        self.assertEqual(search.normalize("«Простоквашино» молоко"), "простоквашино молоко")

    def test_any_whitespace_separates_words(self):
        self.assertEqual(search.normalize("молоко 3.2%"), "молоко 3.2")
        self.assertEqual(search.normalize(" молоко\tкефир\nсыр ©"), "молоко кефир сыр")

    def test_unicode_is_normalized_before_filtering(self):
        self.assertEqual(search.normalize(unicodedata.normalize("NFD", "молочный йогурт")), "молочный йогурт")
        self.assertEqual(search.normalize("ＭＩＬＫ ３.２"), "milk 3.2")

    def test_yo_becomes_ye_and_colon_separates(self):
        self.assertEqual(search.normalize("Ёжик:мёд"), "ежик мед")


class TokenizeTest(unittest.TestCase):
    def test_decimal_number_is_one_token(self):
        self.assertEqual(search.tokenize("Молоко 3,2%"), ("молоко", "3.2"))
        self.assertNotEqual(search.tokenize("молоко 3.2"), search.tokenize("молоко 2.3"))

    def test_adjective_with_without_is_negation_before_word(self):
        self.assertEqual(search.tokenize("безлактозное молоко"), ("без", "лактоза", "молоко"))
        self.assertEqual(search.tokenize("безе беззародышевая"), ("безе", "беззародышевая"))

    def test_hyphen_splits_and_glued_tokens_stay(self):
        self.assertEqual(search.tokenize("Кока-кола 7up"), ("кока", "кола", "7up"))


class FindBrandsTest(unittest.TestCase):
    BRANDS = {"чудо": "chudo", "4 сезона": "4Sezona", "магнит": "magnit", "магнит свежесть": "magnitSvezhest",
              "burger king": "burgerKing", "бургер кинг": "burgerKing"}

    def find(self, query):
        with mock.patch.object(search, "BRANDS", self.BRANDS):
            return search.find_brands(search.tokenize(query))

    def test_no_brand_option_is_first_and_always_there(self):
        self.assertEqual(self.find("молоко"), [(set(), None)])
        self.assertEqual(self.find("йогурт чудо"), [(set(), None), ({1}, "chudo")])

    def test_multiword_brand_gives_all_its_token_indexes(self):
        self.assertEqual(self.find("йогурт 4 сезона клубника"), [(set(), None), ({1, 2}, "4Sezona")])

    def test_all_variants_including_overlapping(self):
        self.assertEqual(self.find("магнит свежесть молоко"),
                         [(set(), None), ({0}, "magnit"), ({0, 1}, "magnitSvezhest")])

    def test_any_spelling_gives_the_one_catalog_brand(self):
        self.assertEqual(self.find("burger king"), [(set(), None), ({0, 1}, "burgerKing")])
        self.assertEqual(self.find("бургер кинг"), [(set(), None), ({0, 1}, "burgerKing")])

    def test_words_must_be_adjacent_and_whole(self):
        self.assertEqual(self.find("магнитный свежесть"), [(set(), None)])
        self.assertEqual(self.find("4 вкусных сезона"), [(set(), None)])


class BrandsFileTest(unittest.TestCase):
    def test_one_brand_per_phrase(self):
        self.assertTrue(all(isinstance(brand, str) and brand for brand in search.BRANDS.values()))
        self.assertNotIn("", search.BRANDS)
        self.assertEqual(search.BRANDS["ашан"], "auchan")
        self.assertEqual(search.BRANDS["крошка картошка"], "kroshkaKartoshka")
        self.assertEqual(search.BRANDS["лейс"], "lays")
        self.assertEqual(search.BRANDS["burger king"], "burgerKing")
        self.assertEqual(search.BRANDS["бургер кинг"], "burgerKing")

    def test_brand_with_apostrophe_is_found_by_real_brands(self):
        self.assertEqual(search.find_brands(search.tokenize("McDonald's бургер")), [(set(), None), ({0}, "mcdonalds")])


class FindCooksTest(unittest.TestCase):
    COOKS = {"жареный": "fried", "гриль": "grill", "на гриль": "grilled", "жареный на гриль": "grilled",
             "на пара": "steamed", "тушеный": "stewed"}

    def find(self, query):
        with mock.patch.object(search, "COOKS", self.COOKS):
            return search.find_cooks(list(search.tokenize(query)))

    def test_no_cook_option_is_first_and_always_there(self):
        self.assertEqual(self.find("молоко"), [(set(), None)])
        self.assertEqual(self.find("курица жареная")[0], (set(), None))

    def test_any_word_form_gives_the_one_catalog_cook(self):
        for query, index in (("жареная курица", 0), ("курица жареная", 1), ("жареные крылья", 0), ("нет жареного", 1)):
            self.assertEqual(self.find(query), [(set(), None), ({index}, "fried")], query)

    def test_yo_in_query_and_catalog_does_not_matter(self):
        self.assertEqual(self.find("тушёная капуста"), [(set(), None), ({0}, "stewed")])
        self.assertEqual(self.find("капуста тушеная"), [(set(), None), ({1}, "stewed")])

    def test_multiword_cook_gives_all_its_token_indexes(self):
        self.assertEqual(self.find("рыба на пару"), [(set(), None), ({1, 2}, "steamed")])

    def test_all_variants_including_overlapping(self):
        self.assertEqual(self.find("курица жареная на гриле"),
                         [(set(), None), ({1}, "fried"), ({1, 2, 3}, "grilled"),
                          ({2, 3}, "grilled"), ({3}, "grill")])

    def test_words_must_be_adjacent_and_whole(self):
        self.assertEqual(self.find("жареная на вкусном гриле"), [(set(), None), ({0}, "fried"), ({3}, "grill")])
        self.assertEqual(self.find("орехи на грильяже"), [(set(), None)])
        self.assertEqual(self.find("жареный на"), [(set(), None), ({0}, "fried")])

    def test_empty_query_gives_only_no_cook_option(self):
        self.assertEqual(self.find(""), [(set(), None)])


class CooksFileTest(unittest.TestCase):
    def test_every_cook_is_a_catalog_cook(self):
        catalog = set()
        with open(build.FOODS, encoding="utf-8") as file:
            for line in file:
                catalog.update(json.loads(line).get("cooks", []))
        self.assertEqual(set(search.COOKS.values()) - catalog, set())

    def test_every_catalog_cook_has_phrase(self):
        with open(build.FOODS, encoding="utf-8") as file:
            catalog = {cook for line in file for cook in json.loads(line).get("cooks") or []}
        # «панированный» в запросе - breadedAndRoasted (обжаренное в панировке)
        self.assertEqual(catalog - set(search.COOKS.values()), {"breaded"})

    def test_every_cook_has_prep_which_is_its_own_prep(self):
        with open(build.FOODS, encoding="utf-8") as file:
            catalog = {cook for line in file for cook in json.loads(line).get("cooks") or []}
        english = json.loads((build.ROOT / "en" / "data" / "cooks.json").read_text(encoding="utf-8")).values()
        self.assertEqual((catalog | set(search.COOKS.values()) | set(english)) - set(search.PREPS), set())
        for cook, prep in search.PREPS.items():
            self.assertRegex(cook, KEY)
            self.assertEqual(search.PREPS[prep], prep, cook)
        self.assertEqual(search.PREPS["ovenBaked"], "baked")
        self.assertEqual(search.PREPS["fried"], "fried")

    def test_catalog_cooks_are_lists_of_single_stages(self):
        with open(build.FOODS, encoding="utf-8") as file:
            for line in file:
                food = json.loads(line)
                self.assertNotIn("cook", food)
                cooks = food.get("cooks", ["stage"])
                self.assertIsInstance(cooks, list)
                self.assertTrue(cooks, food["name"])
                for stage in cooks:
                    self.assertRegex(stage, KEY, food["name"])

    def test_one_cook_per_phrase(self):
        self.assertTrue(all(isinstance(cook, str) and cook for cook in search.COOKS.values()))
        self.assertNotIn("", search.COOKS)
        self.assertEqual(search.COOKS["жареный"], "fried")
        self.assertEqual(search.COOKS["на пара"], "steamed")
        self.assertNotIn("на гриль", search.COOKS)  # оборудование - в EQUIPMENT

    def test_phrases_of_file_in_any_form_become_tokens_in_normal_form(self):
        self.assertEqual(search.COOKS["горячий копчение"], "hotSmoked")  # в файле и «горячее копчение»
        for phrase in search.COOKS:
            self.assertEqual(" ".join(search.tokenize(phrase)), phrase)
            for word in phrase.split():
                normal_forms = {parse.normal_form.replace("ё", "е") for parse in language.MORPH.parse(word)}
                self.assertIn(word, normal_forms, phrase)

    def test_real_table_on_real_queries(self):
        def cooks(query):
            return {cook for _, cook in search.find_cooks(list(search.tokenize(query))) if cook}
        self.assertEqual(cooks("Курица жареная"), {"fried"})
        self.assertEqual(cooks("куриное бедро жареное на гриле"), {"fried"})
        self.assertIn("cookedWithWater", cooks("гречка на воде"))
        self.assertIn("steamed", cooks("брокколи на пару"))
        self.assertIn("coldSmoked", cooks("форель холодное копчение"))
        self.assertIn("boiled", cooks("колбаса вареной"))
        self.assertEqual(cooks("молоко"), set())
        self.assertEqual(cooks("сыр"), set())


class EquipmentFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(build.FOODS, encoding="utf-8") as file:
            cls.foods = [json.loads(line) for line in file]

    def equipment(self, query):
        return {equipment for _, equipment in search.find_equipment(list(search.tokenize(query))) if equipment}

    def test_phrases_in_any_form_give_one_equipment(self):
        self.assertEqual(self.equipment("минтай на пару в мультиварке"), {"multicooker"})
        self.assertEqual(self.equipment("курица-гриль"), {"grill"})
        self.assertEqual(self.equipment("куриное бедро на гриле"), {"grill"})
        self.assertEqual(self.equipment("картофель во фритюре"), {"deepFryer"})
        self.assertEqual(self.equipment("яйцо в микроволновой печи"), {"microwave"})
        self.assertEqual(self.equipment("яйцо в свч"), {"microwave"})
        self.assertEqual(self.equipment("курица в духовке"), {"oven"})
        self.assertEqual(self.equipment("молоко"), set())
        self.assertEqual(search.find_equipment([]), [(set(), None)])

    def test_phrases_of_file_in_any_form_become_tokens_in_normal_form(self):
        self.assertTrue(all(isinstance(equipment, str) and equipment for equipment in search.EQUIPMENT.values()))
        for phrase in search.EQUIPMENT:
            self.assertEqual(" ".join(search.tokenize(phrase)), phrase)
            for word in phrase.split():
                normal_forms = {parse.normal_form.replace("ё", "е") for parse in language.MORPH.parse(word)}
                self.assertIn(word, normal_forms, phrase)

    def test_catalog_equipment_is_one_string_found_by_table(self):
        values = set(search.EQUIPMENT.values())
        for food in self.foods:
            if "equipment" in food:
                self.assertIsInstance(food["equipment"], str, food["name"])
                self.assertIn(food["equipment"], values, food["name"])

    def test_cooks_have_no_equipment(self):
        # «на пару в мультиварке» -> cooks ["steamed"], equipment "multicooker"
        for phrase in search.COOKS:
            self.assertEqual(self.equipment(phrase), set(), phrase)
        minced = [food for food in self.foods if food["name"] == "минтай" and food.get("equipment") == "multicooker"]
        self.assertEqual([food["cooks"] for food in minced], [["steamed"]])

class CompileNamesTest(unittest.TestCase):
    def names(self, query):
        return search.compile_names(list(search.tokenize(query)))

    def test_full_name_first_then_names_without_some_words(self):
        names = self.names("суп с грибами")
        self.assertIsInstance(names, dict)
        self.assertEqual(list(names.items()), [("гриб суп", 1.0), ("гриб", 0.5), ("суп", 0.5)])

    def test_word_order_and_form_do_not_matter(self):
        self.assertEqual(self.names("куриная грудка"), self.names("грудки куриные"))

    def test_each_name_is_sorted_words(self):
        for name in self.names("салат цезарь с курицей и сухариками"):
            self.assertEqual(name.split(), sorted(name.split()))

    def test_function_words_are_not_part_of_name(self):
        self.assertEqual(self.names("суп с грибами и луком"), self.names("суп грибы лук"))
        self.assertEqual(self.names("с и в"), {})
        self.assertEqual(self.names(""), {})

    def test_negation_stays_with_its_word(self):
        self.assertEqual(self.names("кофе без сахара")["без сахар кофе"], 1.0)
        self.assertNotIn("кофе сахар", self.names("кофе без сахара"))
        self.assertEqual(self.names("кофе с сахаром")["кофе сахар"], 1.0)

    def test_numbers_and_latin_words_are_kept(self):
        self.assertEqual(self.names("молоко 3,2%")["3.2 молоко"], 1.0)
        self.assertEqual(self.names("7up лимон")["7up лимон"], 1.0)

    def test_numerals_are_digits(self):
        self.assertEqual(self.names("торт три шоколада"), self.names("торт 3 шоколада"))
        self.assertEqual(self.names("каша из четырех круп")["4 каша крупа"], 1.0)

    def test_repeated_word_counts_once(self):
        self.assertEqual(self.names("сок яблочный яблочный"), {"сок яблочный": 1.0, "сок": 0.5, "яблочный": 0.5})

    def test_confidence_is_share_of_kept_words_and_dropped_words_are_limited(self):
        names = self.names("салат цезарь с курицей и сухариками")
        self.assertEqual(len(names), 1 + 4 + 6)
        self.assertEqual(sorted(set(names.values())), [0.5, 0.75, 1.0])
        with mock.patch.object(search, "NAME_MAX_DROPPED", 1):
            self.assertEqual(len(self.names("салат цезарь с курицей и сухариками")), 1 + 4)

    def test_parse_foods_compiles_name_without_brand_and_cook_words(self):
        foods = search.parse_foods("курица жареная")
        self.assertIn({"name": "курица", "brand": None, "cook": "fried", "equipment": None, "confidence": 1.0}, foods)
        self.assertIn({"name": "жареный курица", "brand": None, "cook": None, "equipment": None, "confidence": 1.0},
                      foods)

    def test_parse_foods_separates_cook_and_equipment(self):
        foods = search.parse_foods("минтай на пару в мультиварке")
        self.assertIn({"name": "минтай", "brand": None, "cook": "steamed", "equipment": "multicooker",
                       "confidence": 1.0}, foods)


class ParseFoodsTest(unittest.TestCase):
    NONE = [(set(), None)]

    def parse(self, query, brands=NONE, cooks=NONE, equipment=NONE,
              names=lambda tokens: {" ".join(sorted(tokens)): 1.0}):
        with mock.patch.object(search, "find_brands", return_value=list(brands)), \
                mock.patch.object(search, "find_cooks", return_value=list(cooks)), \
                mock.patch.object(search, "find_equipment", return_value=list(equipment)), \
                mock.patch.object(search, "compile_names", side_effect=names):
            return search.parse_foods(query)

    def test_equipment_words_are_cut_from_name_and_combine_with_cook(self):
        foods = self.parse("рыба на пару в мультиварке", cooks=self.NONE + [({1, 2}, "пар")],
                           equipment=self.NONE + [({3, 4}, "multicooker")])
        self.assertEqual(
            [(f["name"], f["cook"], f["equipment"]) for f in foods],
            [("в мультиварке на пару рыба", None, None), ("на пару рыба", None, "multicooker"),
             ("в мультиварке рыба", "пар", None), ("рыба", "пар", "multicooker")],
        )

    def test_overlapping_cook_and_equipment_are_not_combined(self):
        foods = self.parse("гриль", cooks=self.NONE + [({0}, "жарка")], equipment=self.NONE + [({0}, "grill")])
        self.assertEqual([(f["name"], f["cook"], f["equipment"]) for f in foods],
                         [("гриль", None, None), ("", None, "grill"), ("", "жарка", None)])

    def test_returns_list_of_all_brand_and_cook_combinations(self):
        foods = self.parse("курица гриль", cooks=self.NONE + [({1}, "жарка")])
        self.assertIsInstance(foods, list)
        self.assertEqual(
            [(f["name"], f["brand"], f["cook"]) for f in foods],
            [("гриль курица", None, None), ("курица", None, "жарка")],
        )

    def test_brand_and_cook_words_are_cut_from_name(self):
        foods = self.parse("лейс чипсы жареные", brands=self.NONE + [({0}, "lays")], cooks=self.NONE + [({2}, "жарка")])
        self.assertIn(("чипсы", "lays", "жарка"), [(f["name"], f["brand"], f["cook"]) for f in foods])

    def test_overlapping_brand_and_cook_are_not_combined(self):
        foods = self.parse("гриль", brands=self.NONE + [({0}, "grill")], cooks=self.NONE + [({0}, "жарка")])
        self.assertEqual(
            [(f["name"], f["brand"], f["cook"]) for f in foods],
            [("гриль", None, None), ("", None, "жарка"), ("", "grill", None)],
        )

    def test_query_of_only_brand_gives_empty_name_and_brand_key(self):
        foods = self.parse("лейс", brands=self.NONE + [({0}, "lays")], names=search.compile_names)
        self.assertIn({"name": "", "brand": "lays", "cook": None, "equipment": None, "confidence": 1.0}, foods)
        self.assertEqual(search.generate_subqueries(foods), {"лейс": 0.7, "lays": 0.5})


class GenerateSubqueriesTest(unittest.TestCase):
    def food(self, name, brand=None, cook=None, confidence=1.0):
        return {"name": name, "brand": brand, "cook": cook, "confidence": confidence}

    def test_weight_is_confidence_times_combination(self):
        subqueries = search.generate_subqueries([self.food("кола", brand="pepsi", confidence=0.5)])
        weights = sorted(subqueries.values())
        self.assertEqual(weights, [0.5 * 0.7, 0.5 * 0.9])

    def test_missing_fields_skip_combinations(self):
        self.assertEqual(len(search.generate_subqueries([self.food("кола")])), 1)
        self.assertEqual(len(search.generate_subqueries([self.food("кола", cook="fried", brand="x")])), 4)

    def test_cook_is_in_key_as_its_prep(self):
        self.assertEqual(search.generate_subqueries([self.food("курица", cook="friedInOil")]),
                         {"курица": 0.7, "курица fried": 0.8})

    def test_brand_alone_is_a_key_only_without_name(self):
        self.assertEqual(search.generate_subqueries([self.food("", brand="pepsi")]), {"pepsi": 0.5})
        self.assertNotIn("pepsi", search.generate_subqueries([self.food("кола", brand="pepsi")]))

    def test_heaviest_weight_wins_for_same_key(self):
        subqueries = search.generate_subqueries([self.food("кола", confidence=0.4), self.food("кола", confidence=1.0)])
        self.assertEqual(list(subqueries.values()), [0.7])


class RetrieveCandidatesTest(unittest.TestCase):
    FOODS = [
        {"name": "куриная грудка", "cooks": ["fried"]},
        {"name": "куриная грудка без кожи"},
        {"name": "чипсы", "brand": "lays", "cooks": ["fried", "salted"]},
        {"name": "cannelloni", "names": ["каннеллони"]},
    ]

    def retrieve(self, query, foods=None):
        with mock.patch.object(search, "load_foods", return_value=build.build_catalog(foods or self.FOODS)):
            return search.retrieve_candidates(search.generate_subqueries(search.parse_foods(query)))

    def best(self, query):
        return {candidate["name"]: candidate["matched"] for candidate in self.retrieve(query)}

    @staticmethod
    def share_weight(share):
        """Вес ключа у блюда: F-мера (beta = 2), если в запросе ровно слова ключа, а у блюда их доля share."""
        return 5 * share / (4 * share + 1)

    def test_exact_name_gets_subquery_weight_and_longer_name_less(self):
        best = self.best("куриная грудка")
        self.assertAlmostEqual(best["куриная грудка"], 0.7)
        self.assertAlmostEqual(best["куриная грудка без кожи"], 0.7 * self.share_weight(2 / 3))

    def test_matched_is_best_subquery_weight_times_key_weight_at_food(self):
        # у «куриная грудка без кожи» совпали "грудка куриный" (0.7 и 2/3 слов) и "грудка" (0.35 и 1/3) - берется лучший
        candidates = {candidate["name"]: candidate for candidate in self.retrieve("куриная грудка")}
        self.assertAlmostEqual(candidates["куриная грудка без кожи"]["matched"], 0.7 * self.share_weight(2 / 3))

    def test_long_name_is_found_by_one_rare_word(self):
        foods = [{"name": "лапша доширак со вкусом курицы со специями"}]
        # слова названия: лапша, доширак, вкус, курица, специя
        self.assertAlmostEqual(self.retrieve("доширак", foods)[0]["matched"], 0.7 * self.share_weight(1 / 5))

    def test_food_without_cooks_is_found_by_name_and_brand(self):
        candidates = self.retrieve("чипсы лейс", [{"name": "чипсы", "brand": "lays"}])
        self.assertAlmostEqual(candidates[0]["matched"], 0.9)

    def test_query_of_only_brand_finds_its_dishes_with_any_name(self):
        candidates = self.retrieve("лейс", [{"name": "чипсы", "brand": "lays"}, {"name": "чипсы"}])
        self.assertEqual([(candidate["name"], candidate["matched"]) for candidate in candidates], [("чипсы", 0.5)])

    def test_build_index_does_not_change_foods(self):
        build.build_index(self.FOODS)
        self.assertEqual(self.FOODS[3], {"name": "cannelloni", "names": ["каннеллони"]})

    def test_cook_and_brand_of_food_are_in_keys(self):
        self.assertAlmostEqual(self.best("жареная куриная грудка")["куриная грудка"], 0.8)
        self.assertAlmostEqual(self.best("чипсы лейс жареные")["чипсы"], 1.0)

    def test_every_cook_of_list_is_indexed(self):
        self.assertAlmostEqual(self.best("соленые чипсы lays")["чипсы"], 1.0)

    def test_cook_is_indexed_as_its_prep(self):
        foods = [{"name": "куриная грудка", "cooks": ["friedInOil"]}]
        self.assertAlmostEqual(self.retrieve("жареная куриная грудка", foods)[0]["matched"], 0.8)

    def test_names_are_indexed(self):
        self.assertEqual(self.best("каннеллони"), {"cannelloni": 0.7})

    def test_no_match_gives_empty_list(self):
        self.assertEqual(self.retrieve("борщ"), [])

    def test_candidates_are_copies_of_foods(self):
        candidates = self.retrieve("куриная грудка")
        self.assertEqual({candidate["name"] for candidate in candidates}, {"куриная грудка", "куриная грудка без кожи"})
        candidates[0]["confidence"] = 1.0
        self.assertEqual(self.FOODS[0], {"name": "куриная грудка", "cooks": ["fried"]})

    def test_only_best_by_matched_pass_with_all_ties(self):
        foods = [{"name": name} for name in "абвгд"]
        index = {1: [(4, 1.0), (0, 0.5), (1, 1.0), (2, 0.2), (3, 0.5)]}
        with mock.patch.object(search, "load_foods", return_value=(foods, index, {})), \
                mock.patch.object(search, "CANDIDATES_MAX", 3):
            candidates = search.retrieve_candidates({1: 1.0})
        # 3 лучших: д, б (1.0) и а или г (0.5) - проходят оба с 0.5, но не в (0.2)
        self.assertEqual({candidate["name"] for candidate in candidates}, {"а", "б", "г", "д"})


class LoadFoodsTest(unittest.TestCase):
    def test_catalog_is_built_when_missing_or_older_than_foods_and_then_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            source, path = Path(directory) / "foods.jsonl", Path(directory) / "catalog.pickle"
            with mock.patch.object(build, "FOODS", source), mock.patch.object(search, "CATALOG", path):
                source.write_text('{"name": "чипсы"}\n', encoding="utf-8")
                build.update_catalog()
                foods, index, vocabulary = search.load_foods.__wrapped__()
                self.assertEqual((foods, index["чипсы"], vocabulary),
                                 ([{"name": "чипсы"}], [(0, 1.0)], {"ч": ["чипсы"]}))
                source.write_text('{"name": "сухарики"}\n', encoding="utf-8")
                os.utime(source, (path.stat().st_mtime + 1,) * 2)  # блюда новее каталога
                build.update_catalog()
                self.assertEqual(search.load_foods.__wrapped__()[0], [{"name": "сухарики"}])
                source.write_text('{"name": "сок"}\n', encoding="utf-8")
                os.utime(source, (path.stat().st_mtime - 1,) * 2)  # каталог новее блюд - не пересобирается
                build.update_catalog()
                self.assertEqual(search.load_foods.__wrapped__()[0], [{"name": "сухарики"}])

    def test_vocabulary_has_words_as_written_and_lemmas_frequent_first(self):
        vocabulary = build.build_vocabulary([{"name": "бутерброд с рыбой"}, {"name": "рыба", "names": ["рыбка"]}])
        self.assertEqual(vocabulary["р"], ["рыба", "рыбка", "рыбой"])  # рыба: 3 раза, рыбка: 2 (слово и форма), рыбой: 1



class RealCatalogTest(unittest.TestCase):
    def best(self, query):
        candidates = search.retrieve_candidates(search.generate_subqueries(search.parse_foods(query)))
        return max((candidate["matched"] for candidate in candidates), default=None)

    def test_query_keys_meet_catalog_keys(self):
        self.assertAlmostEqual(self.best("салат цезарь с курицей"), 0.7)
        self.assertAlmostEqual(self.best("жареная куриная грудка"), 0.8)
        self.assertAlmostEqual(self.best("гречка на воде"), 0.8)
        self.assertAlmostEqual(self.best("куриная грудка пятерочка"), 0.9)
        self.assertIsNone(self.best("xyzzy"))

    def test_dish_is_found_by_any_of_its_cooks(self):
        # «артишок»: cooks ["raw", "frozen"]
        self.assertAlmostEqual(self.best("артишок сырой"), 0.8)
        self.assertAlmostEqual(self.best("артишок замороженный"), 0.8)

    def test_search_picks_dish_with_query_name_brand_and_cook(self):
        found = search.search("куриная грудка")
        self.assertEqual((found["confidence"], found.get("brand"), found.get("cooks")), (1.0, None, None))
        self.assertIn("fried", search.search("жареная куриная грудка")["cooks"])
        self.assertIn("cookedWithWater", search.search("гречка на воде")["cooks"])
        found = search.search("минтай на пару в мультиварке")
        self.assertEqual((found["name"], found["cooks"], found["equipment"], found["confidence"]),
                         ("минтай", ["steamed"], "multicooker", 1.0))
        self.assertEqual(search.search("чипсы лейс")["brand"], "lays")
        self.assertEqual(search.search("кока кола")["brand"], "cocaCola")
        self.assertIn("3.2%", search.search("молоко 3.2%")["name"])
        self.assertIsNone(search.search("xyzzy"))
        self.assertIsNone(search.search(""))

    def test_whole_query_picks_among_corrections(self):
        self.assertEqual(search.search("поник сливочный крем")["name"], "пончик сливочный крем")
        self.assertEqual(search.search("яичный хлеб, толты")["name"], "яичный хлеб, тосты")
        self.assertEqual(search.search("слат")["name"], "салат")  # при равном совпадении - первый вариант, а не «скат»
        self.assertEqual(search.search("вкусный борщ")["name"], "борщ")

    def test_searches_do_not_change_each_other_or_catalog(self):
        first = search.search("куриная грудка")
        search.search("грудка")  # то же блюдо среди кандидатов, но с меньшей уверенностью
        self.assertEqual(first["confidence"], 1.0)
        self.assertFalse(any("confidence" in food or "matched" in food for food in search.load_foods()[0]))


class CatalogDataTest(unittest.TestCase):
    def test_calories_match_macros_or_are_known_exceptions(self):
        """Калории - не дальше 35% от расчета по белкам, жирам, углеводам и спирту (4, 9, 4, 7 ккал на грамм); клетчатка
        в углеводах - от 0 до 2 ккал на грамм. Исключения (подсластители, кислоты, записи на проверку) -
        ru/energy_exceptions.json."""
        exceptions = json.loads((build.DIR / "energy_exceptions.json").read_text(encoding="utf-8"))
        for food in build.read_foods():
            nutrients = {key: value for key, value in (food.get("nutrients") or {}).items() if value != 0.001}
            if str(food["id"]) in exceptions or not all(key in nutrients for key in ("energy", "protein", "fat", "carbohydrate")):
                continue
            base = 4 * nutrients["protein"] + 9 * nutrients["fat"] + 7 * nutrients.get("alcohol", 0)
            fiber = nutrients.get("fiber", 0)
            low = base + 4 * max(nutrients["carbohydrate"] - fiber, 0)
            high = base + 4 * nutrients["carbohydrate"] + 2 * fiber
            energy = nutrients["energy"]
            with self.subTest(food["name"]):
                self.assertTrue(max(energy, low) < 20 or 0.65 * low <= energy <= high / 0.65, (energy, low, high))

    def test_portion_is_in_grams_not_liters(self):
        """Порция sizes.middle - в граммах: доля грамма у напитка - это литры (0.4 вместо 400)."""
        for food in build.read_foods():
            with self.subTest(food["name"]):
                self.assertGreaterEqual(food.get("sizes", {}).get("middle", 1), 1)

    def test_names_are_not_empty(self):
        """Нет альтернативных названий - нет и поля names (пустой список ломает синтетические запросы бенчмарка)."""
        self.assertEqual([food["id"] for food in build.read_foods() if "names" in food and not food["names"]], [])

    def test_sizes_over_10_grams_are_whole(self):
        """Вес порции больше 10 г - целый: десятые доли у такой порции не имеют смысла (enrich.WHOLE_GRAMS)."""
        for food in build.read_foods():
            with self.subTest(food["name"]):
                self.assertEqual([key for key, grams in food.get("sizes", {}).items() if grams > 10 and grams % 1], [])

    def test_every_dish_has_its_own_permanent_id(self):
        ids = [food.get('id') for food in build.read_foods()]
        self.assertTrue(all(isinstance(id, int) and id > 0 for id in ids))
        self.assertEqual(len(set(ids)), len(ids))

    def test_no_two_dishes_with_same_name_brand_cooks_and_equipment(self):
        keys = Counter((food["name"], food.get("brand"), tuple(food.get("cooks") or ()), food.get("equipment"))
                       for food in build.read_foods())
        self.assertEqual([key for key, count in keys.items() if count > 1], [])


class GetConfidenceTest(unittest.TestCase):
    FULL = {"nutrients": {"energy": 1}, "vitamins": {"c": 1}, "minerals": {"k": 1}}

    def confidence(self, query, **dish):
        return search.get_confidence(search.parse_foods(query), {**self.FULL, **dish})

    def test_same_name_in_any_order_and_form_gives_1(self):
        self.assertEqual(self.confidence("куриная грудка", name="грудки куриные"), 1.0)
        self.assertEqual(self.confidence("банан", name="молоко"), 0.0)

    def test_missing_query_word_is_worse_than_extra_dish_word(self):
        extra = self.confidence("куриная грудка", name="куриная грудка без кожи")
        missing = self.confidence("куриная грудка", name="грудка")
        self.assertGreater(1.0, extra)
        self.assertGreater(extra, missing)

    def test_names_count_slightly_less_than_name(self):
        self.assertEqual(self.confidence("каннеллони", name="cannelloni", names=["каннеллони"]), search.ALTERNATIVE_NAME)
        self.assertEqual(self.confidence("каннеллони", name="каннеллони", names=["cannelloni"]), 1.0)

    def test_latin_word_of_dish_is_compared_with_cyrillic_after_transliteration(self):
        self.assertEqual(search.word_similarity("киндер", "kinder"), 1.0)
        self.assertEqual(self.confidence("кола зеро", name="кола zero"), 1.0)

    def test_requested_brand_then_no_brand_then_other_brand(self):
        same = self.confidence("чипсы лейс", name="чипсы", brand="lays")
        none = self.confidence("чипсы лейс", name="чипсы")
        other = self.confidence("чипсы лейс", name="чипсы", brand="pringles")
        self.assertEqual(same, 1.0)
        self.assertGreater(none, other)
        self.assertGreater(same, none)

    def test_without_cook_in_query_plain_product_wins_over_processed(self):
        plain = self.confidence("помидор", name="помидор", cooks=["fresh"])
        self.assertEqual(plain, search.COOK_PLAIN)
        self.assertGreater(plain, self.confidence("помидор", name="помидор", cooks=["airDried"]))
        self.assertGreater(self.confidence("помидор", name="помидор"), plain)
        self.assertEqual(self.confidence("помидор", name="помидор", cooks=["fresh", "frozen"]), search.COOK_EXTRA)
        self.assertEqual(search.search("помидор")["cooks"], ["fresh"])

    def test_without_cook_in_query_cooked_wins_over_raw_meat_and_grain(self):
        fish = {"protein": 19, "fat": 4, "energy": 117, "water": 77}
        millet = {"protein": 11, "fat": 4, "energy": 378, "water": 9}
        self.assertTrue(search.raw_food(fish) and search.raw_food(millet))
        self.assertFalse(search.raw_food({"protein": 3, "energy": 23, "water": 91}))  # шпинат
        self.assertFalse(search.raw_food({"protein": 21, "fat": 50, "energy": 579, "water": 4}))  # миндаль
        raw = self.confidence("камбала", name="камбала", cooks=["raw"], nutrients=fish)
        self.assertEqual(raw, search.COOK_RAW)
        self.assertGreater(self.confidence("камбала", name="камбала", cooks=["boiled"], nutrients=fish), raw)
        self.assertEqual(search.search("пшено")["cooks"], ["cookedWithWater"])
        self.assertNotIn("raw", search.search("камбала")["cooks"])

    def test_without_brand_in_query_generic_dish_wins(self):
        self.assertGreater(self.confidence("чипсы", name="чипсы"), self.confidence("чипсы", name="чипсы", brand="lays"))

    def test_query_of_only_brand_is_like_any_dish_of_brand_by_half(self):
        self.assertEqual(self.confidence("лейс", name="чипсы", brand="lays"), search.EMPTY_NAME)
        self.assertEqual(self.confidence("лейс", name="чипсы", brand="pringles"), search.EMPTY_NAME * search.BRAND_OTHER)

    def test_brand_word_is_not_a_typo_of_name_word(self):
        self.assertEqual(search.word_similarity("milka", "milk"), 0.0)

    def test_brand_named_in_query_is_not_extra(self):
        self.assertEqual(self.confidence("кока кола", name="кока-кола", brand="cocaCola"), 1.0)

    def test_requested_cook_is_any_of_dish_stages(self):
        query = "жареная куриная грудка"
        same = self.confidence(query, name="куриная грудка", cooks=["frozen", "fried"])
        none = self.confidence(query, name="куриная грудка")
        other = self.confidence(query, name="куриная грудка", cooks=["boiled"])
        self.assertEqual(same, 1.0)
        self.assertGreater(none, other)
        self.assertGreater(same, none)
        self.assertGreater(self.confidence("яблоко", name="яблоко"), self.confidence("яблоко", name="яблоко", cooks=["baked"]))

    def test_same_prep_is_worse_than_same_cook_and_better_than_no_cook(self):
        # «жареная» - fried; у грудки «жареное на масле» (friedInOil) - тот же общий способ fried
        query = "жареная куриная грудка"
        self.assertEqual(self.confidence(query, name="куриная грудка", cooks=["friedInOil"]), search.COOK_PREP)
        self.assertGreater(search.COOK_PREP, self.confidence(query, name="куриная грудка"))
        self.assertEqual(self.confidence("запеченная курица", name="курица", cooks=["baked"]), search.COOK_PREP)
        self.assertLess(self.confidence("запеченная курица", name="курица", cooks=["fried"]), search.COOK_PREP / 1.5)

    def test_requested_equipment_then_usual_cooks_then_other(self):
        usual = {"oven": {"ovenBaked"}}
        with mock.patch.object(search, "equipment_cooks", return_value=usual):
            query = "курица в духовке"
            same = self.confidence(query, name="курица", cooks=["ovenBaked"], equipment="oven")
            missing = self.confidence(query, name="курица", cooks=["ovenBaked"])
            other = self.confidence(query, name="курица", cooks=["fried"], equipment="grill")
            raw = self.confidence(query, name="курица")
            unknown = self.confidence("плов в казане", name="плов", cooks=["stewed"])
        self.assertEqual(same, search.COOK_EXTRA)  # способа в запросе нет, у блюда есть
        self.assertEqual(missing, search.COOK_EXTRA * search.EQUIPMENT_MISSING)
        self.assertEqual(other, search.COOK_EXTRA * search.EQUIPMENT_OTHER)
        self.assertEqual(raw, search.EQUIPMENT_OTHER)
        self.assertEqual(unknown, search.COOK_EXTRA * search.EQUIPMENT_MISSING)  # у казана обычных этапов нет
        self.assertEqual(self.confidence("минтай на пару в мультиварке", name="минтай", cooks=["steamed"],
                                         equipment="multicooker"), 1.0)

    def test_without_equipment_in_query_dish_without_it_wins(self):
        self.assertGreater(self.confidence("курица", name="курица", cooks=["ovenBaked"]),
                           self.confidence("курица", name="курица", cooks=["ovenBaked"], equipment="oven"))

    def test_equipment_cooks_are_cooks_met_with_it_in_catalog(self):
        foods = [{"name": "курица", "cooks": ["ovenBaked"], "equipment": "oven"},
                 {"name": "пирог", "cooks": ["baked"], "equipment": "oven"}, {"name": "суп", "cooks": ["boiled"]}]
        with mock.patch.object(search, "load_foods", return_value=(foods, {}, {})):
            self.assertEqual(search.equipment_cooks.__wrapped__(), {"oven": {"ovenBaked", "baked"}})

    def test_own_brand_and_cook_words_in_dish_name_do_not_hurt(self):
        self.assertEqual(self.confidence("жареная куриная грудка", name="жареная куриная грудка", cooks=["fried"]), 1.0)
        self.assertEqual(self.confidence("чипсы лейс", name="лейс чипсы", brand="lays"), 1.0)
        self.assertEqual(self.confidence("курица гриль", name="курица-гриль", equipment="grill"), 1.0)

    def test_typo_counts_partly_but_numbers_and_negations_only_exactly(self):
        self.assertTrue(0.8 < self.confidence("куриная грутка", name="куриная грудка") < 1.0)
        self.assertEqual(search.word_similarity("малина", "калина"), 0.0)
        self.assertEqual(self.confidence("молоко 3.2%", name="молоко 2.5%"), 0.5)
        self.assertLess(self.confidence("кофе без сахара", name="кофе с сахаром"), self.confidence("кофе без сахара", name="кофе"))

    def test_word_only_of_purpose_counts_little(self):
        self.assertEqual(self.confidence("приправа для супа", name="приправа для супа"), 1.0)
        self.assertEqual(self.confidence("для супа приправа", name="приправа для супа"), 1.0)
        self.assertLess(self.confidence("суп", name="приправа для супа"), self.confidence("суп", name="суп по-турински"))
        self.assertGreater(self.confidence("приправа суп", name="приправа для супа"), self.confidence("приправа суп", name="приправа"))

    def test_without_allergen_or_sugar_is_met_by_data_and_named_is_better(self):
        lactose = {"allergens": ["cowsMilk", "lactose"]}
        self.assertGreater(self.confidence("молоко без лактозы", name="кокосовое молоко"),
                           self.confidence("молоко без лактозы", name="молоко", **lactose))
        self.assertGreater(self.confidence("молоко без лактозы", name="безлактозное молоко"),
                           self.confidence("молоко без лактозы", name="кокосовое молоко"))
        sugar = {"nutrients": {"energy": 1, "free_sugar": 10.6}}
        self.assertGreater(self.confidence("кола без сахара", name="кола", nutrients={"energy": 1, "free_sugar": 0}),
                           self.confidence("кола без сахара", name="кола", **sugar))
        self.assertEqual(self.confidence("кола без сахара", name="кола", nutrients={"energy": 1, "free_sugar": 0.001}),
                         self.confidence("кола без сахара", name="кола", **sugar))  # неизвестно - не выполняет

    def test_catalog_word_taken_for_function_word_is_kept(self):
        self.assertLess(self.confidence("пиво", name="пиво эль"), 1.0)
        self.assertEqual(self.confidence("эль", name="пиво эль"), self.confidence("пиво", name="пиво эль"))

    def test_more_complete_data_wins_among_same_dishes(self):
        partial = search.get_confidence(search.parse_foods("банан"), {"name": "банан", "nutrients": {"energy": 1}})
        self.assertAlmostEqual(partial, 1 - search.DATA_WEIGHT * 2 / 3)  # нет 2 из 3 разделов
        self.assertGreater(self.confidence("банан", name="банан"), partial)

    def test_section_of_only_estimates_is_not_data(self):
        food = {"name": "банан", "nutrients": {"energy": 1}, "vitamins": {"c": 8.7}, "minerals": {"k": 358},
                "estimated": ["vitamins.c", "minerals.k"]}
        self.assertAlmostEqual(search.get_confidence(search.parse_foods("банан"), food), 1 - search.DATA_WEIGHT * 2 / 3)


class AmountTest(unittest.TestCase):
    def parse(self, query):
        rest, amount = search.parse_amount(query)
        return search.tokenize(rest), amount and (amount["value"], amount["unit"])

    def test_number_with_unit_before_or_after_name(self):
        self.assertEqual(self.parse("200 г гречки"), (("гречки",), (200, "g")))
        self.assertEqual(self.parse("гречка 200г"), (("гречка",), (200, "g")))
        self.assertEqual(self.parse("0,5 л кефира"), (("кефира",), (0.5, "l")))
        self.assertEqual(self.parse("яйца 3 шт"), (("яйца",), (3, "piece")))
        self.assertEqual(self.parse("2 ч. л. сахара"), (("сахара",), (2, "tsp")))
        self.assertEqual(self.parse("2 стакана молока"), (("молока",), (2, "cup")))
        self.assertEqual(self.parse("2 бокала вина"), (("вина",), (2, "glass")))

    def test_serving_without_number_before_genitive_is_one(self):
        self.assertEqual(self.parse("стакан молока"), (("молока",), (1, "cup")))
        self.assertEqual(self.parse("кусок пиццы"), (("пиццы",), (1, "chunk")))  # кусок - не штука целиком
        self.assertEqual(self.parse("большой стакан молока"), (("большой", "молока"), (1, "cup")))

    def test_halves_fractions_and_number_words(self):
        self.assertEqual(self.parse("полстакана молока"), (("молока",), (0.5, "cup")))
        self.assertEqual(self.parse("пол-литра молока"), (("молока",), (0.5, "l")))
        self.assertEqual(self.parse("1/2 стакана риса"), (("риса",), (0.5, "cup")))
        self.assertEqual(self.parse("полтора литра воды"), (("воды",), (1.5, "l")))
        self.assertEqual(self.parse("пара бананов"), (("бананов",), (2, "piece")))

    def test_number_at_start_before_counted_word_is_pieces(self):
        self.assertEqual(self.parse("2 яйца"), (("яйца",), (2, "piece")))
        self.assertEqual(self.parse("5 пельменей"), (("пельменей",), (5, "piece")))
        self.assertEqual(self.parse("1 банан"), (("банан",), (1, "piece")))

    def test_whole_number_at_end_is_pieces(self):
        """Целое число в конце - штуки, если в каталоге оно не часть названия после того же слова (numbered_ends)."""
        self.assertEqual(self.parse("яйца 2"), (("яйца",), (2, "piece")))
        self.assertEqual(self.parse("пицца 4"), (("пицца",), (4, "piece")))  # «пицца 4 сыра» - четыре сыра
        for query in ("балтика 3", "творог 5", "ессентуки 17", "кофе 3 в 1", "гречка 200", "кола 0"):
            self.assertIsNone(self.parse(query)[1], query)

    def test_numbers_and_serving_words_of_names_stay(self):
        for query in ("кефир 2%", "кефир 2 %", "5 творог", "балтика 3", "7up", "4 сезона овощи", "яблочные дольки",
                      "полба", "котлеты на пару", "водка 40 градусов", "картофельные дольки в кожуре",
                      "пельмени горячая штучка с мясом", "чебупицца горячая штучка пепперони"):
            self.assertEqual(self.parse(query), (search.tokenize(query), None), query)

    def test_amount_after_preposition_is_of_other_food(self):
        for query in ("печенье с кусочками шоколада", "чай с двумя ложками сахара", "йогурт с кусочками персика",
                      "печенье, шоколадные кусочки, мягкое"):
            self.assertIsNone(self.parse(query)[1], query)
        self.assertEqual(self.parse("кофе с молоком 200 мл")[1], (200, "ml"))

    def test_catalog_names_are_not_amounts(self):
        # Названия, которые читаются как количество: «кусок курицы» - и запрос «кусок курицы»
        amounts = {"кусок курицы", "ломтик энергии", "ломтики лосося", "салат дольки фруктов",
                   "баренцев окинэль ломтики филе", "горбуша рыбная миля кусочки холодного копчения косичка"}
        names = {name for food in search.load_foods()[0] for name in [food["name"], *(food.get("names") or [])]}
        self.assertEqual({name for name in names if search.parse_amount(name)[1]}, amounts)

    def test_grams_by_unit_and_sizes_of_food(self):
        food = {"sizes": {"cup": 230, "piece": 60}}
        self.assertEqual(search.amount_of({"value": 0.5, "unit": "kg"}, food), {"value": 500, "unit": "g", "grams": 500})
        self.assertEqual(search.amount_of({"value": 240, "unit": "ml"}, food)["grams"], 230)  # плотность по стакану
        self.assertEqual(search.amount_of({"value": 240, "unit": "ml"}, {})["grams"], 240)  # как вода
        self.assertEqual(search.amount_of({"value": 2, "unit": "piece"}, food)["grams"], 120)
        self.assertEqual(search.amount_of({"value": 1, "unit": "piece"}, {"sizes": {"middle": 466}})["grams"], 466)
        self.assertIsNone(search.amount_of({"value": 1, "unit": "plate"}, food)["grams"])

    def test_chunk_and_slice_are_not_whole_piece(self):
        def grams(unit, sizes):
            return search.amount_of({"value": 1, "unit": unit}, {"sizes": sizes})["grams"]
        self.assertEqual(grams("chunk", {"piece": 275, "slice": 17.5}), 17.5)  # тостовый хлеб: ломоть, не буханка
        self.assertEqual(grams("chunk", {"piece": 50}), 50)  # сыр
        self.assertEqual(grams("chunk", {"middle": 174}), 174)  # пицца: порция
        self.assertIsNone(grams("chunk", {"piece": 1500}))  # тушка курицы - целое
        self.assertIsNone(grams("slice", {"piece": 130}))  # апельсин целиком - не долька
        self.assertEqual(grams("slice", {"slice": 20, "piece": 600}), 20)
        self.assertEqual(grams("pack", {"pack": 400, "large": 200}), 400)
        self.assertEqual(grams("pack", {"large": 200, "middle": 150, "cup": 240}), 200)  # без своего веса - large
        self.assertIsNone(grams("pack", {"middle": 282, "piece": 12}))  # порция пельменей - не пачка
        self.assertEqual(grams("glass", {"glass": 150, "cup": 240}), 150)  # бокал вина
        self.assertEqual(grams("glass", {"cup": 240}), 240)  # бокал сока - стакан

    def test_counted_dish_without_piece_is_portions(self):
        def grams(query):
            food = search.search(query)
            return food["name"], food["amount"]["grams"]
        self.assertEqual(grams("2 борща"), ("борщ", 932))  # без piece штука - порция
        self.assertEqual(grams("3 сырника"), ("сырники", 198))
        name, weight = grams("5 пельменей")  # у пельменей порция - несколько штук: свой piece
        self.assertEqual(name, "пельмени")
        self.assertLess(weight, 100)

    def test_amount_does_not_lower_confidence_and_is_returned(self):
        food = search.search("200 г гречки")
        self.assertEqual(food["confidence"], search.search("гречка")["confidence"])
        self.assertEqual(food["amount"], {"value": 200, "unit": "g", "grams": 200})
        self.assertNotIn("amount", search.search("гречка"))


class QueryCleanupTest(unittest.TestCase):

    def test_typos_are_corrected_to_nearest_frequent_catalog_word(self):
        self.assertEqual(search.correct_spelling("гричка на воде"), ["гречка на воде"])
        self.assertEqual(search.correct_spelling("шоколат")[0], "шоколад")  # а не «шоколайт»: правок столько же, но реже
        self.assertEqual(search.correct_spelling("стейк рбай")[0], "стейк рибай")  # а не «рай»: буквы чаще пропускают
        self.assertEqual(search.correct_spelling("оливъе")[0], "оливье")  # кириллица раньше латиницы (olive)

    def test_catalog_words_brands_and_numbers_are_not_corrected(self):
        self.assertEqual(search.correct_spelling("вкусный борщ"), ["вкусный борщ"])
        self.assertEqual(search.correct_spelling("чипсы лейс"), ["чипсы лейс"])
        self.assertEqual(search.correct_spelling("молоко 3,2"), ["молоко 3.2"])

    def test_dictionary_word_missing_from_catalog_stays_first_and_is_corrected_by_one_edit(self):
        self.assertEqual(search.correct_word("поник"), ["поник", "пончик"])
        self.assertEqual(search.correct_word("ряжена"), ["ряжена", "ряженка"])

    def test_equally_close_words_are_all_kept(self):
        self.assertEqual(search.correct_word("толты"), ["торт", "тост", "тосты"])
        self.assertEqual(search.correct_spelling("хлеб толты"), ["хлеб торт", "хлеб тост", "хлеб тосты"])

    def test_colloquial_word_becomes_usual_name_but_catalog_word_stays_first(self):
        self.assertEqual(search.correct_word("пельмешки"), ["пельмени"])
        self.assertEqual(search.correct_word("чайку"), ["чай"])  # любая форма
        self.assertEqual(search.correct_spelling("бутер с сыром"), ["бутерброд с сыром"])
        self.assertEqual(search.correct_word("котлетки"), ["котлетки", "котлета"])  # «свиные котлетки» в каталоге
        self.assertEqual(search.search("котлетка")["name"], "котлета")
        self.assertEqual(search.search("свиные котлетки")["name"], "свиные котлетки")

    def test_colloquial_file_is_sorted_and_names_are_found(self):
        table = search.read_table("colloquial")
        self.assertEqual(list(table), sorted(table))
        for word, name in table.items():
            with self.subTest(word):
                self.assertNotEqual(search.rank(name), [])

    def test_query_variants_are_limited(self):
        variants = search.correct_spelling("толты толты толты")
        self.assertEqual(len(variants), search.SPELLING_VARIANTS)
        self.assertEqual(variants[0], "торт торт торт")


class SearchTest(unittest.TestCase):
    def run_search(self, candidates, confidences):
        with mock.patch.object(search, "parse_foods", return_value=[]), \
                mock.patch.object(search, "retrieve_candidates", return_value=candidates), \
                mock.patch.object(search, "get_confidence", side_effect=confidences):
            return search.search("запрос")

    def test_get_confidence_sees_parsed_foods(self):
        foods = [{"name": "кола", "brand": None, "cook": None, "confidence": 1.0}]
        with mock.patch.object(search, "parse_foods", return_value=foods), \
                mock.patch.object(search, "retrieve_candidates", return_value=[{"id": 1}]), \
                mock.patch.object(search, "get_confidence", return_value=0.5) as get_confidence:
            search.search("кола")
        get_confidence.assert_called_once_with(foods, {"id": 1, "confidence": 0.5})

    def test_best_candidate_wins_and_first_on_tie(self):
        candidates = [{"id": 1}, {"id": 2}, {"id": 3}]
        self.assertEqual(self.run_search(candidates, [0.4, 0.9, 0.9])["id"], 2)

    def test_no_candidates_gives_none(self):
        self.assertIsNone(self.run_search([], []))


if __name__ == "__main__":
    unittest.main()
