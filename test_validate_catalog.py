"""Тесты валидатора каталога."""

import json
import tempfile
import unittest
from pathlib import Path

import validate_catalog as vc


def rec(name="еда", **fields):
    return {"name": name, **fields}


class CheckRecordTests(unittest.TestCase):
    def test_clean_record_has_no_issues(self):
        r = rec(nutrients={"energy": 52, "protein": 1, "fat": 0, "carbohydrate": 12.0, "water": 85})
        self.assertEqual(vc.check_record(r), [])

    def test_bad_structure_and_values(self):
        self.assertEqual(vc.check_record({"nutrients": {}}), ["bad_structure"])
        self.assertIn("bad_value", vc.check_record(rec(nutrients={"fat": -1})))
        self.assertIn("bad_value", vc.check_record(rec(nutrients={"fat": "3"})))
        self.assertIn("empty_block", vc.check_record(rec(vitamins={})))

    def test_cholesterol_is_in_mg(self):
        core = {"energy": 150, "protein": 20, "fat": 7, "carbohydrate": 0.5}
        self.assertEqual(vc.check_record(rec(nutrients={**core, "cholesterol": 79})), [])
        self.assertIn("out_of_range", vc.check_record(rec(nutrients={**core, "cholesterol": 9000})))

    def test_per_serving_suspect(self):
        basket = rec(nutrients={"energy": 2280, "protein": 147, "fat": 156, "carbohydrate": 73.5})
        self.assertIn("per_serving_suspect", vc.check_record(basket))
        bar = rec(nutrients={"energy": 600, "protein": 9, "fat": 41, "carbohydrate": 51})  # 101 г — округление
        self.assertNotIn("per_serving_suspect", vc.check_record(bar))

    def test_energy_mismatch_and_mass(self):
        soda = rec(nutrients={"energy": 0.5, "protein": 0, "fat": 0, "carbohydrate": 100})
        self.assertIn("energy_mismatch", vc.check_record(soda))
        avocado = rec(nutrients={"protein": 4.4, "fat": 19.6, "carbohydrate": 5.2, "water": 73.2, "ash": 1.6, "fiber": 6.7})
        self.assertIn("mass_over_105", vc.check_record(avocado))

    def test_unit_scale_suspect_flags_unconverted_grams(self):
        converted = rec(minerals={"ca": 160, "k": 200, "fe": 0.001})
        grams = rec(minerals={"ca": 0.116, "k": 0.181, "mg": 0.02})
        self.assertNotIn("unit_scale_suspect", vc.check_record(converted))
        self.assertIn("unit_scale_suspect", vc.check_record(grams))

    def test_out_of_range_skips_placeholder(self):
        self.assertIn("out_of_range", vc.check_record(rec(minerals={"fe": 1502.0})))
        self.assertNotIn("out_of_range", vc.check_record(rec(minerals={"fe": 0.001, "ca": 7364})))
        self.assertNotIn("out_of_range", vc.check_record(rec(nutrients={"fat": 100.022})))  # округление

    def test_unknown_parameter(self):
        self.assertIn("unknown_parameter", vc.check_record(rec(vitamins={"z99": 1})))
        self.assertNotIn("unknown_parameter", vc.check_record(rec(vitamins={"k": 5, "p": 0.001})))

    def test_size_out_of_range(self):
        self.assertIn("size_out_of_range", vc.check_record(rec(sizes={"tbsp": 0.001})))


class CheckCatalogTests(unittest.TestCase):
    def test_duplicate_key_and_cook_copies(self):
        n = {"energy": 120, "protein": 20, "fat": 4, "carbohydrate": 0}
        records = [
            rec("печень", cook="вареное", nutrients=dict(n)),
            rec("Печень", cook="вареное", nutrients=dict(n)),  # дубль по нормализованному ключу
            rec("рис", cook="вареное", nutrients=dict(n)),
            rec("рис", cook="тушеное", nutrients=dict(n)),  # одинаково при разном приготовлении
        ]
        found = vc.check_catalog(records)
        self.assertEqual(found["duplicate_key"], [0, 1])
        self.assertEqual(found["identical_across_cook"], [2, 3])

    def test_cli_exit_codes(self):
        good = rec(nutrients={"energy": 52, "protein": 1, "fat": 0, "carbohydrate": 12.0})
        bad = rec("битая", nutrients={"fat": -1})
        with tempfile.TemporaryDirectory() as tmp:
            ok_path, bad_path, base_path = (Path(tmp) / n for n in ("ok.jsonl", "bad.jsonl", "base.jsonl"))
            ok_path.write_text(json.dumps(good, ensure_ascii=False) + "\n", encoding="utf-8")
            bad_path.write_text(json.dumps(bad, ensure_ascii=False) + "\n", encoding="utf-8")
            # WARN хуже базового файла -> 1
            warn = rec("порция", nutrients={"energy": 800, "protein": 50, "fat": 50, "carbohydrate": 50})
            base_path.write_text(json.dumps(good, ensure_ascii=False) + "\n", encoding="utf-8")
            warn_path = Path(tmp) / "warn.jsonl"
            warn_path.write_text(json.dumps(warn, ensure_ascii=False) + "\n", encoding="utf-8")
            self.assertEqual(vc.main([str(ok_path)]), 0)
            self.assertEqual(vc.main([str(bad_path)]), 1)  # ERROR
            self.assertEqual(vc.main([str(warn_path)]), 0)  # WARN без baseline допустим
            self.assertEqual(vc.main([str(warn_path), "--baseline", str(base_path)]), 1)
            self.assertEqual(vc.main([str(warn_path), "--strict"]), 1)


if __name__ == "__main__":
    unittest.main()
