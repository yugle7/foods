# Task: Build a Search Index for a Food Catalog

## Role and Objective

You are a senior Python engineer. Implement a fast, deterministic search engine for the `foods.jsonl` catalog (22,283 JSONL records).

Given a free-text user query, return **the single best matching product**, considering:

- Product name (`name`, `alternative_names`).
- Brand (`brand`).
- Cooking method (`cook`).

The response must include the matched product, `confidence`, `matched_subqueries`, and a human-readable explanation.

Prioritize search quality, predictable behavior, simplicity, and low latency. Avoid unnecessary abstractions and dependencies.

## Input Data

Example product record:

```json
{
  "id": 12345,
  "name": "курица, грудка",
  "brand": "петелинка",
  "cook": "жареное",
  "alternative_names": ["куриная грудинка"]
}
```

`brand`, `cook`, and `alternative_names` may be missing, empty, or non-canonical.

`nutrients` and other reference fields must not participate in search. Do not modify the source file.

Assume `id` uniquely identifies each product.

## 1. Input Contract and Normalization

**Guaranteed input properties:**

- `query`, `name`, and `alternative_names` are already normalized to lowercase, Unicode NFKC, and `ё → е`.
- Queries do not contain quantities or units of measurement (e.g. `500 г`, `2 шт.`).
- Do not repeat lowercase, NFKC, or `ё → е` normalization.

**Implement one shared normalization pipeline for both indexing and querying:**

- Split strings into tokens using whitespace and punctuation.
- Lemmatize Russian words (`pymorphy3` or an equivalent library).
- Do not aggressively lemmatize brand names.
- Generate Cyrillic and Latin transliteration variants while preserving the original form. For example, `lays` and `лейс` must match each other.
- Preserve meaningful tokens, especially `без`, `с`, `на`, and negations.
- Preserve numbers embedded in names and brands (`7up`, `365 дней`, `4 сезона`).
- Do not generate empty or single-character search keys.

Transliteration must be deterministic. Support common brand spelling variants through a configurable alias dictionary where necessary.

The same normalization rules must be applied when building the index and processing queries.

## 2. Product Subqueries

Generate up to 40 unique search keys (subqueries) for each product:

- `name_full` — complete normalized product name.
- `name_core` — product name without explicitly identified brand and cooking method.
- `alternative_name` — each entry in `alternative_names`.
- `brand+name`.
- `name+cook`.
- `brand+cook`.
- `brand+name+cook`.
- Cyrillic and Latin transliteration variants.
- Meaningful individual tokens.

`cook_family` represents a generalized cooking method, such as:

- `жарка` — frying.
- `варка` — boiling.
- `запекание` — baking.
- `копчение` — smoking.
- `соление` — salting.

Map specific cooking methods to their corresponding families where possible.

Rules:

- Deduplicate generated subqueries.
- Do not generate all possible word permutations.
- Do not remove meaningful prepositions, negations, or numbers.
- Apply a deterministic generation order.
- Respect the 40-subquery limit.
- Do not infer brand or cooking method from arbitrary words in the product name.

## 3. Indexing and Filtering

Build an inverted index:

`subquery → list of product IDs`

For each indexed subquery, store:

- `df` — number of distinct products containing the subquery.
- `idf` — inverse document frequency.

Use:

```text
N = total number of products
idf(q) = log(1 + N / df(q))
```

Remove overly generic subqueries:

- Default threshold: `df > 100`.
- Make the threshold configurable.
- Calculate `df` using distinct product IDs, not the number of occurrences.

**Fallback requirement:**

Every product must retain at least one fallback subquery, even if all its other subqueries are filtered out.

Fallback rules:

- Select deterministically: the longest and most specific available subquery.
- Retain it in the index regardless of the `df` threshold.
- Assign it a low configurable weight.
- Never allow fallback matches to outweigh reliable name or brand matches.

The index must be deterministic and reproducible. Use stable ordering when serializing records and postings lists.

## 4. Query Parsing

Parse the user query into the following structure:

```json
{
  "name": "куриная грудка",
  "brand": "петелинка",
  "cooks": ["жарка"]
}
```

**Brand detection:**

- Build a dictionary from available catalog brands and their transliteration variants.
- Support an additional configurable alias dictionary.
- Use boundary-aware matching to avoid detecting brands inside unrelated words.
- Prefer the longest matching brand.
- If multiple brands are detected, keep only the longest match and ignore the others.
- Do not infer brands from generic words.

