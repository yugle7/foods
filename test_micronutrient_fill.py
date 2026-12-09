import copy
import unittest
from collections import Counter

import micronutrient_fill as mf

PH = 0.001


def food(name, energy, protein, fat, carbs, *, minerals=None, vitamins=None, cook=None, **nutrients):
    record = {
        "name": name,
        "nutrients": {"energy": energy, "protein": protein, "fat": fat, "carbohydrate": carbs, **nutrients},
    }
    if minerals is not None:
        record["minerals"] = minerals
    if vitamins is not None:
        record["vitamins"] = vitamins
    if cook is not None:
        record["cook"] = cook
    return record


def full_minerals(**override):
    values = {k: 10.0 for k in mf.MAIN_MINERALS}
    values.update(override)
    return values


def full_vitamins(**override):
    values = {k: 1.0 for k in mf.MAIN_VITAMINS}
    values.update(override)
    return values


class ValueHelpersTest(unittest.TestCase):
    def test_real_excludes_placeholder_negative_and_non_numbers(self):
        self.assertFalse(mf.real(PH))
        self.assertFalse(mf.real(-1))
        self.assertFalse(mf.real(True))
        self.assertFalse(mf.real("5"))
        self.assertFalse(mf.real(None))
        self.assertTrue(mf.real(0.0))  # настоящий ноль — значение
        self.assertTrue(mf.real(1.0))

    def test_niacin_is_pp_or_b3(self):
        self.assertEqual(mf.real_value({"b3": 2.0}, "pp"), 2.0)
        self.assertEqual(mf.real_value({"pp": PH, "b3": 3.0}, "pp"), 3.0)
        self.assertIsNone(mf.real_value({"pp": PH, "b3": PH}, "pp"))

    def test_vitamin_k_and_potassium_are_separate(self):
        record = {"vitamins": {"k": 50.0}, "minerals": {"ca": 10.0}}
        self.assertNotIn("k", mf.missing_keys(record, "vitamins"))
        self.assertIn("k", mf.missing_keys(record, "minerals"))
        record = {"minerals": {"k": 300.0}}
        self.assertNotIn("k", mf.missing_keys(record, "minerals"))
        self.assertIn("k", mf.missing_keys(record, "vitamins"))

    def test_put_value_pp_also_replaces_b3_placeholder(self):
        record = {"vitamins": {"b3": PH}}
        mf.put_value(record, "vitamins", "pp", 4.0)
        self.assertEqual(record["vitamins"], {"b3": 4.0, "pp": 4.0})
        record = {"vitamins": {"b3": 2.0}}
        mf.put_value(record, "vitamins", "pp", 4.0)
        self.assertEqual(record["vitamins"]["b3"], 2.0)

    def test_weighted_median(self):
        self.assertEqual(mf.weighted_median([(1.0, 1.0), (5.0, 1.0), (9.0, 1.0)]), 5.0)
        self.assertEqual(mf.weighted_median([(1.0, 1.0), (9.0, 5.0)]), 9.0)
        self.assertEqual(mf.weighted_median([(2.0, 1.0), (4.0, 1.0)]), 3.0)


