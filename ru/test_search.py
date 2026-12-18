import json
import pickle
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

import search

if search.LANGUAGE != 'ru':
    raise unittest.SkipTest('тесты русской сборки (LANGUAGE=ru)')

import ru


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

    def test_hyphen_splits_and_glued_tokens_stay(self):
        self.assertEqual(search.tokenize("Кока-кола 7up"), ("кока", "кола", "7up"))


class FindBrandsTest(unittest.TestCase):
    BRANDS = {"чудо": "чудо", "4 сезона": "4 сезона", "магнит": "магнит", "магнит свежесть": "магнит свежесть",
              "burger king": "бургер кинг", "бургер кинг": "бургер кинг"}

    def find(self, query):
        with mock.patch.object(search, "BRANDS", self.BRANDS):
            return search.find_brands(search.tokenize(query))

    def test_no_brand_option_is_first_and_always_there(self):
        self.assertEqual(self.find("молоко"), [(set(), None)])
        self.assertEqual(self.find("йогурт чудо"), [(set(), None), ({1}, "чудо")])

    def test_multiword_brand_gives_all_its_token_indexes(self):
        self.assertEqual(self.find("йогурт 4 сезона клубника"), [(set(), None), ({1, 2}, "4 сезона")])

    def test_all_variants_including_overlapping(self):
        self.assertEqual(self.find("магнит свежесть молоко"),
                         [(set(), None), ({0}, "магнит"), ({0, 1}, "магнит свежесть")])

    def test_any_spelling_gives_the_one_catalog_brand(self):
        self.assertEqual(self.find("burger king"), [(set(), None), ({0, 1}, "бургер кинг")])
        self.assertEqual(self.find("бургер кинг"), [(set(), None), ({0, 1}, "бургер кинг")])

    def test_words_must_be_adjacent_and_whole(self):
        self.assertEqual(self.find("магнитный свежесть"), [(set(), None)])
        self.assertEqual(self.find("4 вкусных сезона"), [(set(), None)])


class BrandsFileTest(unittest.TestCase):
    def test_one_brand_per_phrase(self):
        self.assertTrue(all(isinstance(brand, str) and brand for brand in search.BRANDS.values()))
        self.assertNotIn("", search.BRANDS)
        self.assertEqual(search.BRANDS["ашан"], "ашан")
        self.assertEqual(search.BRANDS["крошка картошка"], "крошка-картошка")
        self.assertEqual(search.BRANDS["лейс"], "lays")
        self.assertEqual(search.BRANDS["burger king"], "бургер кинг")
        self.assertEqual(search.BRANDS["бургер кинг"], "бургер кинг")

    def test_brand_with_apostrophe_is_found_by_real_brands(self):
        self.assertEqual(search.find_brands(search.tokenize("McDonald's бургер")), [(set(), None), ({0}, "макдоналдс")])


class FindCooksTest(unittest.TestCase):
    COOKS = {"жареный": "жареное", "гриль": "гриль", "на гриль": "жареное на гриле", "жареный на гриль": "жареное на гриле",
             "на пара": "на пару", "тушеный": "тушеное"}

    def find(self, query):
        with mock.patch.object(search, "COOKS", self.COOKS):
            return search.find_cooks(list(search.tokenize(query)))

    def test_no_cook_option_is_first_and_always_there(self):
        self.assertEqual(self.find("молоко"), [(set(), None)])
        self.assertEqual(self.find("курица жареная")[0], (set(), None))

    def test_any_word_form_gives_the_one_catalog_cook(self):
        for query, index in (("жареная курица", 0), ("курица жареная", 1), ("жареные крылья", 0), ("нет жареного", 1)):
            self.assertEqual(self.find(query), [(set(), None), ({index}, "жареное")], query)

    def test_yo_in_query_and_catalog_does_not_matter(self):
        self.assertEqual(self.find("тушёная капуста"), [(set(), None), ({0}, "тушеное")])
        self.assertEqual(self.find("капуста тушеная"), [(set(), None), ({1}, "тушеное")])

    def test_multiword_cook_gives_all_its_token_indexes(self):
        self.assertEqual(self.find("рыба на пару"), [(set(), None), ({1, 2}, "на пару")])

    def test_all_variants_including_overlapping(self):
        self.assertEqual(self.find("курица жареная на гриле"),
                         [(set(), None), ({1}, "жареное"), ({1, 2, 3}, "жареное на гриле"),
                          ({2, 3}, "жареное на гриле"), ({3}, "гриль")])

    def test_words_must_be_adjacent_and_whole(self):
        self.assertEqual(self.find("жареная на вкусном гриле"), [(set(), None), ({0}, "жареное"), ({3}, "гриль")])
        self.assertEqual(self.find("орехи на грильяже"), [(set(), None)])
        self.assertEqual(self.find("жареный на"), [(set(), None), ({0}, "жареное")])

    def test_empty_query_gives_only_no_cook_option(self):
        self.assertEqual(self.find(""), [(set(), None)])