**Cooking method detection:**

- Use a dictionary of canonical cooking methods, their families, and inflected forms.
- Examples:
  - `жареный/жареная/жареные → жарка`
  - `вареный/вареная → варка`
  - `запеченный/запеченная → запекание`
- Do not interpret flavor adjectives as cooking methods. For example, `соленая карамель` describes a flavor, not a salting method.
- If multiple cooking methods are detected, return all of them in `cooks`.

Everything not recognized as a brand or cooking method remains part of `name`.

Do not discard meaningful words or negations during parsing.

## 5. Query Subqueries

Generate a limited set of query subqueries using the same normalization pipeline as for product indexing:

- Full query.
- `name`.
- `brand`.
- Each `cook`.
- `brand+name`.
- `name+cook`.
- `brand+cook`.
- `brand+name+cook`.
- Individual meaningful tokens.
- Cyrillic and Latin transliteration variants.

Deduplicate all generated subqueries.

Use the following default query weights:

| Subquery type | Weight |
|---|---:|
| Full query | 3.0 |
| `brand+name+cook` | 2.8 |
| `name` | 2.5 |
| `brand+name` | 2.2 |
| `name+cook` | 2.0 |
| `brand+cook` | 1.5 |
| `brand` or `cook` | 1.2 |
| Individual tokens | 0.5 |

Make weights configurable.

## 6. Candidate Retrieval and Ranking

### Candidate retrieval

1. Retrieve candidates from the postings lists of query subqueries.
2. Merge and deduplicate product IDs.
3. Exclude generic subqueries according to the configured `df` threshold, except for retained fallback keys.
4. Optionally use fuzzy matching to retrieve additional candidates for queries containing typos.

Fuzzy matching requirements:

- Use `rapidfuzz` or an equivalent lightweight implementation.
- Avoid scanning every product or every indexed subquery for each request.
- Use an efficient candidate prefilter, such as character n-grams or a bounded vocabulary search.
- Apply a configurable similarity threshold.
- Fuzzy matches must receive a lower match strength than exact matches.
- Keep fuzzy matching deterministic.

### Scoring

Calculate the following score for each candidate:

```text
base = Σ [
    query_weight(q)
    * field_weight
    * idf(q)
    * match_strength
]

score = base
      + 0.5 * exact_match_bonus
      + 0.3 * phrase_bonus
      + 0.5 * brand_bonus
      + 0.3 * cook_bonus
      - 0.6 * conflict_penalty
```

**Field weights:**

| Field | Weight |
|---|---:|
| `name` | 1.0 |
| `alternative_name` | 0.9 |
| `brand` | 0.7 |
| `cook` | 0.6 |
| `token` | 0.5 |

**Scoring rules:**

- `match_strength` is `1.0` for exact matches and lower for fuzzy matches.
- Count each `(query_subquery, product_field)` match only once.
- Avoid double-counting identical evidence generated through different normalization or transliteration variants.
- `exact_match_bonus` is `1` when the query's name exactly matches the product name or one of its alternative names; otherwise `0`.
- `phrase_bonus` is `1` when a complete query phrase occurs in `name` or `alternative_names`; otherwise `0`.
- `brand_bonus` applies only when a brand is explicitly present in the query and matches the candidate.
- `cook_bonus` applies only when a cooking method is explicitly present in the query and matches the candidate.
- A conflict exists only when both sides contain a non-empty value and the values contradict each other.
- Missing brand or cooking method data must not be treated as a conflict.

**Filtering rules:**

- Brand/cook mismatches may be used for candidate filtering only when the remaining candidate count is at least `min_candidates` (default: 10).
- Otherwise, retain all candidates and let ranking determine the result.
- Never filter candidates solely because their brand or cooking method is missing.
- If no reliable candidates remain, return `no_candidates`.

Use deterministic tie-breaking, for example, by selecting the smaller `id`.

### Confidence

Calculate confidence using the top two candidate scores:

```text
s1 = max(0, top1_score)
s2 = max(0, top2_score)

confidence = s1 / (s1 + s2 + eps)
```

- If there is no second candidate, return `1.0`.
- If both scores are zero, return `0.0`.
- Clamp the result to `[0.0, 1.0]`.

This is a ranking confidence heuristic, not a statistically calibrated probability.

