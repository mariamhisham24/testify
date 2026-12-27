"""Advanced RAG: hybrid retrieval + reranking + query rewriting.

This runs genuinely in the citation path: vector candidates from pgvector are reranked with BM25-style
keyword scoring over a rewritten (synonym-expanded) query, so exact
terms like "HttpOnly" or "frame-ancestors" cannot be lost by pure
embedding similarity, and Arabic/English synonyms meet in the
middle. Every hit carries its retrieval provenance (vector score,
keyword score, matched terms, source chunk) for the report.

Pure functions — measured by backend/rag_eval with a labelled set
(hit@k / MRR, vector-only vs hybrid ablation).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable, Iterable

_TOKEN = re.compile(r"[a-z0-9]+|[\u0600-\u06FF]+")
_STOP = frozenset(
    "the a an and or of to in on for with is are be must should "
    "this that it as at by from".split())

# Domain synonym expansion (query rewriting). Keys match query
# tokens; values are added terms. Arabic keys bridge to the
# English standards corpus and vice versa.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "duplicate": ("idempotency", "double", "submit", "orders"),
    "double": ("duplicate", "idempotency", "submit"),
    "rtl": ("bidi", "dir", "arabic", "isolation"),
    "arabic": ("rtl", "bidi", "dir"),
    "عربي": ("rtl", "bidi", "arabic"),
    "contrast": ("wcag", "luminance", "ratio"),
    "cookie": ("httponly", "samesite", "secure", "flags"),
    "headers": ("csp", "content", "security", "policy", "frame"),
    "overflow": ("horizontal", "scroll", "reflow", "mobile"),
    "keyboard": ("focus", "trap", "tab", "wcag"),
    "offline": ("network", "failure", "retry", "loading"),
    "quantity": ("negative", "boundary", "validation", "zero"),
    "link": ("broken", "404", "internal"),
    "secret": ("exposed", "api", "key", "javascript"),
    "loading": ("stuck", "spinner", "network", "error"),
    "label": ("accessible", "aria", "name", "vague"),
}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall((text or "").lower())
            if t not in _STOP and len(t) > 1]


def rewrite_query(query: str) -> tuple[str, list[str]]:
    """(expanded query text, added terms). Deterministic rewriting:
    domain synonyms only, original terms always kept first."""
    tokens = tokenize(query)
    added: list[str] = []
    for token in tokens:
        for synonym in _SYNONYMS.get(token, ()):
            if synonym not in tokens and synonym not in added:
                added.append(synonym)
    expanded = query + (" " + " ".join(added) if added else "")
    return expanded, added


def bm25_scores(query_terms: list[str],
                documents: list[str],
                *, k1: float = 1.5, b: float = 0.75) -> list[float]:
    """Classic BM25 over the candidate set (small, in-memory)."""
    if not documents:
        return []
    doc_tokens = [tokenize(d) for d in documents]
    lengths = [len(t) or 1 for t in doc_tokens]
    avg_len = sum(lengths) / len(lengths)
    doc_freq: Counter[str] = Counter()
    for tokens in doc_tokens:
        doc_freq.update(set(tokens))
    n = len(documents)
    scores: list[float] = []
    for tokens, length in zip(doc_tokens, lengths):
        tf = Counter(tokens)
        score = 0.0
        for term in set(query_terms):
            if term not in tf:
                continue
            df = doc_freq[term]
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            denom = tf[term] + k1 * (1 - b + b * length / avg_len)
            score += idf * (tf[term] * (k1 + 1)) / denom
        scores.append(score)
    return scores


def hybrid_rank(
    query: str,
    candidates: Iterable[dict[str, Any]],
    *,
    vector_weight: float = 0.65,
    rewrite: bool = True,
    top_k: int = 6,
) -> list[dict[str, Any]]:
    """Rerank vector candidates with BM25 over the rewritten query.

    Candidate dicts need title/content and a vector ``score``.
    Returned hits keep every original field and gain ``score``
    (hybrid, 0..1), ``vector_score``, ``keyword_score``,
    ``matched_terms`` and ``retrieval`` provenance.
    """
    items = [dict(c) for c in candidates]
    if not items:
        return []
    expanded, added = rewrite_query(query) if rewrite else (query, [])
    terms = tokenize(expanded)
    docs = [f"{c.get('title') or ''} {c.get('content') or ''}"
            for c in items]
    raw = bm25_scores(terms, docs)
    peak = max(raw) if raw else 0.0
    for item, doc, keyword_raw in zip(items, docs, raw):
        vector = float(item.get("score") or 0.0)
        keyword = (keyword_raw / peak) if peak > 0 else 0.0
        # Title term overlap is the strongest rerank signal for
        # standards chunks ("WCAG 1.4.3 Contrast" in the title).
        title_terms = set(tokenize(str(item.get("title") or "")))
        title_boost = min(0.08, 0.02 * len(title_terms & set(terms)))
        hybrid = min(1.0, vector_weight * vector
                     + (1 - vector_weight) * keyword + title_boost)
        item["vector_score"] = round(vector, 4)
        item["keyword_score"] = round(keyword, 4)
        item["score"] = round(hybrid, 4)
        item["matched_terms"] = sorted(set(terms) & set(tokenize(doc)))[:12]
        item["retrieval"] = {
            "method": "hybrid_vector_bm25_rerank",
            "query_rewritten": bool(added),
            "added_terms": added,
        }
    items.sort(key=lambda c: c["score"], reverse=True)
    return items[:top_k]


def evaluate_retrieval(
    cases: Iterable[dict[str, Any]],
    rank_fn: Callable[[str], list[dict[str, Any]]],
    *,
    k: int = 3,
) -> dict[str, Any]:
    """hit@k + MRR over labelled cases.

    Each case: {"query": str, "expected_title_contains": str}.
    A hit is a returned chunk whose title contains the expected
    substring (case-insensitive).
    """
    cases = list(cases)
    hits = 0
    reciprocal = 0.0
    per_case = []
    for case in cases:
        ranked = rank_fn(case["query"])[:k]
        expected = str(case["expected_title_contains"]).lower()
        rank = next(
            (i + 1 for i, hit in enumerate(ranked)
             if expected in str(hit.get("title") or "").lower()),
            None)
        if rank:
            hits += 1
            reciprocal += 1.0 / rank
        per_case.append({"query": case["query"], "rank": rank})
    total = len(cases) or 1
    return {
        "cases": len(cases),
        f"hit@{k}": round(hits / total, 4),
        "mrr": round(reciprocal / total, 4),
        "per_case": per_case,
    }
