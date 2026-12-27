"""Retrieval evaluation: vector-only vs hybrid vs no-rewrite.

Labelled queries over the platform knowledge seed (standards +
fixes + knowledge packs). Vector scores come from the real
fastembed model when available (backend venv);
otherwise a TF-IDF cosine proxy is used and labelled as such —
numbers are never presented as the other thing.

Run from backend/:
  .\\.venv\\Scripts\\python.exe -m rag_eval.run_eval
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.advanced import evaluate_retrieval, hybrid_rank, tokenize  # noqa: E402
from app.rag.knowledge_seed import KNOWLEDGE_SEED  # noqa: E402

CASES = [
    {"query": "duplicate orders double submit checkout",
     "expected_title_contains": "double-submit"},
    {"query": "arabic phone number direction bidi",
     "expected_title_contains": "bidi"},
    {"query": "text contrast ratio too low",
     "expected_title_contains": "Contrast Minimum"},
    {"query": "cookie httponly samesite flags",
     "expected_title_contains": "security headers, cookies"},
    {"query": "missing content security policy header",
     "expected_title_contains": "security headers"},
    {"query": "horizontal overflow mobile scroll",
     "expected_title_contains": "Reflow"},
    {"query": "keyboard focus trap tab",
     "expected_title_contains": "keyboard journey"},
    {"query": "search stuck loading network failure",
     "expected_title_contains": "network failure"},
    {"query": "negative quantity validation",
     "expected_title_contains": "input boundaries"},
    {"query": "broken internal link 404",
     "expected_title_contains": "broken internal links"},
    {"query": "exposed api key in javascript",
     "expected_title_contains": "exposed secrets"},
    {"query": "vague click here button label",
     "expected_title_contains": "vague"},
    {"query": "image alt text missing",
     "expected_title_contains": "Non-text Content"},
    {"query": "requirement coverage pass fail not tested prd",
     "expected_title_contains": "requirement coverage"},
    {"query": "عربي اتجاه النص overflow",
     "expected_title_contains": "bidi"},
]


def _corpus() -> list[dict]:
    return [{"title": item["title"], "source": item["source"],
             "namespace": item["namespace"],
             "content": item["content"]} for item in KNOWLEDGE_SEED]


def _vector_scores(query: str, corpus: list[dict]) -> tuple[list[float], str]:
    try:
        from app.rag.embeddings import embed_query, embed_texts

        q_vec = embed_query(query)
        doc_vecs = embed_texts(
            [f"{d['title']} {d['content']}" for d in corpus])
        scores = []
        for vec in doc_vecs:
            dot = sum(a * b for a, b in zip(q_vec, vec))
            norm = (math.sqrt(sum(a * a for a in q_vec))
                    * math.sqrt(sum(b * b for b in vec)) or 1.0)
            scores.append(dot / norm)
        return scores, "fastembed"
    except Exception:
        # TF-IDF cosine proxy, labelled honestly in the output.
        from collections import Counter

        docs = [Counter(tokenize(f"{d['title']} {d['content']}"))
                for d in corpus]
        df: Counter = Counter()
        for doc in docs:
            df.update(doc.keys())
        n = len(docs)

        def vec(counter: Counter) -> dict[str, float]:
            return {t: (1 + math.log(c)) * math.log(1 + n / (1 + df[t]))
                    for t, c in counter.items()}

        q_vec = vec(Counter(tokenize(query)))
        scores = []
        for doc in docs:
            d_vec = vec(doc)
            dot = sum(q_vec[t] * d_vec.get(t, 0.0) for t in q_vec)
            norm = (math.sqrt(sum(v * v for v in q_vec.values()))
                    * math.sqrt(sum(v * v for v in d_vec.values()))
                    or 1.0)
            scores.append(dot / norm)
        return scores, "tfidf_proxy"


def main() -> int:
    corpus = _corpus()
    method = None

    def pool(query: str) -> list[dict]:
        nonlocal method
        scores, method = _vector_scores(query, corpus)
        ranked = sorted(
            ({**doc, "score": round(score, 4)}
             for doc, score in zip(corpus, scores)),
            key=lambda d: d["score"], reverse=True)
        return ranked[:12]

    results = {
        "corpus_chunks": len(corpus),
        "vector_method": None,
        "vector_only": evaluate_retrieval(
            CASES, lambda q: pool(q)[:6], k=3),
        "hybrid_no_rewrite": evaluate_retrieval(
            CASES,
            lambda q: hybrid_rank(q, pool(q), rewrite=False), k=3),
        "hybrid_rewrite_rerank": evaluate_retrieval(
            CASES, lambda q: hybrid_rank(q, pool(q)), k=3),
    }
    results["vector_method"] = method
    print(json.dumps(results, ensure_ascii=False, indent=1))
    Path("rag_eval_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