## 7. Search Results

Successful search response:

```json
{
  "query": "жареная куриная грудка петелинка",
  "confidence": 0.83,
  "result": {
    "id": 12345,
    "name": "грудка куриная жареная",
    "brand": "петелинка",
    "cook": "жарка на сковороде",
    "score": 12.4,
    "matched_subqueries": ["brand+name+cook"],
    "explanation": "совпали бренд, название и cook"
  }
}
```

Return the best matching product and the evidence used to rank it. Do not include unrelated reference fields such as `nutrients`.

`explanation` must be generated deterministically from actual matching evidence, not by an LLM.

If no match is found:

```json
{
  "query": "...",
  "confidence": 0.0,
  "result": null,
  "reason": "no_candidates"
}
```

An empty query must be handled explicitly and must not return an arbitrary product.

## 8. CLI

Implement the following commands:

```bash
python -m food_search build  --foods foods.jsonl --index index/
python -m food_search search --index index/ --query "жареная курица" --json
python -m food_search eval   --index index/ --queries eval/queries.jsonl
```

- `build` reads the source file and creates the index.
- `search` loads the existing index and returns the best match.
- `eval` evaluates search quality and performance against known query/product pairs.

Search must not rebuild the index or access the network.

## 9. Technical Requirements

- Python 3.12+.
- No external search servers.
- `pymorphy3` and `rapidfuzz` are allowed; use the standard library for everything else where possible.
- No network requests during build or search.
- Index generation and search results must be deterministic.
- Peak memory usage must not exceed 500 MB.
- Search latency: p95 < 100 ms, including query parsing, candidate retrieval, and ranking, with the index already loaded.
- Use type hints and docstrings.
- Include unit and integration tests.
- Keep the implementation straightforward and maintainable.

## 10. Deliverables

1. Python package with `build`, `search`, and `eval` CLI commands.
2. Generated index in `index/`.
3. `README.md` documenting:
   - Architecture and data flow.
   - Normalization and query parsing.
   - Index format.
   - Filtering thresholds and weights.
   - Ranking and confidence calculation.
   - Evaluation metrics and performance.
   - Known limitations.
4. `tests/` directory.
5. `eval/queries.jsonl` containing at least 100 queries with their correct product IDs.
6. Evaluation report containing:
   - Overall `Recall@1`.
   - `Recall@1` by query category.
   - p50 and p95 search latency.
   - Peak memory usage.

Evaluation queries must not be used to build the index or tune the implementation against the final evaluation set.

## 11. Acceptance Criteria

- Exact product names and aliases: `Recall@1 ≥ 0.95`.
- Queries containing a brand and cooking method: `Recall@1 ≥ 0.80`.
- Typos and transliteration: provide a separate `Recall@1` report.
- Queries without a brand or cooking method must not suffer degraded search quality.
- All tests pass.
- Search results are deterministic across repeated runs and index rebuilds.
- Memory usage and latency meet the specified limits.

## 12. Edge Cases

Test at least the following:

- Empty query.
- Brand-only query.
- Cooking-method-only query.
- Generic words.
- Unknown brands.
- Typos.
- Transliteration.
- Parentheses, commas, and hyphens.
- Numbers embedded in names and brands.
- Negations.
- Identical names associated with different brands or cooking methods.
- Missing fields.
- Long queries.
- All subqueries filtered out.
- Fallback-only matches.
- Multiple detected cooking methods.
- Missing brand/cook information in catalog records.

## 13. Out of Scope

- Web interface.
- Database modifications.
- Neural network training or inference.
- Elasticsearch/OpenSearch.
- External search services or APIs.

## 14. Definition of Done

- [ ] `build` generates a deterministic index from `foods.jsonl`.
- [ ] `search` returns `result` and `confidence` in JSON.
- [ ] The parser extracts `name`, `brand`, and `cooks`.
- [ ] Indexing and querying use the same normalization pipeline.
- [ ] Generic subqueries are filtered and fallback retrieval works.
- [ ] Brand and cooking method affect ranking without breaking queries that do not contain them.
- [ ] Fuzzy matching handles typos without scanning the entire catalog.
- [ ] Ranking, tie-breaking, and explanations are deterministic.
- [ ] `eval` calculates `Recall@1` and latency metrics.
- [ ] README and tests are complete.
- [ ] Memory and latency requirements are satisfied.