class UsdaRestoreTest(unittest.TestCase):
    USDA = [
        {
            "id": 1,
            "name": "Avocados, raw",
            "nutrients": {"energy": 160.0, "protein": 2.0, "fat": 14.66, "carbohydrate": 8.53, "water": 73.23, "fiber": 6.7},
            "minerals": {"ca": 12.0, "fe": 0.55, "mg": 29.0, "k": 485.0, "zn": 0.64},
            "vitamins": {"c": 10.0, "b1": 0.067, "b12": 0.0, "k": 21.0},
        },
        {
            "id": 2,
            "name": "Other",
            "nutrients": {"energy": 160.0, "protein": 2.0, "fat": 14.66, "carbohydrate": 8.53, "water": 50.0},
            "minerals": {"ca": 400.0, "fe": 9.0},
            "vitamins": {"c": 99.0},
        },
    ]

    def avocado(self, **extra):
        record = food(
            "авокадо", 160, 2.0, 14.66, 8.53, water=73.23, fiber=6.7,
            minerals={"ca": 12.0, "fe": PH, "mg": 29.0, "k": 485.0},
            vitamins={"c": PH, "b1": PH, "b12": PH, "k": PH},
            cook="свежее",
        )
        record.update(extra)
        return record

    def test_placeholders_replaced_with_exact_values_and_real_kept(self):
        record = self.avocado()
        stats = Counter()
        log = mf.restore_from_usda([record], self.USDA, stats)
        self.assertEqual(record["minerals"]["fe"], 0.55)
        self.assertEqual(record["minerals"]["zn"], 0.64)
        self.assertEqual(record["minerals"]["ca"], 12.0)
        self.assertEqual(record["vitamins"]["c"], 10.0)
        self.assertEqual(record["vitamins"]["b1"], 0.067)
        self.assertEqual(record["vitamins"]["k"], 21.0)  # витамин K, не калий
        self.assertEqual(record["minerals"]["k"], 485.0)
        self.assertEqual(record["vitamins"]["b12"], 0.0)  # справочник: B12 нет — настоящий ноль
        self.assertEqual(record["cook"], "свежее")
        self.assertEqual(log[0]["method"], "usda")
        self.assertEqual(stats["usda_restored_records"], 1)

    def test_agrees_with_the_twin_that_matches_minerals(self):
        record = self.avocado()
        mf.restore_from_usda([record], self.USDA, Counter())
        self.assertNotEqual(record["vitamins"]["c"], 99.0)

    def test_same_macros_without_confirmation_is_not_a_match(self):
        record = food("что-то", 160, 2.0, 14.66, 8.53)
        before = copy.deepcopy(record)
        self.assertEqual(mf.restore_from_usda([record], self.USDA, Counter()), [])
        self.assertEqual(record, before)

    def test_contradicting_mineral_is_not_a_match(self):
        record = self.avocado()
        record["minerals"]["ca"] = 300.0
        before = copy.deepcopy(record)
        mf.restore_from_usda([record], self.USDA[:1], Counter())
        self.assertEqual(record, before)


