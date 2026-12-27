"""Regression: live report 0200f776 defects (2026-12-27).

1. Evidence printed raw citation_chunk JSON (retrieval method,
   scores, matched terms). Reports must show human evidence +
   citation title/source only, including for old scans whose
   stored evidence still carries the internals.
2. Missing-security-headers finding got h1/viewport guidance
   (Fix Pattern #10) from a confident RAG mismatch. Security
   findings now have deterministic templates and a topic guard.
"""
import asyncio

from app.engine.enrich import enrich_finding, template_key_for
from app.engine.schemas import (
    Finding, FindingCategory, PersonaName, Severity)
from app.engine.security_checks import security_findings
from app.report.exports import _evidence_lines as export_lines
from app.report.pdf import _evidence_lines as pdf_lines

DIRTY_EVIDENCE = {
    "kind": "missing_security_headers",
    "missing_headers": ["Content-Security-Policy"],
    "standard": "OWASP ASVS / secure headers guidance",
    "knowledge_pack": "security-headers-cookies",
    "citation_source": "standard",
    "citation_score": 0.7436,
    "citation_chunk": {
        "title": "Missing H1 and Viewport Meta Fix",
        "source": "Testify Fix Pattern #10",
        "namespace": "fixes",
        "vector_score": 0.5747,
        "keyword_score": 1.0,
        "matched_terms": ["missing"],
        "retrieval": {"method": "hybrid_vector_bm25_rerank",
                      "query_rewritten": True},
    },
}


def test_pdf_evidence_hides_retrieval_internals():
    text = "\n".join(pdf_lines(dict(DIRTY_EVIDENCE)))
    for banned in ("citation_chunk", "vector_score", "keyword_score",
                   "matched_terms", "hybrid_vector_bm25_rerank",
                   "citation_score", "knowledge_pack", "0.7436"):
        assert banned not in text, banned
    assert "cited: Testify Fix Pattern #10" in text
    assert "missing_headers" in text


def test_export_evidence_hides_retrieval_internals():
    text = "\n".join(export_lines({"evidence": dict(DIRTY_EVIDENCE)}))
    for banned in ("citation_chunk", "vector_score", "matched_terms",
                   "hybrid_vector_bm25_rerank", "citation_score"):
        assert banned not in text, banned
    assert "cited" in text


def _headers_finding() -> Finding:
    findings = security_findings(
        page_url="https://example.com/", headers={},
        set_cookies=[], resource_urls=[])
    assert findings and findings[0].evidence["kind"] == \
        "missing_security_headers"
    return findings[0]


def test_security_kinds_route_to_templates():
    assert template_key_for(_headers_finding()) == \
        "missing_security_headers"
    for kind in ("cookie_flags", "mixed_content", "exposed_secret"):
        f = Finding(
            persona=PersonaName.SECURITY_AUDITOR, title="x",
            severity=Severity.MEDIUM,
            category=FindingCategory.SECURITY,
            repro_steps=["open"], evidence={"kind": kind})
        assert template_key_for(f) == kind


def test_headers_finding_rejects_mismatched_rag_hit():
    wrong_hit = {
        "title": "Missing H1 and Viewport Meta Fix",
        "source": "Testify Fix Pattern #10",
        "namespace": "fixes", "score": 0.7436,
        "content": "No h1 heading hurts screen-reader navigation; "
                   "missing meta viewport makes phones render "
                   "desktop layout shrunk to fit.",
        "vector_score": 0.5747, "keyword_score": 1.0,
        "matched_terms": ["missing"],
        "retrieval": {"method": "hybrid_vector_bm25_rerank"},
    }
    enriched = asyncio.run(enrich_finding(
        _headers_finding(), rag_search=lambda q: [wrong_hit]))
    assert "Content-Security-Policy" in enriched.fix_snippet
    assert "h1" not in enriched.fix_snippet.lower()
    assert "viewport" not in enriched.fix_snippet.lower()
    assert "OWASP" in enriched.rag_citation
    assert enriched.evidence["citation_source"] == "template"


def test_headers_finding_accepts_security_rag_hit_cleanly():
    good_hit = {
        "title": "Knowledge pack: security headers, cookies",
        "source": "Testify knowledge pack",
        "namespace": "standards", "score": 0.9,
        "content": "Send Content-Security-Policy, "
                   "X-Content-Type-Options: nosniff and "
                   "Referrer-Policy on HTML responses.",
        "vector_score": 0.8, "keyword_score": 1.0,
        "matched_terms": ["security", "headers"],
        "retrieval": {"method": "hybrid_vector_bm25_rerank"},
    }
    enriched = asyncio.run(enrich_finding(
        _headers_finding(), rag_search=lambda q: [good_hit]))
    assert "security headers" in enriched.rag_citation
    assert "Content-Security-Policy" in enriched.fix_snippet
    chunk = enriched.evidence["citation_chunk"]
    assert set(chunk) == {"title", "source"}
