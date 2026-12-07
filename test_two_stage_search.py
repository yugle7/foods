"""Tests for the single-file two-stage food search.

Run with::

    python -m unittest discover -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import two_stage_search as app

REPO_ROOT = Path(__file__).resolve().parent
SCRIPT = REPO_ROOT / "two_stage_search.py"

#: Small catalog covering all relevant data shapes.
CATALOG = (
    {"name": "куриная грудка", "brand": "петелинка", "cook": "жареное",
     "alternative_names": ["грудка куриная"], "nutrients": {"protein": 23.0}},
    {"name": "печенье овсяное", "brand": "яшкино"},
    {"name": "лосось копченый", "brand": "русское море", "cook": "копчение",
     "alternative_names": ["лосось холодного копчения"]},
    {"name": "чипсы", "brand": "LAYS", "cook": "Жареное",
     "alternative_names": ["картофельные чипсы"]},
    {"name": "напиток 7up", "brand": "7up"},
    {"name": "кефир 1 процент", "brand": "365 дней"},
    {"name": "печенье без сахара"},
    {"name": "соус (томатный)", "brand": "heinz", "alternative_names": ["соус томатный"]},
    {"name": "колбаса варено-копченая", "brand": "черкизово"},
    {"name": "молоко"},
    {"name": "сырок ванильный", "brand": "чудо"},
    {"name": "сырок ванильный", "brand": "винни"},
    {"name": "авокадо"},
    {"name": "сыр российский", "brand": "простоквашино"},
    # dish + brand + cooking method scenario, with distractors
    {"name": "гречка с курицей", "brand": "мираторг", "cook": "тушеное"},
    {"name": "гречка с курицей", "cook": "запеченное"},
    {"name": "гречка в овощах", "cook": "тушеное"},
    {"name": "куриная грудка", "brand": "мираторг", "cook": "жареное"},
)

CHICKEN, OAT_COOKIE, SALMON, CHIPS, SEVEN_UP, KEFIR, MILK = 0, 1, 2, 3, 4, 5, 9
BUCKWHEAT_CHICKEN = 14


def write_catalog(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "foods.jsonl"
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in CATALOG) + "\n",
        encoding="utf-8",
    )
    return path


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="two-stage-")
        cls.addClassCleanup(cls._tmpdir.cleanup)
        cls.tmpdir = Path(cls._tmpdir.name)
        cls.foods = write_catalog(cls.tmpdir / "catalog")
        cls.index_dir = cls.tmpdir / "index"
        app.build_index(cls.foods, cls.index_dir)
        cls.searcher = app.load_searcher(cls.index_dir)

    def search(self, query: str):
        return self.searcher.search(query)

    def assert_food(self, query: str, product_id: int):
        response = self.search(query)
        self.assertIsNotNone(response["food"], f"no result for {query!r}")
        self.assertEqual(response["food"]["id"], product_id, query)
        return response


class SubqueryTests(unittest.TestCase):
    def test_normalises_case_and_punctuation(self):
        plain = app.generate_subqueries("куриная грудка")
        for text in ("КУРИНАЯ ГРУДКА", "Куриная, грудка!!!", "  куриная грудка "):
            self.assertEqual(app.generate_subqueries(text), plain)

    def test_emits_phrase_lemma_ngram_and_word_variants(self):
        text = "гречка с курицей и грибами"
        kinds = {subquery.kind for subquery in app.generate_subqueries(text)}
        self.assertTrue({"phrase", "lemma", "content", "ngram", "word"} <= kinds)
        keys = {subquery.key for subquery in app.generate_subqueries(text)}
        self.assertIn("гречка с курицей и грибами", keys)
        self.assertIn("гречка курица", keys)
        self.assertIn("гречка", keys)

    def test_sorted_word_variant(self):
        keys = {subquery.key for subquery in app.generate_subqueries("курица с гречкой")}
        self.assertIn("гречка курица", keys)

    def test_stopwords_removed_from_content_but_kept_in_phrase(self):
        keys = {subquery.key for subquery in app.generate_subqueries("гречка с курицей")}
        self.assertIn("гречка с курицей", keys)
        self.assertNotIn("с", keys)

    def test_negations_and_numbers_preserved(self):
        keys = {subquery.key for subquery in app.generate_subqueries("печенье без сахара 7up")}
        self.assertTrue(any("без" in key for key in keys))
        self.assertTrue(any("7up" in key for key in keys))

    def test_single_word_input(self):
        keys = [subquery.key for subquery in app.generate_subqueries("авокадо")]
        self.assertIn("авокадо", keys)

    def test_limit_and_determinism(self):
        text = "гречка с курицей мираторг тушеная с овощами и грибами"
        first = app.generate_subqueries(text)
        self.assertEqual(first, app.generate_subqueries(text))
        self.assertLessEqual(len(first), app.CONFIG.max_subqueries)
        expanded = app.generate_subqueries(text, expanded=True)
        self.assertLessEqual(len(expanded), app.CONFIG.expanded_max_subqueries)

    def test_empty_text(self):
        for text in ("", "   ", "!!!", "---"):
            self.assertEqual(app.generate_subqueries(text), ())

    def test_cooking_methods(self):
        self.assertEqual(app.detect_families(app.analyze("на пару")), ("парка",))
        self.assertEqual(app.detect_families(app.analyze("жареное на сковороде")), ("жарка",))
        self.assertEqual(
            app.detect_families(app.analyze("колбаса варено-копченая")),
            ("варка", "копчение"),
        )


class IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="two-stage-index-")
        self.addCleanup(self._tmpdir.cleanup)
        self.tmpdir = Path(self._tmpdir.name)
        self.foods = write_catalog(self.tmpdir / "catalog")
        self.index_dir = self.tmpdir / "index"

    def test_build_is_deterministic(self):
        app.build_index(self.foods, self.index_dir)
        other = self.tmpdir / "index-b"
        app.build_index(self.foods, other)
        first = (self.index_dir / app.INDEX_FILE).read_bytes()
        self.assertEqual(first, (other / app.INDEX_FILE).read_bytes())

    def test_postings_are_sorted_id_lists(self):
        app.build_index(self.foods, self.index_dir)
        searcher = app.load_searcher(self.index_dir)
        ids = searcher.postings["гречка с курицей"]
        self.assertEqual(list(ids), sorted(ids))

    def test_too_frequent_subqueries_are_not_stored(self):
        app.build_index(self.foods, self.index_dir, config=app.Config(df_threshold=1))
        searcher = app.load_searcher(self.index_dir)
        self.assertNotIn("гречка", searcher.postings)
        self.assertIn("печенье овсяное", searcher.postings)

    def test_search_after_source_removal(self):
        app.build_index(self.foods, self.index_dir)
        self.foods.unlink()
        searcher = app.load_searcher(self.index_dir)
        self.assertEqual(searcher.search("авокадо")["food"]["id"], 12)

    def test_custom_config_is_used_at_search_time(self):
        app.build_index(self.foods, self.index_dir)
        searcher = app.load_searcher(self.index_dir, config=app.Config(min_confidence=1.0))
        # A partial match (brand requested but absent) is rejected by the
        # stricter threshold, proving the passed config is used.
        self.assertIsNone(searcher.search("петелинка молоко")["food"])


class StageOneTests(FixtureTest):
    def test_candidates_are_bounded(self):
        index_dir = self.tmpdir / "small-index"
        app.build_index(self.foods, index_dir)
        searcher = app.load_searcher(index_dir, config=app.Config(max_candidates=2))
        parsed = app.parse_query("гречка с курицей мираторг тушеная", searcher.brand_matcher)
        self.assertLessEqual(len(searcher._candidates(parsed, expanded=False)), 2)

    def test_typo_fallback(self):
        self.assert_food("авкоадо", 12)

    def test_no_subqueries_returns_explicit_no_result(self):
        response = self.search("несуществующийтовар")
        self.assertIsNone(response["food"])
        self.assertIn("No indexed subqueries", response["explanation"])

    def test_empty_query(self):
        for query in ("", "   ", "!!!", "---"):
            response = self.search(query)
            self.assertIsNone(response["food"])


class RankingTests(FixtureTest):
    def test_exact_name(self):
        response = self.assert_food("печенье овсяное", OAT_COOKIE)
        self.assertEqual(response["confidence"], 1.0)

    def test_brand_and_name(self):
        self.assert_food("яшкино печенье овсяное", OAT_COOKIE)

    def test_name_and_cooking_method(self):
        self.assert_food("куриная грудка жареная", CHICKEN)

    def test_brand_and_cooking_method(self):
        self.assert_food("петелинка жареное", CHICKEN)

    def test_word_order(self):
        self.assert_food("грудка куриная", CHICKEN)
        self.assert_food("овсяное печенье", OAT_COOKIE)

    def test_alternative_name(self):
        response = self.assert_food("картофельные чипсы", CHIPS)
        self.assertIn("картофельные чипсы", response["food"]["alternative_names"])

    def test_typo(self):
        response = self.assert_food("авкоадо", 12)
        self.assertGreater(response["confidence"], 0.0)

    def test_transliterated_brand(self):
        response = self.assert_food("лейс чипсы", CHIPS)
        self.assertEqual(response["food"]["brand"], "LAYS")

    def test_missing_brand_is_not_a_match_for_brand_query(self):
        response = self.assert_food("петелинка молоко", MILK)
        self.assertIsNone(response["food"]["brand"])
        self.assertLess(response["confidence"], 1.0)

    def test_brand_conflict_is_penalised(self):
        salmon = self.assert_food("русское море лосось копченый", SALMON)
        conflict = self.search("петелинка лосось копченый")
        if conflict["food"] is not None:
            self.assertLess(conflict["confidence"], salmon["confidence"])

    def test_case_insensitive(self):
        self.assert_food("КУРИНАЯ ГРУДКА", CHICKEN)
        self.assert_food("АВКОАДО", 12)

    def test_identical_names_tie_deterministically(self):
        first = self.search("сырок ванильный")
        self.assertEqual(first, self.search("сырок ванильный"))
        self.assertEqual(first["food"]["id"], 10)

    def test_confidence_in_range(self):
        for query in ("куриная грудка", "шумовой запрос", "7up"):
            response = self.search(query)
            self.assertGreaterEqual(response["confidence"], 0.0)
            self.assertLessEqual(response["confidence"], 1.0)


class OutputTests(FixtureTest):
    def test_success_contract(self):
        response = self.search("куриная грудка")
        self.assertEqual(
            set(response), {"food", "confidence", "matched_subqueries", "explanation"}
        )
        self.assertEqual(
            set(response["food"]), {"id", "name", "brand", "cook", "alternative_names"}
        )
        self.assertNotIn("nutrients", response["food"])
        self.assertTrue(response["matched_subqueries"])
        for label in response["matched_subqueries"]:
            self.assertIn(":", label)

    def test_no_result_contract(self):
        response = self.search("бессмысленный запрос")
        self.assertEqual(
            set(response), {"food", "confidence", "matched_subqueries", "explanation"}
        )
        self.assertIsNone(response["food"])
        self.assertEqual(response["confidence"], 0.0)

    def test_deterministic_explanation(self):
        self.assertEqual(
            self.search("куриная грудка петелинка")["explanation"],
            self.search("куриная грудка петелинка")["explanation"],
        )


class ScenarioTests(FixtureTest):
    def test_dish_brand_and_method(self):
        for query in (
            "гречка с курицей мираторг тушеная",
            "тушеная гречка с курицей мираторг",
            "гречка курица мираторг тушеное",
        ):
            self.assert_food(query, BUCKWHEAT_CHICKEN)

    def test_related_products(self):
        self.assert_food("гречка с курицей", BUCKWHEAT_CHICKEN)
        self.assert_food("куриная грудка мираторг", 17)
        self.assert_food("гречка в овощах", 16)

    def test_edge_cases(self):
        self.assert_food("молоко", MILK)
        self.assert_food("колбаса вареная копченая", 8)
        self.assert_food("колбаса варено-копченая", 8)
        self.assert_food("7up", SEVEN_UP)
        self.assert_food("365 дней", KEFIR)
        self.assertIsNone(self.search("я")["food"])


class CommandLineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="two-stage-cli-")
        self.addCleanup(self._tmpdir.cleanup)
        self.tmpdir = Path(self._tmpdir.name)
        self.foods = write_catalog(self.tmpdir / "catalog")
        self.index_dir = self.tmpdir / "index"

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )

    def test_build(self):
        process = self.run_cli("build", "--foods", str(self.foods),
                               "--index", str(self.index_dir), "--json")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)["n_products"], len(CATALOG))

    def test_search_json_and_human(self):
        self.run_cli("build", "--foods", str(self.foods), "--index", str(self.index_dir))
        process = self.run_cli("search", "--index", str(self.index_dir),
                               "--query", "куриная грудка", "--json")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)["food"]["id"], CHICKEN)
        human = self.run_cli("search", "--index", str(self.index_dir), "--query", "куриная грудка")
        self.assertIn("confidence:", human.stdout)

    def test_missing_index(self):
        process = self.run_cli("search", "--index", str(self.tmpdir / "missing"), "--query", "курица")
        self.assertEqual(process.returncode, 1)
        self.assertIn("error:", process.stderr)


if __name__ == "__main__":
    unittest.main()