class SimilarFillTest(unittest.TestCase):
    def catalog(self):
        juice = food(
            "сок яблочный", 46, 0.1, 0.1, 11.0,
            minerals=full_minerals(ca=7.0), vitamins=full_vitamins(c=0.9),
        )
        orange = food(
            "сок апельсиновый", 45, 0.7, 0.2, 10.4,
            minerals=full_minerals(ca=11.0), vitamins=full_vitamins(c=50.0),
        )
        noise = [
            food("кефир", 40, 3.0, 1.0, 4.0, minerals=full_minerals(), vitamins=full_vitamins()),
            food("говядина", 190, 18.0, 12.0, 0.0, minerals=full_minerals(), vitamins=full_vitamins()),
            food("хлеб", 240, 8.0, 3.0, 48.0, minerals=full_minerals(), vitamins=full_vitamins()),
        ]
        return [juice, orange, *noise]

    def test_name_donor_fills_missing_and_keeps_real_values(self):
        recipient = food(
            "сок яблочный прямого отжима", 47, 0.1, 0.1, 11.2,
            minerals={"ca": 3.0, "fe": PH}, cook="свежее",
        )
        records = self.catalog() + [recipient]
        stats = Counter()
        log = mf.fill_from_similar(records, stats)
        self.assertEqual(recipient["minerals"]["ca"], 3.0)  # своё значение не заменено
        self.assertEqual(recipient["minerals"]["fe"], 10.0)  # заглушка заменена
        self.assertEqual(recipient["vitamins"]["c"], 0.9)  # от яблочного, не апельсинового
        self.assertEqual(recipient["cook"], "свежее")
        entry = [e for e in log if e["key"].startswith("сок яблочный прямого")][0]
        self.assertEqual(entry["method"], "similar")
        self.assertEqual(entry["donors"][0], "сок яблочный")

    def test_macros_far_from_donor_block_the_fill(self):
        recipient = food("сок яблочный прямого отжима", 450, 8.0, 30.0, 40.0)
        records = self.catalog() + [recipient]
        mf.fill_from_similar(records, Counter())
        self.assertNotIn("minerals", recipient)
        self.assertNotIn("vitamins", recipient)

    def test_without_macros_requires_near_exact_name(self):
        loose = {"name": "сок яблочный прямого отжима"}
        exact = {"name": "сок яблочный"}
        records = self.catalog() + [loose, exact]
        mf.fill_from_similar(records, Counter())
        self.assertNotIn("minerals", loose)
        self.assertEqual(exact["minerals"]["ca"], 7.0)

    def test_added_values_do_not_become_donors(self):
        first = food("сок яблочный прямого отжима", 47, 0.1, 0.1, 11.2)
        second = food("сок яблочный осветленный", 46, 0.1, 0.1, 11.0)
        records = [first, second]
        mf.fill_from_similar(records, Counter())
        self.assertNotIn("minerals", first)
        self.assertNotIn("minerals", second)

    def test_donor_values_above_schema_maximum_are_not_copied(self):
        donors = [
            food("масло сливочное", 717, 0.9, 81.0, 0.1,
                 minerals=full_minerals(zn=120.0), vitamins=full_vitamins()),
            food("масло сливочное крестьянское", 717, 0.9, 81.0, 0.1,
                 minerals=full_minerals(zn=120.0), vitamins=full_vitamins()),
            food("масло сливочное любительское", 717, 0.9, 81.0, 0.1,
                 minerals=full_minerals(zn=120.0), vitamins=full_vitamins()),
        ]
        recipient = food("масло сливочное несоленое", 717, 0.9, 81.0, 0.1)
        mf.fill_from_similar(donors + [recipient], Counter())
        self.assertNotIn("zn", recipient["minerals"])
        self.assertEqual(recipient["minerals"]["ca"], 10.0)

    def test_kind_donor_same_head_noun_and_close_macros(self):
        cakes = [
            food("торт наполеон", 420, 5.0, 25.0, 45.0, minerals=full_minerals(ca=60.0), vitamins=full_vitamins()),
            food("торт прага", 410, 5.5, 24.0, 46.0, minerals=full_minerals(ca=70.0), vitamins=full_vitamins()),
        ]
        noise = [food("кефир", 40, 3.0, 1.0, 4.0, minerals=full_minerals(), vitamins=full_vitamins())]
        recipient = food("торт медовая фантазия с грецким орехом", 430, 5.2, 24.5, 46.0)
        records = cakes + noise + [recipient]
        log = mf.fill_from_similar(records, Counter())
        self.assertEqual(recipient["minerals"]["ca"], 60.0)  # медиана; перевешивает ближайший по БЖУ
        entry = [e for e in log if e["key"].startswith("торт медовая")][0]
        self.assertEqual(entry["method"], "kind")

    def test_kind_donor_needs_close_macros(self):
        cakes = [
            food("торт наполеон", 420, 5.0, 25.0, 45.0, minerals=full_minerals(), vitamins=full_vitamins()),
            food("торт прага", 410, 5.5, 24.0, 46.0, minerals=full_minerals(), vitamins=full_vitamins()),
        ]
        recipient = food("торт диетический йогуртовый", 90, 8.0, 1.0, 12.0)
        mf.fill_from_similar(cakes + [recipient], Counter())
        self.assertNotIn("minerals", recipient)

    def test_unreliable_kind_is_skipped(self):
        donors = [
            food("сок вишневый", 50, 0.5, 0.1, 12.0, minerals=full_minerals(), vitamins=full_vitamins()),
            food("сок гранатовый", 52, 0.4, 0.2, 12.5, minerals=full_minerals(), vitamins=full_vitamins()),
        ]
        recipient = food("сок тропический микс", 51, 0.4, 0.1, 12.2)
        mf.fill_from_similar(donors + [recipient], Counter())
        self.assertNotIn("minerals", recipient)

    def test_cook_is_never_changed(self):
        donors = [
            food("курица", 190, 20.0, 12.0, 0.0, minerals=full_minerals(), vitamins=full_vitamins(), cook="жареное"),
            food("кефир", 40, 3.0, 1.0, 4.0, minerals=full_minerals(), vitamins=full_vitamins()),
        ]
        recipient = food("курица", 185, 19.0, 11.5, 0.0, cook="вареное")
        mf.fill_from_similar(donors + [recipient], Counter())
        self.assertEqual(recipient["cook"], "вареное")
        self.assertEqual(donors[0]["cook"], "жареное")


class FillMicronutrientsTest(unittest.TestCase):
    def test_usda_runs_before_similar_and_coverage_grows(self):
        usda = UsdaRestoreTest.USDA
        avocado = UsdaRestoreTest().avocado()
        records = [avocado, food("кефир", 40, 3.0, 1.0, 4.0)]
        before = mf.coverage(records)
        log = mf.fill_micronutrients(records, usda, Counter())
        after = mf.coverage(records)
        self.assertEqual(log[0]["method"], "usda")
        self.assertGreater(after["vitamins_any"], before["vitamins_any"])
        self.assertEqual(after["records"], 2)

    def test_without_usda_only_catalog_donors_are_used(self):
        records = [food("кефир", 40, 3.0, 1.0, 4.0)]
        self.assertEqual(mf.fill_micronutrients(records, None, Counter()), [])


if __name__ == "__main__":
    unittest.main()
