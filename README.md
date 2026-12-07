# Two-stage food search — one file

> Русская версия: [README.ru.md](README.ru.md)

A compact, deterministic **two-stage search engine** for `foods.jsonl`
(22,283 records). The whole algorithm — normalisation, subquery generation,
indexing, candidate retrieval, ranking and the CLI — lives in
[`two_stage_search.py`](two_stage_search.py) (≈880 lines, only `pymorphy3` and
`rapidfuzz`).

```python
{"food": {"id": 8357, "name": "лейс чипсы", "brand": "lays", "cook": None,
          "alternative_names": []},
 "confidence": 0.84,
 "matched_subqueries": ["sorted:лейс чипсы", "phrase:lays", ...],
 "explanation": "Matched name 0.75, words 1.00, brand 1.00; confidence 0.84."}
```

If the best score is below `0.45` (or no subquery matches), `food` is `None`,
`confidence` is `0.0`, and the explanation says why.

## Files

```text
two_stage_search.py       complete implementation (algorithm + CLI)
test_two_stage_search.py  40 tests
index/index.json          generated index (products, postings, vocabulary)
foods.jsonl               source catalog (22,283 records, untouched)
foods.merged.jsonl        merged catalog (21,790 records), see below
merge_catalog.py          duplicate merge + reference-data selection
merge_report.json         merge statistics and examples
requirements.txt          pymorphy3, rapidfuzz
```

## Usage

```bash
python -m pip install -r requirements.txt

python two_stage_search.py build  --foods foods.jsonl --index index/
python two_stage_search.py search --index index/ --query "жареная куриная грудка петелинка" --json

python -m unittest discover -v        # 40 tests, ~0.7 s
```

Python API:

```python
from two_stage_search import build_index, load_searcher

build_index("foods.jsonl", "index/")
searcher = load_searcher("index/")            # optional: load_searcher(path, Config(...))
print(searcher.search("чипсы лейс"))
```

Product ids are the 0-based record ordinals in `foods.jsonl`.

## Catalog merge and filling

`foods.jsonl` contains **443 groups** of records that share a normalized
`name + brand + cook` (936 records, up to 6 per group). [`merge_catalog.py`](merge_catalog.py)
merges them into [`foods.merged.jsonl`](foods.merged.jsonl):

* 22,283 → **21,790 records** (493 removed);
* `name`/`brand`/`cook` come from the first record, `alternative_names` are
  unioned;
* `nutrients`, `vitamins`+`minerals`, `amino_acids`+`fatty_acids`+`sugars` and
  `sizes` are copied as whole blocks from the most complete and internally
  consistent record, then missing keys inside a block are filled from the group;
* missing blocks and core nutrient keys are then filled from records with the
  **same lemmatized dish name** (same cooking method preferred; a different
  cooking method is used only when the macros are similar, so e.g. baked apple
  does not inherit dried-apple sugars);
* missing macronutrients are derived from energy by the Atwater formula
  (`4/9/4`) or set to `0` when the remaining energy is within 15 kcal — this
  correctly completes e.g. soda, water, pure oils and meat without carbs;
* clearly inconsistent sugar/fatty-acid/amino-acid blocks are dropped (77 in
  the current build);
* provenance fields (`sources`, `source_ids`, `reference_ids`) are **not**
  included in the result.

Current coverage of the merged catalog: `nutrients` 21,675 records, `vitamins`
9,467, `minerals` 9,407, `sizes` 7,140; 115 records have no nutrient data at all
(no source record with the same dish and no derivable composition).
[`merge_report.json`](merge_report.json) has the full statistics and worked
examples.

The original `foods.jsonl` is not modified. Reference fields do not participate
in search, so the existing `index/` is unaffected; to build an index over the
merged catalog use
`python two_stage_search.py build --foods foods.merged.jsonl --index index/`.

## Algorithm

### 1. Shared subquery generator

`generate_subqueries(text)` is used for queries and for every catalog text
field (`name`, `alternative_names`, `brand`, `cook`). It prepares the text
(case, NFKC, `ё → е`), tokenises and lemmatises it, then emits, in order:

* the preserved surface phrase (`phrase`) and its lemma form (`lemma`);
* a stop-word-free phrase (`content`) and lemma form (`content_lemma`);
* a sorted-word lemma variant (`sorted`) — word-order independent;
* consecutive word n-grams (`ngram`, 2–3 words);
* individual meaningful words (`word`), including transliteration forms of
  Latin words (`word` keys only when ≥ 2 chars or numeric).

Negations (`без`, `не`) and numbers are never stop words. The result is
deduplicated, deterministic and capped (24 keys; 48 in the expanded fallback
mode used when retrieval is thin).

### 2. Catalog index (built once)

`build_index` writes one deterministic JSON file:

