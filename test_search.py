import unittest
from unittest import mock

import search


class TokenizeTest(unittest.TestCase):
    def test_decimal_number_is_one_token(self):
        self.assertEqual(search.tokenize("Молоко 3,2%"), ("молоко", "3.2"))
        self.assertNotEqual(search.tokenize("молоко 3.2"), search.tokenize("молоко 2.3"))

    def test_hyphen_splits_and_glued_tokens_stay(self):
        self.assertEqual(search.tokenize("Кока-кола 7up"), ("кока", "кола", "7up"))


class ParseFoodsTest(unittest.TestCase):
    def parse(self, query, brands=(), cooks=(), names=lambda tokens: [(1.0, " ".join(sorted(tokens)))]):
        with mock.patch.object(search, "find_brands", return_value=list(brands)), \
                mock.patch.object(search, "find_cooks", return_value=list(cooks)), \
                mock.patch.object(search, "compile_names", side_effect=names):
            return search.parse_foods(query)

    def test_returns_list_with_no_brand_no_cook_option(self):
        foods = self.parse("курица гриль", cooks=[({1}, "жарка")])
        self.assertIsInstance(foods, list)
        self.assertEqual(
            [(f["name"], f["brand"], f["cook"]) for f in foods],
            [("гриль курица", None, None), ("курица", None, "жарка")],
        )

    def test_brand_and_cook_words_are_cut_from_name(self):
        foods = self.parse("лейс чипсы жареные", brands=[({0}, "лейс")], cooks=[({2}, "жарка")])
        self.assertIn(("чипсы", "лейс", "жарка"), [(f["name"], f["brand"], f["cook"]) for f in foods])

    def test_overlapping_brand_and_cook_are_not_combined(self):
        foods = self.parse("гриль", brands=[({0}, "гриль")], cooks=[({0}, "жарка")])
        self.assertEqual(
            [(f["name"], f["brand"], f["cook"]) for f in foods],
            [("гриль", None, None), ("", None, "жарка"), ("", "гриль", None)],
        )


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

    def test_same_words_in_different_fields_do_not_collide(self):
        by_name = search.generate_subqueries([self.food("кола лайт")])
        by_brand = search.generate_subqueries([self.food("кола", brand="лайт")])
        self.assertFalse(set(by_name) & set(by_brand))

    def test_heaviest_weight_wins_for_same_key(self):
        subqueries = search.generate_subqueries([self.food("кола", confidence=0.4), self.food("кола", confidence=1.0)])
        self.assertEqual(list(subqueries.values()), [0.7])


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
