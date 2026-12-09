"""Тесты приведения единиц (nutrient_units) и пересчёта порций (clean_catalog)."""

import copy
import unittest
from collections import Counter

import clean_catalog as cc
import nutrient_units as nu

SCHEMA = nu.load_schema()


def convert(record):
    record = copy.deepcopy(record)
    nu.convert_record(record, SCHEMA)
    return record


class GramLayoutTests(unittest.TestCase):
    """Исходная раскладка G: граммы на 100 г, калий и фосфор в vitamins."""

    def setUp(self):
        self.out = convert(
            {
                "name": "big mac",
                "minerals": {"ca": 0.116, "fe": 0.002, "mn": 0.001, "s": 0.118},
                "vitamins": {"k": 0.181, "p": 0.122, "c": 0.009, "pp": 0.003, "omega-3": 0.043, "b1": 0.001},
            }
        )

    def test_grams_to_schema_units(self):
        self.assertEqual(self.out["minerals"]["ca"], 116)
        self.assertEqual(self.out["minerals"]["fe"], 2)
        self.assertEqual(self.out["minerals"]["s"], 118)
        self.assertEqual(self.out["vitamins"]["c"], 9)
        self.assertEqual(self.out["vitamins"]["pp"], 3)
        self.assertEqual(self.out["vitamins"]["omega-3"], 0.043)  # омега-3 остаётся в граммах

    def test_potassium_and_phosphorus_move_to_minerals(self):
        self.assertEqual(self.out["minerals"]["k"], 181)
        self.assertEqual(self.out["minerals"]["p"], 122)
        self.assertNotIn("k", self.out["vitamins"])
        self.assertNotIn("p", self.out["vitamins"])

    def test_placeholder_is_never_converted(self):
        self.assertEqual(self.out["minerals"]["mn"], 0.001)
        self.assertEqual(self.out["vitamins"]["b1"], 0.001)

    def test_empty_vitamins_block_is_removed(self):
        out = convert({"name": "масло", "vitamins": {"k": 0.001}})
        self.assertNotIn("vitamins", out)
        self.assertEqual(out["minerals"], {"k": 0.001})

    def test_value_over_100_g_is_milligrams(self):
        out = convert({"name": "соль", "minerals": {"na": 19519.379, "ca": 0.024}, "vitamins": {"k": 0.008}})
        self.assertAlmostEqual(out["minerals"]["na"], 19519.379, places=3)
        self.assertEqual(out["minerals"]["ca"], 24)


class MilligramLayoutTests(unittest.TestCase):
    """Исходная раскладка U: мг/мкг, калий и фосфор в minerals, vitamins.k — витамин K."""

    def test_values_are_kept_and_vitamin_k_stays(self):
        src = {
            "name": "айсберг",
            "minerals": {"ca": 16, "k": 141, "p": 21, "se": 0.3, "i": 0.1},
            "vitamins": {"a": 32, "c": 4.6, "b9": 43, "k": 81.4, "b1": 0.04},
        }
        out = convert(src)
        self.assertEqual(out["minerals"], src["minerals"])
        self.assertEqual(out["vitamins"], src["vitamins"])

    def test_one_milligram_is_not_mistaken_for_placeholder(self):
        # 1.0 мг = 0.001 г: при переходе через граммы терялось, как заглушка
        out = convert({"name": "кефир", "minerals": {"na": 1.0, "k": 140, "se": 1.0}, "vitamins": {"c": 1.0, "a": 10.001}})
        self.assertEqual(out["minerals"]["na"], 1.0)
        self.assertEqual(out["minerals"]["se"], 1.0)
        self.assertEqual(out["vitamins"]["c"], 1.0)
        self.assertEqual(out["vitamins"]["a"], 10.001)

    def test_potassium_leftover_in_vitamins_is_dropped(self):
        out = convert({"name": "кефир", "minerals": {"k": 140, "p": 90}, "vitamins": {"k": 0.146, "p": 0.09, "c": 1.0}})
        self.assertEqual(out["vitamins"], {"c": 1.0})
        self.assertEqual(out["minerals"], {"k": 140, "p": 90})

    def test_real_vitamin_k_is_kept_next_to_potassium(self):
        out = convert({"name": "орех", "minerals": {"k": 441, "p": 346}, "vitamins": {"k": 1.571, "p": 0.346}})
        self.assertEqual(out["vitamins"], {"k": 1.571})  # дубль фосфора убран, витамин K на месте
        self.assertEqual(out["minerals"]["k"], 441)

    def test_trace_elements_in_micrograms(self):
        out = convert({"name": "хмели-сунели", "minerals": {"ca": 823, "k": 454, "fe": 1502, "cu": 656, "mn": 1793, "zn": 209}})
        self.assertEqual(out["minerals"]["ca"], 823)
        self.assertEqual(out["minerals"]["fe"], 1.502)
        self.assertEqual(out["minerals"]["cu"], 0.656)

    def test_choline_leftover_in_grams(self):
        out = convert({"name": "орех", "minerals": {"k": 441}, "vitamins": {"b4": 0.039}})
        self.assertEqual(out["vitamins"]["b4"], 39)
        out = convert({"name": "мак", "minerals": {"k": 441}, "vitamins": {"b4": 22.0}})
        self.assertEqual(out["vitamins"]["b4"], 22.0)

    def test_vitamins_without_minerals_in_usda_units(self):
        out = convert({"name": "оливковое масло", "vitamins": {"e": 14.4, "k": 60.2}})
        self.assertEqual(out["vitamins"], {"e": 14.4, "k": 60.2})
        self.assertNotIn("minerals", out)