```json
{"products": [{"name", "brand", "cook", "alt", "fams"}, ...],
 "postings": {"<subquery>": [record ids...], ...},
 "vocabulary": ["<surface>", ...]}
```

A record contributes subqueries from all its text fields. Subqueries appearing
in more than `df_threshold` records (default **400**) are not stored at all
(15 of 108,290 are dropped for this catalog). `vocabulary` is the bounded set
of surface words used for typo correction. No metadata/config is stored; the
same module defines indexing and search behaviour.

### 3. Stage 1 — candidate retrieval

The query is parsed into:

* **dish words** — everything except brand/cooking words;
* **brand** — longest match against catalog brands plus a small alias list and
  automatic inflection/transliteration comparison;
* **cooking methods** — lemma patterns mapped to families (`жарка`, `варка`,
  `запекание`, `копчение`, `соление`, `тушение`, …).

Subqueries are generated for the whole query and for each parsed component.
Those present in the index are processed rarest first by
`idf = log(1 + N / df)`; their record ids are merged into a candidate set
capped at **120** ids. If fewer than 10 candidates are found, a second pass
adds expanded subquery variants and one-edit spelling corrections from the
catalog vocabulary (Damerau-Levenshtein similarity). No indexed subquery at
all means an explicit no-result — the catalog is never scanned.

### 4. Stage 2 — precise ranking

Only retrieved candidates are compared with the original query:

| Component | Score |
|---|---|
| `name` | best over name and alternative names of `0.5·char_similarity + 0.5·IDF-weighted lemma F1` (char similarity = better of ratio and token-sort ratio; word matches allow inflection, transliteration and Damerau typos ≥ 0.82) |
| `words` | IDF-weighted share of query dish words found in name + aliases + cooking text, with the same typo/transliteration matching |
| `brand` | only when the query names a brand: 1.0 equivalent spelling, partial for a near-miss (RapidFuzz ≥ 0.85), 0.0 when the product has no brand; a different brand is a conflict |
| `cook` | only when the query names a method: fraction of requested families matched; a record with no cooking info scores 0; disjoint families are a conflict |

```text
confidence = Σ weight·component / Σ active weights
             × 0.55  if there is a brand/cook conflict
weights: name 0.40, words 0.15, brand 0.30, cook 0.15
```

The result is clamped to `[0, 1]`; candidates below `min_confidence = 0.45`
are rejected. Ties are broken by ascending product id. `matched_subqueries`
lists the stage-1 features that retrieved the winner (informativeness order);
`explanation` is a deterministic summary of the components.

## Configuration

A plain dataclass; defaults are module-level (`CONFIG`). Pass an override to
`build_index(..., config=Config(...))` and/or `load_searcher(dir, Config(...))`.

| Field | Default |
|---|---|
| `max_subqueries`, `expanded_max_subqueries` | 24 / 48 |
| `max_ngram`, `expanded_max_ngram` | 3 / 5 |
| `df_threshold` | 400 |
| `max_candidates`, `min_candidates` | 120 / 10 |
| `min_confidence` | 0.45 |
| `name_char_weight` | 0.5 |
| `word_typo_threshold` | 0.82 |
| `typo_threshold`, `typo_short_threshold` | 0.80 / 0.92 |
| `conflict_factor` | 0.55 |
| `weights` | name .40, words .15, brand .30, cook .15 |

## Measured quality (development evaluation)

On a 140-query query→product set (exact names, aliases, brand+name, name+cook,
brand+cook, name-only, typos, transliteration, edge cases):

* **Recall@1 = 0.9929 (139/140)** — the one miss is an ambiguous duplicate
  case where two catalog records both literally satisfy the query and the tie
  fell to the smaller id;
* loaded-index latency: p50 **≈ 17 ms**, p95 **≈ 36 ms**, max ≈ 59 ms;
* index load ≈ 0.24 s; search-process peak ≈ 139 MiB;
* build ≈ 2.6 s at ≈ 145 MiB peak; index ≈ 8.9 MB.

## Determinism

Records are processed in file order; postings keys and id lists, products and
the vocabulary are sorted; one JSON document is written. Two builds are
byte-identical (`index/index.json`), and repeated searches return identical
results.

## Known simplifications

* No flavour disambiguation: words like `солёная` count as a cooking method
  even in `солёная карамель` (a flavour).
* Brand aliases are a short curated list; other irregular spellings rely on
  automatic transliteration.
* Missing brand/cooking information cannot satisfy a query that asks for it
  (it scores 0), which is intentionally stricter than treating missing data as
  neutral.
* Typo tolerance is bounded to roughly one edit per word.
* Very common single words can be pruned from the index by `df_threshold`;
  such a one-word query may return an explicit no-result rather than scanning
  the catalog.
* No embeddings, vector databases, LLMs or external search services.