class CooksFileTest(unittest.TestCase):
    def test_every_cook_is_a_catalog_cook(self):
        catalog = set()
        with open(search.FOODS, encoding="utf-8") as file:
            for line in file:
                catalog.update(json.loads(line).get("cooks", []))
        self.assertEqual(set(search.COOKS.values()) - catalog, set())

    def test_catalog_cooks_are_lists_of_single_stages(self):
        with open(search.FOODS, encoding="utf-8") as file:
            for line in file:
                food = json.loads(line)
                self.assertNotIn("cook", food)
                cooks = food.get("cooks", ["этап"])
                self.assertIsInstance(cooks, list)
                self.assertTrue(cooks, food["name"])
                for stage in cooks:
                    self.assertTrue(isinstance(stage, str) and stage, food["name"])
                    self.assertNotIn(",", stage, food["name"])
                    self.assertNotIn(" и ", stage, food["name"])

    def test_one_cook_per_phrase(self):
        self.assertTrue(all(isinstance(cook, str) and cook for cook in search.COOKS.values()))
        self.assertNotIn("", search.COOKS)
        self.assertEqual(search.COOKS["жареный"], "жареное")
        self.assertEqual(search.COOKS["на пара"], "на пару")
        self.assertNotIn("на гриль", search.COOKS)  # оборудование - в EQUIPMENT

    def test_phrases_of_file_in_any_form_become_tokens_in_normal_form(self):
        self.assertEqual(search.COOKS["горячий копчение"], "горячего копчения")  # в файле и «горячее копчение»
        for phrase in search.COOKS:
            self.assertEqual(" ".join(search.tokenize(phrase)), phrase)
            for word in phrase.split():
                normal_forms = {parse.normal_form.replace("ё", "е") for parse in ru.MORPH.parse(word)}
                self.assertIn(word, normal_forms, phrase)

    def test_real_table_on_real_queries(self):
        def cooks(query):
            return {cook for _, cook in search.find_cooks(list(search.tokenize(query))) if cook}
        self.assertEqual(cooks("Курица жареная"), {"жареное"})
        self.assertEqual(cooks("куриное бедро жареное на гриле"), {"жареное"})
        self.assertIn("вареное на воде", cooks("гречка на воде"))
        self.assertIn("на пару", cooks("брокколи на пару"))
        self.assertIn("холодного копчения", cooks("форель холодное копчение"))
        self.assertIn("вареное", cooks("колбаса вареной"))
        self.assertEqual(cooks("молоко"), set())
        self.assertEqual(cooks("сыр"), set())


class EquipmentFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(search.FOODS, encoding="utf-8") as file:
            cls.foods = [json.loads(line) for line in file]

    def equipment(self, query):
        return {equipment for _, equipment in search.find_equipment(list(search.tokenize(query))) if equipment}

    def test_phrases_in_any_form_give_one_equipment(self):
        self.assertEqual(self.equipment("минтай на пару в мультиварке"), {"мультиварка"})
        self.assertEqual(self.equipment("курица-гриль"), {"гриль"})
        self.assertEqual(self.equipment("куриное бедро на гриле"), {"гриль"})
        self.assertEqual(self.equipment("картофель во фритюре"), {"фритюр"})
        self.assertEqual(self.equipment("яйцо в микроволновой печи"), {"микроволновка"})
        self.assertEqual(self.equipment("яйцо в свч"), {"микроволновка"})
        self.assertEqual(self.equipment("курица в духовке"), {"духовка"})
        self.assertEqual(self.equipment("молоко"), set())
        self.assertEqual(search.find_equipment([]), [(set(), None)])

    def test_phrases_of_file_in_any_form_become_tokens_in_normal_form(self):
        self.assertTrue(all(isinstance(equipment, str) and equipment for equipment in search.EQUIPMENT.values()))
        for phrase in search.EQUIPMENT:
            self.assertEqual(" ".join(search.tokenize(phrase)), phrase)
            for word in phrase.split():
                normal_forms = {parse.normal_form.replace("ё", "е") for parse in ru.MORPH.parse(word)}
                self.assertIn(word, normal_forms, phrase)

    def test_catalog_equipment_is_one_string_found_by_table(self):
        values = set(search.EQUIPMENT.values())
        for food in self.foods:
            if "equipment" in food:
                self.assertIsInstance(food["equipment"], str, food["name"])
                self.assertIn(food["equipment"], values, food["name"])

    def test_cooks_have_no_equipment(self):
        # «на пару в мультиварке» -> cooks ["на пару"], equipment "мультиварка"
        for food in self.foods:
            for stage in food.get("cooks", []):
                self.assertEqual(self.equipment(stage), set(), food["name"])
        minced = [food for food in self.foods if food["name"] == "минтай" and food.get("equipment") == "мультиварка"]
        self.assertEqual([food["cooks"] for food in minced], [["на пару"]])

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
        self.assertIn({"name": "курица", "brand": None, "cook": "жареное", "equipment": None, "confidence": 1.0}, foods)
        self.assertIn({"name": "жареный курица", "brand": None, "cook": None, "equipment": None, "confidence": 1.0},
                      foods)

    def test_parse_foods_separates_cook_and_equipment(self):
        foods = search.parse_foods("минтай на пару в мультиварке")
        self.assertIn({"name": "минтай", "brand": None, "cook": "на пару", "equipment": "мультиварка",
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
                           equipment=self.NONE + [({3, 4}, "мультиварка")])
        self.assertEqual(
            [(f["name"], f["cook"], f["equipment"]) for f in foods],
            [("в мультиварке на пару рыба", None, None), ("на пару рыба", None, "мультиварка"),
             ("в мультиварке рыба", "пар", None), ("рыба", "пар", "мультиварка")],
        )

    def test_overlapping_cook_and_equipment_are_not_combined(self):
        foods = self.parse("гриль", cooks=self.NONE + [({0}, "жарка")], equipment=self.NONE + [({0}, "гриль")])
        self.assertEqual([(f["name"], f["cook"], f["equipment"]) for f in foods],
                         [("гриль", None, None), ("", None, "гриль"), ("", "жарка", None)])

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
        foods = self.parse("гриль", brands=self.NONE + [({0}, "гриль")], cooks=self.NONE + [({0}, "жарка")])
        self.assertEqual(
            [(f["name"], f["brand"], f["cook"]) for f in foods],
            [("гриль", None, None), ("", None, "жарка"), ("", "гриль", None)],
        )

    def test_query_of_only_brand_gives_empty_name_and_brand_key(self):
        foods = self.parse("лейс", brands=self.NONE + [({0}, "lays")], names=search.compile_names)
        self.assertIn({"name": "", "brand": "lays", "cook": None, "equipment": None, "confidence": 1.0}, foods)
        self.assertEqual(search.generate_subqueries(foods), {"лейс": 0.7, "lays": 0.5})


class GenerateSubqueriesTest(unittest.TestCase):
    def food(self, name, brand=None, cook=None, confidence=1.0):
        return {"name": name, "brand": brand, "cook": cook, "confidence": confidence}

    def test_weight_is_confidence_times_combination(self):
        subqueries = search.generate_subqueries([self.food("кола", brand="пепси", confidence=0.5)])
        weights = sorted(subqueries.values())
        self.assertEqual(weights, [0.5 * 0.7, 0.5 * 0.9])

    def test_missing_fields_skip_combinations(self):
        self.assertEqual(len(search.generate_subqueries([self.food("кола")])), 1)
        self.assertEqual(len(search.generate_subqueries([self.food("кола", cook="жарка", brand="x")])), 4)

    def test_brand_alone_is_a_key_only_without_name(self):
        self.assertEqual(search.generate_subqueries([self.food("", brand="пепси")]), {"пепси": 0.5})
        self.assertNotIn("пепси", search.generate_subqueries([self.food("кола", brand="пепси")]))

    def test_heaviest_weight_wins_for_same_key(self):
        subqueries = search.generate_subqueries([self.food("кола", confidence=0.4), self.food("кола", confidence=1.0)])
        self.assertEqual(list(subqueries.values()), [0.7])


class RetrieveCandidatesTest(unittest.TestCase):
    FOODS = [
        {"name": "куриная грудка", "cooks": ["жареное"]},
        {"name": "куриная грудка без кожи"},
        {"name": "чипсы", "brand": "lays", "cooks": ["жареное", "соленое"]},
        {"name": "cannelloni", "names": ["каннеллони"]},
    ]

    def retrieve(self, query, foods=None):
        with mock.patch.object(search, "load_foods", return_value=search.build_catalog(foods or self.FOODS)):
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
        search.build_index(self.FOODS)
        self.assertEqual(self.FOODS[3], {"name": "cannelloni", "names": ["каннеллони"]})

    def test_cook_and_brand_of_food_are_in_keys(self):
        self.assertAlmostEqual(self.best("жареная куриная грудка")["куриная грудка"], 0.8)
        self.assertAlmostEqual(self.best("чипсы лейс жареные")["чипсы"], 1.0)

    def test_every_cook_of_list_is_indexed(self):
        self.assertAlmostEqual(self.best("соленые чипсы lays")["чипсы"], 1.0)

    def test_names_are_indexed(self):
        self.assertEqual(self.best("каннеллони"), {"cannelloni": 0.7})

    def test_no_match_gives_empty_list(self):
        self.assertEqual(self.retrieve("борщ"), [])

    def test_candidates_are_copies_of_foods(self):
        candidates = self.retrieve("куриная грудка")
        self.assertEqual({candidate["name"] for candidate in candidates}, {"куриная грудка", "куриная грудка без кожи"})
        candidates[0]["confidence"] = 1.0
        self.assertEqual(self.FOODS[0], {"name": "куриная грудка", "cooks": ["жареное"]})

    def test_only_best_by_matched_pass_with_all_ties(self):
        foods = [{"name": name} for name in "абвгд"]
        index = {1: [(4, 1.0), (0, 0.5), (1, 1.0), (2, 0.2), (3, 0.5)]}
        with mock.patch.object(search, "load_foods", return_value=(foods, index, {})), \
                mock.patch.object(search, "CANDIDATES_MAX", 3):
            candidates = search.retrieve_candidates({1: 1.0})
        # 3 лучших: д, б (1.0) и а или г (0.5) - проходят оба с 0.5, но не в (0.2)
        self.assertEqual({candidate["name"] for candidate in candidates}, {"а", "б", "г", "д"})


class LoadFoodsTest(unittest.TestCase):
    def test_ready_catalog_file_is_used_instead_of_building(self):
        catalog = search.build_catalog([{"name": "чипсы"}])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.pickle"
            path.write_bytes(pickle.dumps(catalog))
            with mock.patch.object(search, "CATALOG", path), mock.patch.object(search, "build_catalog") as build:
                self.assertEqual(search.load_foods.__wrapped__(), catalog)
        build.assert_not_called()

    def test_without_catalog_file_it_is_built(self):
        with mock.patch.object(search, "CATALOG", Path("/nonexistent/catalog.pickle")), \
                mock.patch.object(search, "read_foods", return_value=[{"name": "чипсы"}]):
            foods, index, vocabulary = search.load_foods.__wrapped__()
        self.assertEqual((foods, index["чипсы"], vocabulary), ([{"name": "чипсы"}], [(0, 1.0)], {"ч": ["чипсы"]}))

    def test_vocabulary_has_words_as_written_and_lemmas_frequent_first(self):
        vocabulary = search.build_vocabulary([{"name": "бутерброд с рыбой"}, {"name": "рыба", "names": ["рыбка"]}])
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
        # «артишок»: cooks ["сырое", "замороженное"]
        self.assertAlmostEqual(self.best("артишок сырой"), 0.8)
        self.assertAlmostEqual(self.best("артишок замороженный"), 0.8)

    def test_search_picks_dish_with_query_name_brand_and_cook(self):
        found = search.search("куриная грудка")
        self.assertEqual((found["confidence"], found.get("brand"), found.get("cooks")), (1.0, None, None))
        self.assertIn("жареное", search.search("жареная куриная грудка")["cooks"])
        self.assertIn("вареное на воде", search.search("гречка на воде")["cooks"])
        found = search.search("минтай на пару в мультиварке")
        self.assertEqual((found["name"], found["cooks"], found["equipment"], found["confidence"]),
                         ("минтай", ["на пару"], "мультиварка", 1.0))
        self.assertEqual(search.search("чипсы лейс")["brand"], "lays")
        self.assertEqual(search.search("кока кола")["brand"], "coca-cola")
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

    def test_without_brand_in_query_generic_dish_wins(self):
        self.assertGreater(self.confidence("чипсы", name="чипсы"), self.confidence("чипсы", name="чипсы", brand="lays"))

    def test_query_of_only_brand_is_like_any_dish_of_brand_by_half(self):
        self.assertEqual(self.confidence("лейс", name="чипсы", brand="lays"), search.EMPTY_NAME)
        self.assertEqual(self.confidence("лейс", name="чипсы", brand="pringles"), search.EMPTY_NAME * search.BRAND_OTHER)

    def test_brand_word_is_not_a_typo_of_name_word(self):
        self.assertEqual(search.word_similarity("milka", "milk"), 0.0)

    def test_brand_named_in_query_is_not_extra(self):
        self.assertEqual(self.confidence("кока кола", name="кока-кола", brand="coca-cola"), 1.0)

    def test_requested_cook_is_any_of_dish_stages(self):
        query = "жареная куриная грудка"
        same = self.confidence(query, name="куриная грудка", cooks=["замороженное", "жареное"])
        none = self.confidence(query, name="куриная грудка")
        other = self.confidence(query, name="куриная грудка", cooks=["вареное"])
        self.assertEqual(same, 1.0)
        self.assertGreater(none, other)
        self.assertGreater(same, none)
        self.assertGreater(self.confidence("яблоко", name="яблоко"), self.confidence("яблоко", name="яблоко", cooks=["печеное"]))

    def test_requested_equipment_then_usual_cooks_then_other(self):
        usual = {"духовка": {"запеченное"}}
        with mock.patch.object(search, "equipment_cooks", return_value=usual):
            query = "курица в духовке"
            same = self.confidence(query, name="курица", cooks=["запеченное"], equipment="духовка")
            missing = self.confidence(query, name="курица", cooks=["запеченное"])
            other = self.confidence(query, name="курица", cooks=["жареное"], equipment="гриль")
            raw = self.confidence(query, name="курица")
            unknown = self.confidence("плов в казане", name="плов", cooks=["тушеное"])
        self.assertEqual(same, search.COOK_EXTRA)  # способа в запросе нет, у блюда есть
        self.assertEqual(missing, search.COOK_EXTRA * search.EQUIPMENT_MISSING)
        self.assertEqual(other, search.COOK_EXTRA * search.EQUIPMENT_OTHER)
        self.assertEqual(raw, search.EQUIPMENT_OTHER)
        self.assertEqual(unknown, search.COOK_EXTRA * search.EQUIPMENT_MISSING)  # у казана обычных этапов нет
        self.assertEqual(self.confidence("минтай на пару в мультиварке", name="минтай", cooks=["на пару"],
                                         equipment="мультиварка"), 1.0)

    def test_without_equipment_in_query_dish_without_it_wins(self):
        self.assertGreater(self.confidence("курица", name="курица", cooks=["запеченное"]),
                           self.confidence("курица", name="курица", cooks=["запеченное"], equipment="духовка"))

    def test_equipment_cooks_are_cooks_met_with_it_in_catalog(self):
        foods = [{"name": "курица", "cooks": ["запеченное"], "equipment": "духовка"},
                 {"name": "пирог", "cooks": ["печеное"], "equipment": "духовка"}, {"name": "суп", "cooks": ["вареное"]}]
        with mock.patch.object(search, "load_foods", return_value=(foods, {}, {})):
            self.assertEqual(search.equipment_cooks.__wrapped__(), {"духовка": {"запеченное", "печеное"}})

    def test_own_brand_and_cook_words_in_dish_name_do_not_hurt(self):
        self.assertEqual(self.confidence("жареная куриная грудка", name="жареная куриная грудка", cooks=["жареное"]), 1.0)
        self.assertEqual(self.confidence("чипсы лейс", name="лейс чипсы", brand="lays"), 1.0)
        self.assertEqual(self.confidence("курица гриль", name="курица-гриль", equipment="гриль"), 1.0)

    def test_typo_counts_partly_but_numbers_and_negations_only_exactly(self):
        self.assertTrue(0.8 < self.confidence("куриная грутка", name="куриная грудка") < 1.0)
        self.assertEqual(search.word_similarity("малина", "калина"), 0.0)
        self.assertEqual(self.confidence("молоко 3.2%", name="молоко 2.5%"), 0.5)
        self.assertLess(self.confidence("кофе без сахара", name="кофе с сахаром"), self.confidence("кофе без сахара", name="кофе"))

    def test_more_complete_data_wins_among_same_dishes(self):
        partial = search.get_confidence(search.parse_foods("банан"), {"name": "банан", "nutrients": {"energy": 1}})
        self.assertAlmostEqual(partial, 1 - search.DATA_WEIGHT * 2 / 3)  # нет 2 из 3 разделов
        self.assertGreater(self.confidence("банан", name="банан"), partial)

    def test_section_of_only_estimates_is_not_data(self):
        food = {"name": "банан", "nutrients": {"energy": 1}, "vitamins": {"c": 8.7}, "minerals": {"k": 358},
                "estimated": ["vitamins.c", "minerals.k"]}
        self.assertAlmostEqual(search.get_confidence(search.parse_foods("банан"), food), 1 - search.DATA_WEIGHT * 2 / 3)


class QueryCleanupTest(unittest.TestCase):
    def strip(self, query):
        return ru.strip_servings(list(search.tokenize(query)))

    def test_servings_before_genitive_and_their_numbers_are_dropped(self):
        self.assertEqual(self.strip("2 стакана молока"), ["молока"])
        self.assertEqual(self.strip("кусок пиццы"), ["пиццы"])

    def test_serving_words_of_dish_names_stay(self):
        self.assertEqual(self.strip("яблочные дольки"), ["яблочные", "дольки"])
        self.assertEqual(self.strip("5 творог"), ["5", "творог"])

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