class NutrientUnitsTests(unittest.TestCase):
    def cholesterol(self, name, value):
        return convert({"name": name, "nutrients": {"energy": 100, "cholesterol": value}})["nutrients"]["cholesterol"]

    def test_cholesterol_to_mg(self):
        self.assertAlmostEqual(self.cholesterol("говядина", 0.079), 79)
        self.assertEqual(self.cholesterol("говядина", 70), 70)
        self.assertEqual(self.cholesterol("кефир 1%", 3), 3)
        self.assertAlmostEqual(self.cholesterol("мозги бараньи", 2.5), 2500)
        self.assertAlmostEqual(self.cholesterol("яичный желток", 1.3), 1300)

    def test_caffeine_to_mg_and_other_nutrients_unchanged(self):
        out = convert({"name": "кофе", "nutrients": {"energy": 2, "protein": 0.1, "caffeine": 0.009, "lysine": 0.5}})
        self.assertEqual(out["nutrients"], {"energy": 2, "protein": 0.1, "caffeine": 9, "lysine": 0.5})

    def test_sugars_amino_fatty_blocks_are_untouched(self):
        src = {
            "name": "x",
            "sugars": {"glucose": 1.0},
            "amino_acids": {"lysine": 0.4},
            "fatty_acids": {"saturated": 0.5},
            "sizes": {"cup": 200},
        }
        self.assertEqual(convert(src), src)

    def test_every_unit_in_schema_is_known(self):
        for block, params in SCHEMA["blocks"].items():
            for key, spec in params.items():
                self.assertIn(spec["unit"], ("kcal", "g", "mg", "µg"), (block, key))
                self.assertGreater(spec["max"], 0)


class PerServingTests(unittest.TestCase):
    def rescale(self, record):
        stats, log = Counter(), []
        record = copy.deepcopy(record)
        cc.rescale_per_serving(record, stats, log)
        return record, stats

    def test_serving_with_known_weight_is_rescaled(self):
        record = {
            "name": "биггер",
            "nutrients": {"energy": 619, "protein": 33.0, "fat": 28.4, "carbohydrate": 58.3, "free_salt": 1},
            "minerals": {"na": 1200.0, "mn": 0.001},
            "sizes": {"middle": 258.0},
        }
        out, stats = self.rescale(record)
        self.assertEqual(stats["per_serving_rescaled_to_100g"], 1)
        self.assertAlmostEqual(out["nutrients"]["energy"], 239.92, places=1)
        self.assertEqual(out["nutrients"]["free_salt"], 1)  # флаг не масштабируется
        self.assertEqual(out["minerals"]["mn"], 0.001)  # заглушка не масштабируется
        self.assertAlmostEqual(out["minerals"]["na"], 465.1, places=1)
        self.assertEqual(out["sizes"], {"middle": 258.0})

    def test_without_weight_or_with_implausible_result_it_is_left_alone(self):
        no_weight = {"name": "баскет", "nutrients": {"energy": 2280, "protein": 147.0, "fat": 156.0, "carbohydrate": 73.5}}
        self.assertEqual(self.rescale(no_weight)[0], no_weight)
        tiny_piece = dict(no_weight, sizes={"middle": 27.0})  # вес одного крылышка, не порции
        self.assertEqual(self.rescale(tiny_piece)[0], tiny_piece)

    def test_normal_per_100g_record_is_untouched(self):
        record = {"name": "яблоко", "nutrients": {"energy": 52, "protein": 0.3, "fat": 0.2, "carbohydrate": 13.8}, "sizes": {"middle": 168}}
        self.assertEqual(self.rescale(record)[0], record)


if __name__ == "__main__":
    unittest.main()
