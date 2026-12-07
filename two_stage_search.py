"""Two-stage search over a food catalog — one self-contained file.

Stage 1 turns the query into normalised subqueries with the same function used
for catalog fields, looks them up in an inverted index (rarest first) and
collects a bounded candidate set.

Stage 2 compares those candidates with the original query (name/alias
similarity, word overlap, brand and cooking-method matching, typo-tolerant
words) and returns the best product with a confidence score, the matched
subqueries and a short explanation.

CLI:
    python two_stage_search.py build  --foods foods.jsonl --index index/
    python two_stage_search.py search --index index/ --query "..." [--json]

Python API:
    build_index("foods.jsonl", "index/")
    searcher = load_searcher("index/")
    searcher.search("...")
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz, process
from rapidfuzz.distance import DamerauLevenshtein

INDEX_FILE = "index.json"

# ---------------------------------------------------------------------------
# Dictionaries
# ---------------------------------------------------------------------------

#: Words ignored in subquery "content" variants.  Negations (без, не) and
#: numbers are deliberately not listed: they distinguish products.
STOPWORDS = frozenset(
    "а бы в во для до же за и из или к ко ли на над о об от по под при про с со у "
    "через an and at by for in of on or the to with".split()
)

#: Generalized cooking methods.  Each family lists lemma phrases; multi-word
#: phrases are matched before their single-word parts.
COOK_FAMILIES: Dict[str, Tuple[str, ...]] = {
    "жарка": ("жареный", "жарить", "обжарить", "поджарить", "гриль", "барбекю", "мангал",
              "фритюр", "на жара", "на гриль", "на сковорода", "на огонь"),
    "варка": ("вареный", "варить", "сварить", "заварить", "варка", "припустить"),
    "парка": ("на пара", "на пар", "паровой"),
    "запекание": ("запеченый", "запечь", "запекать", "печеный", "в духовка"),
    "копчение": ("копченый", "коптить", "копчение"),
    "соление": ("соленый", "солить", "посолить", "соление", "слабосоленый"),
    "тушение": ("тушеный", "тушить", "томить", "тушение"),
    "сушка": ("сушеный", "сушить", "сушка"),
    "вяление": ("вяленый", "вялить", "вяление"),
    "маринование": ("мариновать", "маринование"),
    "заморозка": ("заморозить", "замороженный", "заморозка"),
    "консервирование": ("консервировать", "законсервировать", "консервированный"),
    "пастеризация": ("пастеризовать", "пастеризованный"),
    "стерилизация": ("стерилизовать", "стерилизованный"),
    "бланширование": ("бланшировать", "бланшированный"),
    "пассерование": ("пассеровать", "пассерованный"),
    "разогрев": ("разогреть", "разогретый"),
    "приготовление": ("приготовить", "обработанный"),
}

#: (lemma-phrase, family), longest phrase first.
COOK_PATTERNS = tuple(
    sorted(
        (
            (tuple(pattern.split()), family)
            for family, patterns in COOK_FAMILIES.items()
            for pattern in patterns
        ),
        key=lambda item: (-len(item[0]), item[1], item[0]),
    )
)

#: Common brand spelling variants (irregular transliterations only; regular
#: Cyrillic/Latin pairs are bridged automatically by transliteration).
BRAND_ALIASES: Tuple[Tuple[str, ...], ...] = (
    ("lays", "лейс", "лайс"),
    ("kfc", "кфс"),
    ("nestle", "нестле"),
    ("danone", "данон"),
    ("mcdonalds", "макдоналдс", "макдональдс"),
    ("coca-cola", "кока-кола"),
    ("pepsi", "пепси"),
    ("mars", "марс"),
    ("milka", "милка"),
    ("oreo", "орео"),
    ("pringles", "принглс"),
    ("heinz", "хайнц", "хейнц"),
    ("red bull", "ред булл"),
    ("burger king", "бургер кинг"),
    ("subway", "сабвей"),
    ("dominos", "доминос"),
    ("pizza hut", "пицца хат"),
    ("taco bell", "тако белл"),
    ("little caesars", "литл сисарс"),
    ("fitkit", "фиткит"),
    ("campina", "кампина"),
    ("hortex", "хортекс"),
    ("alpro", "альпро"),
    ("kellogg's", "келлогс", "келлоггс"),
    ("evian", "эвиан"),
    ("7up", "7уп", "7ап", "севенап", "севен ап"),
    ("aroy-d", "арой ди"),
    ("sen soy", "сен сой"),
    ("mori-nu", "мори ну"),
    ("alpen gold", "альпен голд", "альпенголд", "альпенгольд"),
    ("danissimo", "даниссимо", "данисимо"),
    ("ашан", "auchan"),
    ("магнит", "magnit"),
    ("пятерочка", "pyaterochka"),
    ("петелинка", "petelinka"),
    ("мираторг", "miratorg"),
    ("черкизово", "cherkizovo"),
    ("роллтон", "ролтон", "rollton"),
    ("яшкино", "yashkino"),
    ("вкусвилл", "vkusvill", "вв"),
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """Tunables shared by the index builder and the searcher."""

    max_subqueries: int = 24
    max_ngram: int = 3
    expanded_max_subqueries: int = 48
    expanded_max_ngram: int = 5

    df_threshold: int = 400  # subqueries in more records are not indexed
    max_candidates: int = 120
    min_candidates: int = 10  # below this, retry with expanded subqueries

    min_confidence: float = 0.45
    name_char_weight: float = 0.5  # name similarity: chars vs lemma F1
    word_typo_threshold: float = 0.82
    typo_threshold: float = 0.80  # surface-vocabulary typo correction
    typo_short_threshold: float = 0.92
    conflict_factor: float = 0.55
    weights: Dict[str, float] = field(
        default_factory=lambda: {"name": 0.40, "words": 0.15, "brand": 0.30, "cook": 0.15}
    )


CONFIG = Config()

# ---------------------------------------------------------------------------
# Normalisation: text, tokens, lemmas, transliteration
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def prepare(text: str) -> str:
    """Case-fold, NFKC-normalise and replace ``ё`` with ``е``."""
    return unicodedata.normalize("NFKC", text.casefold()).replace("ё", "е").strip()


def tokenize(text: str) -> Tuple[str, ...]:
    """Split normalised text into letter/digit tokens."""
    return tuple(TOKEN_RE.findall(prepare(text)))


_MORPH = None


def _morph():
    global _MORPH
    if _MORPH is None:
        import pymorphy3

        _MORPH = pymorphy3.MorphAnalyzer()
    return _MORPH


@lru_cache(maxsize=None)
def lemmatize(token: str) -> str:
    """Return the lemma of one token (numbers and Latin words stay as-is)."""
    if not token or token.isdigit():
        return token
    return _morph().parse(token)[0].normal_form.replace("ё", "е")


@dataclass(frozen=True)
class Token:
    surface: str
    lemma: str


def analyze(text: str) -> Tuple[Token, ...]:
    """Tokenise and lemmatise text."""
    return tuple(Token(t, lemmatize(t)) for t in tokenize(text))


_CYR = "абвгдежзийклмнопрстуфхцчшщъыьэюя"
_LAT = ("a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o",
        "p", "r", "s", "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "", "y", "",
        "e", "yu", "ya")
CYR_TO_LAT = dict(zip(_CYR, _LAT))
LAT_TO_CYR = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ("а", "б", "к", "д", "е", "ф", "г", "х", "и", "дж", "к", "л", "м", "н", "о",
     "п", "к", "р", "с", "т", "у", "в", "в", "кс", "й", "з"),
))
_DIGRAPHS = {"shch": "щ", "sch": "щ", "sh": "ш", "ch": "ч", "zh": "ж", "kh": "х",
             "ts": "ц", "ya": "я", "yu": "ю", "yo": "е", "ye": "е", "ph": "ф",
             "th": "т", "dj": "дж"}
_ALT_DIGRAPHS = {**_DIGRAPHS, "ch": "х"}  # "hochland" -> "хохланд"


def _to_cyr(word: str, digraphs: Dict[str, str]) -> str:
    out, i = [], 0
    while i < len(word):
        for digraph in sorted(digraphs, key=len, reverse=True):
            if word.startswith(digraph, i):
                out.append(digraphs[digraph])
                i += len(digraph)
                break
        else:
            out.append("э" if i == 0 and word[i] == "e" else LAT_TO_CYR.get(word[i], word[i]))
            i += 1
    return "".join(out)


def to_latin(word: str) -> str:
    return "".join(CYR_TO_LAT.get(char, char) for char in word)


@lru_cache(maxsize=None)
def word_forms(word: str) -> frozenset:
    """All known equivalent spellings of a word (inflection + transliteration)."""
    lemma = lemmatize(word)
    forms = {word, lemma, to_latin(word), _to_cyr(word, _DIGRAPHS),
             _to_cyr(word, _ALT_DIGRAPHS), to_latin(lemma)}
    forms.discard("")
    return frozenset(forms)


def token_forms(token: Token) -> frozenset:
    return word_forms(token.surface) | word_forms(token.lemma)

# ---------------------------------------------------------------------------
# Shared subquery generation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Subquery:
    key: str
    kind: str

    def label(self) -> str:
        return f"{self.kind}:{self.key}"


def _is_word(lemma: str) -> bool:
    return len(lemma) >= 2 or lemma.isdigit()


def generate_subqueries(
    text: str, config: Config = CONFIG, expanded: bool = False
) -> Tuple[Subquery, ...]:
    """Generate a limited set of normalised subqueries from text.

    Used for both query text and catalog fields.  Emits (in order): the
    preserved surface phrase, lemma phrase, stop-word-free phrase and lemma
    variants, a sorted-word lemma variant, consecutive word n-grams and
    individual meaningful words (plus transliterations).  Deterministic and
    capped by ``max_subqueries`` (``expanded_max_subqueries`` when expanded).
    """
    tokens = analyze(text)
    if not tokens:
        return ()

    limit = config.expanded_max_subqueries if expanded else config.max_subqueries
    max_ngram = config.expanded_max_ngram if expanded else config.max_ngram
    surfaces = [t.surface for t in tokens]
    lemmas = [t.lemma for t in tokens]
    content = [t for t in tokens if t.lemma not in STOPWORDS and t.surface not in STOPWORDS]
    content_surfaces = [t.surface for t in content]
    content_lemmas = [t.lemma for t in content]

    result: Dict[str, Subquery] = {}

    def add(key: str, kind: str) -> None:
        if key and key not in result and len(result) < limit:
            result[key] = Subquery(key, kind)

    add(" ".join(surfaces), "phrase")
    add(" ".join(lemmas), "lemma")
    add(" ".join(content_surfaces), "content")
    add(" ".join(content_lemmas), "content_lemma")
    if len(content_lemmas) > 1:
        add(" ".join(sorted(content_lemmas)), "sorted")

    for size in range(min(max_ngram, len(content_lemmas)), 1, -1):
        for start in range(len(content_lemmas) - size + 1):
            add(" ".join(content_lemmas[start:start + size]), "ngram")

    for token in content:
        if _is_word(token.lemma):
            add(token.lemma, "word")
        if token.surface.isascii():
            for cyr in (_to_cyr(token.surface, _DIGRAPHS), _to_cyr(token.surface, _ALT_DIGRAPHS)):
                candidate = lemmatize(cyr)
                if _is_word(candidate):
                    add(candidate, "word")
        if expanded and _is_word(token.surface):
            add(token.surface, "surface")
            if not token.surface.isascii():
                add(to_latin(token.surface), "word")
    return tuple(result.values())


# ---------------------------------------------------------------------------
# Query parsing: brand and cooking-method detection
# ---------------------------------------------------------------------------


def detect_cook_spans(tokens: Sequence[Token]) -> List[Tuple[int, int, str]]:
    """Return ``(start, end, family)`` cooking-method spans in reading order."""
    lemmas = [t.lemma for t in tokens]
    spans: List[Tuple[int, int, str]] = []
    i = 0
    while i < len(lemmas):
        for pattern, family in COOK_PATTERNS:
            if tuple(lemmas[i:i + len(pattern)]) == pattern:
                spans.append((i, i + len(pattern), family))
                i += len(pattern)
                break
        else:
            i += 1
    return spans


def detect_families(tokens: Sequence[Token]) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(family for _, _, family in detect_cook_spans(tokens)))


class BrandMatcher:
    """Longest-match brand recognition over catalog brands and aliases."""

    def __init__(self, products: Iterable["Product"]) -> None:
        alias = defaultdict(set)
        for group in BRAND_ALIASES:
            for member in group:
                alias[prepare(member)].update(prepare(other) for other in group)
        entries, seen = [], set()
        for brand in sorted({prepare(p.brand) for p in products if p.brand}):
            for variant in {brand, *alias.get(brand, ())}:
                tokens = tokenize(variant)
                if tokens and (brand, tokens) not in seen:
                    seen.add((brand, tokens))
                    entries.append((brand, tuple(word_forms(t) for t in tokens)))
        self.entries = tuple(entries)

    def match(self, tokens: Sequence[Token]) -> Optional[Tuple[str, int, int]]:
        """Return ``(canonical brand, start, end)`` of the best match."""
        if not tokens:
            return None
        query = [token_forms(t) for t in tokens]
        best: Optional[Tuple[Tuple, Tuple[str, int, int]]] = None
        for brand, form in self.entries:
            size = len(form)
            for start in range(len(tokens) - size + 1):
                if all(form[i] & query[start + i] for i in range(size)):
                    rank = (-size, start, brand)
                    if best is None or rank < best[0]:
                        best = (rank, (brand, start, start + size))
        return best[1] if best else None


@dataclass(frozen=True)
class Query:
    raw: str
    tokens: Tuple[Token, ...]
    name_tokens: Tuple[Token, ...]
    brand: Optional[str]
    cooks: Tuple[str, ...]
    cook_tokens: Tuple[Token, ...]


def parse_query(query: str, brand_matcher: BrandMatcher) -> Query:
    """Split a query into dish words, brand and cooking methods."""
    raw = prepare(query)
    tokens = analyze(raw)
    brand_match = brand_matcher.match(tokens)
    brand, brand_tokens = None, set()
    if brand_match:
        brand, start, end = brand_match
        brand_tokens = set(range(start, end))
    remaining = [t for i, t in enumerate(tokens) if i not in brand_tokens]
    spans = detect_cook_spans(remaining)
    cook_positions = {i for start, end, _ in spans for i in range(start, end)}
    name_tokens = tuple(t for i, t in enumerate(remaining) if i not in cook_positions)
    cook_tokens = tuple(t for i, t in enumerate(remaining) if i in cook_positions)
    cooks = tuple(dict.fromkeys(family for _, _, family in spans))
    return Query(raw, tokens, name_tokens, brand, cooks, cook_tokens)

# ---------------------------------------------------------------------------
# Catalog index: build and load
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    brand: Optional[str]
    cook: Optional[str]
    alt: Tuple[str, ...]
    fams: Tuple[str, ...]
    nbrand: Optional[str] = None


def _cook_text(record: dict) -> Optional[str]:
    """Catalog ``cook`` may be a string or a list of strings."""
    cook = record.get("cook")
    return ", ".join(cook) if isinstance(cook, list) else cook


def _product_families(name: str, cook: Optional[str]) -> Tuple[str, ...]:
    families = list(detect_families(analyze(cook))) if cook else []
    families += [f for f in detect_families(analyze(name)) if f not in families]
    return tuple(families)


def build_index(
    foods_path: str,
    index_dir: str,
    config: Config = CONFIG,
    progress: bool = False,
) -> Dict[str, int]:
    """Build ``index_dir/index.json`` from the JSONL catalog."""
    postings: Dict[str, List[int]] = defaultdict(list)
    products: List[dict] = []
    vocabulary = set()

    with open(foods_path, "r", encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            record = json.loads(line)
            product_id = len(products)
            name = record["name"]
            brand = record.get("brand") or None
            cook = _cook_text(record)
            alt = record.get("alternative_names") or []
            products.append({
                "name": name,
                "brand": brand,
                "cook": cook,
                "alt": list(alt),
                "fams": list(_product_families(name, cook)),
            })

            seen = set()
            for text in (name, *alt, brand or "", cook or ""):
                for subquery in generate_subqueries(text, config):
                    if subquery.key not in seen:
                        seen.add(subquery.key)
                        postings[subquery.key].append(product_id)

            for text in (name, *alt, cook or "", brand or ""):
                for token in analyze(text):
                    vocabulary.add(token.surface)

    kept = {key: ids for key, ids in postings.items() if len(ids) <= config.df_threshold}
    payload = {
        "products": products,
        "postings": dict(sorted(kept.items())),
        "vocabulary": sorted(vocabulary),
    }
    index_path = Path(index_dir)
    index_path.mkdir(parents=True, exist_ok=True)
    target = index_path / INDEX_FILE
    target.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    stats = {
        "n_products": len(products),
        "n_subqueries": len(kept),
        "n_removed": len(postings) - len(kept),
        "n_postings": sum(len(ids) for ids in kept.values()),
        "bytes": target.stat().st_size,
    }
    if progress:
        print(
            f"index built: {stats['n_products']} products, {stats['n_subqueries']} subqueries"
            f" ({stats['n_removed']} too frequent), {stats['n_postings']} postings,"
            f" {stats['bytes'] / 1e6:.1f} MB"
        )
    return stats

# ---------------------------------------------------------------------------
# Two-stage searcher
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    product_id: int
    confidence: float
    components: Dict[str, float]
    matched: Tuple[Subquery, ...]
    conflict: bool


class Searcher:
    """Stage 1 retrieves candidates from subqueries, stage 2 ranks them."""

    def __init__(
        self,
        products: Sequence[Product],
        postings: Dict[str, Tuple[int, ...]],
        vocabulary: Sequence[str],
        config: Config = CONFIG,
    ) -> None:
        self.products = tuple(products)
        self.postings = postings
        self.vocabulary = tuple(vocabulary)
        self.config = config
        self.brand_matcher = BrandMatcher(self.products)
        self._idf_cache: Dict[str, float] = {}

    # -- public API ---------------------------------------------------

    def search(self, query: str) -> Dict[str, object]:
        """Return ``{food, confidence, matched_subqueries, explanation}``."""
        parsed = parse_query(query, self.brand_matcher)
        if not parsed.tokens:
            return _no_result("Empty query.")

        candidates = self._candidates(parsed, expanded=False)
        if len(candidates) < self.config.min_candidates:
            candidates = self._candidates(parsed, expanded=True)
        if not candidates:
            return _no_result("No indexed subqueries matched the query.")

        ranked = sorted(
            (self._rank(parsed, product_id, matched)
             for product_id, matched in candidates.items()),
            key=lambda candidate: (-candidate.confidence, candidate.product_id),
        )
        best = ranked[0]
        if best.confidence < self.config.min_confidence:
            return _no_result(
                f"Best candidate confidence {best.confidence:.2f} is below "
                f"the threshold {self.config.min_confidence:.2f}."
            )
        product = self.products[best.product_id]
        return {
            "food": {
                "id": product.id,
                "name": product.name,
                "brand": product.brand,
                "cook": product.cook,
                "alternative_names": list(product.alt),
            },
            "confidence": round(best.confidence, 6),
            "matched_subqueries": [subquery.label() for subquery in best.matched],
            "explanation": self._explain(best),
        }

    # -- stage 1: candidate retrieval ---------------------------------

    def _idf(self, key: str) -> float:
        value = self._idf_cache.get(key)
        if value is None:
            ids = self.postings.get(key)
            value = math.log1p(len(self.products) / len(ids)) if ids else 0.0
            self._idf_cache[key] = value
        return value

    def _features(self, parsed: Query, expanded: bool) -> List[Subquery]:
        texts = [parsed.raw]
        if parsed.name_tokens:
            texts.append(" ".join(token.surface for token in parsed.name_tokens))
        if parsed.brand:
            texts.append(parsed.brand)
        if parsed.cook_tokens:
            texts.append(" ".join(token.surface for token in parsed.cook_tokens))
        seen: Dict[str, Subquery] = {}
        for text in texts:
            for subquery in generate_subqueries(text, self.config, expanded):
                seen.setdefault(subquery.key, subquery)
        return list(seen.values())

    def _typo_features(self, parsed: Query) -> List[Subquery]:
        """Subqueries of spelling-corrected query variants."""
        corrections = []
        for position, token in enumerate(parsed.tokens):
            fixed = self._correct(token.surface)
            if fixed:
                corrections.append((position, fixed))
        if not corrections:
            return []
        surfaces = [token.surface for token in parsed.tokens]
        fully_corrected = list(surfaces)
        for position, fixed in corrections:
            fully_corrected[position] = fixed
        variants = [" ".join(fully_corrected)]
        for position, fixed in corrections:
            variant = list(surfaces)
            variant[position] = fixed
            variants.append(" ".join(variant))
        seen: Dict[str, Subquery] = {}
        for variant in variants[:5]:
            for subquery in generate_subqueries(variant, self.config, expanded=True):
                seen.setdefault(subquery.key, subquery)
        return list(seen.values())

    def _correct(self, surface: str) -> Optional[str]:
        if len(surface) < 3:
            return None
        threshold = (
            self.config.typo_short_threshold
            if len(surface) <= 4
            else self.config.typo_threshold
        )
        matches = process.extract(
            surface,
            self.vocabulary,
            scorer=DamerauLevenshtein.normalized_similarity,
            score_cutoff=threshold,
            limit=3,
        )
        for candidate, _, _ in sorted(matches, key=lambda item: (-item[1], item[0])):
            if candidate != surface:
                return candidate
        return None

    def _candidates(
        self, parsed: Query, expanded: bool
    ) -> Dict[int, Dict[str, Subquery]]:
        features = self._features(parsed, expanded)
        if expanded:
            features += self._typo_features(parsed)
        matched: Dict[int, Dict[str, Subquery]] = {}
        for subquery in sorted(features, key=lambda sq: (-self._idf(sq.key), sq.key)):
            for product_id in self.postings.get(subquery.key, ()):
                matched.setdefault(product_id, {}).setdefault(subquery.key, subquery)
        if len(matched) > self.config.max_candidates:
            def evidence(item):
                product_id, subqueries = item
                return (-sum(self._idf(key) for key in subqueries), product_id)
            matched = dict(sorted(matched.items(), key=evidence)[: self.config.max_candidates])
        return matched

    # -- stage 2: precise ranking -------------------------------------

    def _rank(
        self, parsed: Query, product_id: int, matched: Dict[str, Subquery]
    ) -> Candidate:
        product = self.products[product_id]
        components: Dict[str, float] = {}
        conflict = False

        if parsed.name_tokens:
            components["name"] = max(
                self._field_similarity(parsed.name_tokens, text)
                for text in (product.name, *product.alt)
            )
            components["words"] = self._words_component(parsed.name_tokens, product)
        brand = self._brand_component(parsed, product)
        if brand is not None:
            components["brand"], brand_conflict = brand
            conflict |= brand_conflict
        cook = self._cook_component(parsed, product)
        if cook is not None:
            components["cook"], cook_conflict = cook
            conflict |= cook_conflict

        weights = self.config.weights
        total = sum(weights[name] for name in components)
        confidence = sum(weights[name] * value for name, value in components.items()) / total
        if conflict:
            confidence *= self.config.conflict_factor
        confidence = min(1.0, max(0.0, confidence))

        ordered = sorted(matched.values(), key=lambda sq: (-self._idf(sq.key), sq.key))
        return Candidate(product_id, confidence, components, tuple(ordered[:10]), conflict)

    def _token_idf(self, lemma: str) -> float:
        ids = self.postings.get(lemma)
        df = len(ids) if ids else self.config.df_threshold + 1
        return math.log1p(len(self.products) / df)

    def _token_similarity(self, first: Token, second: Token) -> float:
        """Word similarity: exact/lemma, transliteration or a small typo."""
        if first.surface == second.surface or first.lemma == second.lemma:
            return 1.0
        if word_forms(first.surface) & word_forms(second.surface):
            return 1.0
        best = max(
            DamerauLevenshtein.normalized_similarity(first.surface, second.surface),
            DamerauLevenshtein.normalized_similarity(first.surface, second.lemma),
            DamerauLevenshtein.normalized_similarity(first.lemma, second.surface),
            DamerauLevenshtein.normalized_similarity(first.lemma, second.lemma),
        )
        return best if best >= self.config.word_typo_threshold else 0.0

    def _content(self, tokens: Sequence[Token]) -> List[Token]:
        return [t for t in tokens if t.lemma not in STOPWORDS and t.surface not in STOPWORDS]

    def _f1(self, query: Sequence[Token], field: Sequence[Token]) -> float:
        query, field = self._content(query), self._content(field)
        if not query or not field:
            return 0.0
        query_weights = [self._token_idf(t.lemma) for t in query]
        field_weights = [self._token_idf(t.lemma) for t in field]

        def best(token: Token, others: Sequence[Token]) -> float:
            return max((self._token_similarity(token, other) for other in others), default=0.0)

        recall = sum(w * best(t, field) for t, w in zip(query, query_weights)) / sum(query_weights)
        precision = sum(w * best(t, query) for t, w in zip(field, field_weights)) / sum(field_weights)
        return 2 * recall * precision / (recall + precision) if recall + precision else 0.0

    def _field_similarity(self, query: Sequence[Token], text: str) -> float:
        field = analyze(text)
        if not field:
            return 0.0
        query_text = " ".join(t.surface for t in query)
        field_text = " ".join(t.surface for t in field)
        if query_text == field_text:
            return 1.0
        char = max(fuzz.ratio(query_text, field_text), fuzz.token_sort_ratio(query_text, field_text)) / 100
        return self.config.name_char_weight * char + (1 - self.config.name_char_weight) * self._f1(query, field)

    def _dish_tokens(self, product: Product) -> List[Token]:
        tokens: List[Token] = []
        for text in (product.name, *product.alt, product.cook or ""):
            tokens.extend(analyze(text))
        return tokens

    def _words_component(self, query: Sequence[Token], product: Product) -> float:
        query = self._content(query)
        field = self._content(self._dish_tokens(product))
        if not query or not field:
            return 0.0
        weights = [self._token_idf(t.lemma) for t in query]
        matched = sum(
            w * max((self._token_similarity(t, other) for other in field), default=0.0)
            for t, w in zip(query, weights)
        )
        return min(1.0, matched / sum(weights))

    def _brand_component(self, parsed: Query, product: Product) -> Optional[Tuple[float, bool]]:
        """Brand match score; ``None`` when the query names no brand.

        A catalog record without a brand cannot satisfy a brand request, so it
        scores zero rather than being silently ignored.
        """
        if not parsed.brand:
            return None
        if not product.nbrand:
            return 0.0, False
        if _same_brand(product.nbrand, parsed.brand):
            return 1.0, False
        similarity = fuzz.ratio(product.nbrand, parsed.brand) / 100
        if similarity >= 0.85:
            return similarity, False
        return 0.0, True

    def _cook_component(self, parsed: Query, product: Product) -> Optional[Tuple[float, bool]]:
        """Cooking-method score; ``None`` when the query names no method."""
        if not parsed.cooks:
            return None
        if not product.fams:
            return 0.0, False
        overlap = len(set(parsed.cooks) & set(product.fams))
        if overlap:
            return overlap / len(set(parsed.cooks)), False
        return 0.0, True

    # -- output -------------------------------------------------------

    @staticmethod
    def _explain(candidate: Candidate) -> str:
        parts = [f"{name} {value:.2f}" for name, value in candidate.components.items()]
        if candidate.conflict:
            parts.append("brand/cooking conflict")
        return "Matched " + ", ".join(parts) + f"; confidence {candidate.confidence:.2f}."


def _same_brand(first: str, second: str) -> bool:
    first_tokens, second_tokens = tokenize(first), tokenize(second)
    return len(first_tokens) == len(second_tokens) and all(
        word_forms(a) & word_forms(b) for a, b in zip(first_tokens, second_tokens)
    )


def _no_result(explanation: str) -> Dict[str, object]:
    return {"food": None, "confidence": 0.0, "matched_subqueries": [], "explanation": explanation}


def load_searcher(index_dir: str, config: Config = CONFIG) -> Searcher:
    """Load the index directory and return a ready-to-use searcher."""
    payload = json.loads((Path(index_dir) / INDEX_FILE).read_text(encoding="utf-8"))
    products = tuple(
        Product(
            id=index,
            name=item["name"],
            brand=item["brand"],
            cook=item["cook"],
            alt=tuple(item["alt"]),
            fams=tuple(item["fams"]),
            nbrand=prepare(item["brand"]) if item["brand"] else None,
        )
        for index, item in enumerate(payload["products"])
    )
    postings = {key: tuple(ids) for key, ids in payload["postings"].items()}
    return Searcher(products, postings, payload["vocabulary"], config)

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Two-stage food search.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="build the index")
    build.add_argument("--foods", default="foods.jsonl")
    build.add_argument("--index", default="index/")
    build.add_argument("--json", action="store_true")
    search = commands.add_parser("search", help="search the index")
    search.add_argument("--index", default="index/")
    search.add_argument("--query", required=True)
    search.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    if args.command == "build":
        stats = build_index(args.foods, args.index, progress=not args.json)
        if args.json:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0

    response = load_searcher(args.index).search(args.query)
    if args.json:
        print(json.dumps(response, ensure_ascii=False, indent=2))
        return 0
    food = response["food"]
    print(f"query:       {args.query}")
    if food is None:
        print(f"no result:   {response['explanation']}")
        return 0
    print(f"id:          {food['id']}")
    print(f"name:        {food['name']}")
    print(f"brand:       {food['brand']}")
    print(f"cook:        {food['cook']}")
    print(f"confidence:  {response['confidence']}")
    print(f"matched:     {', '.join(response['matched_subqueries'])}")
    print(f"explanation: {response['explanation']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
