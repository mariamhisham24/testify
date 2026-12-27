"""Requirement coverage — the RAG/LLM core slice (2026-12-26).

Citations alone are not enough. Here the PRD supplied for this
scan's target (paste/upload text at scan creation, or a document
saved for that exact hostname — never one global document reused
across sites) becomes the test plan:

1. Acceptance criteria are extracted from the PRD with structured
   output (Pydantic schema; Groq when configured, deterministic
   bullet/keyword extractor otherwise — always labelled which).
2. Each criterion is mapped to the checks Testify actually
   executes (persona + finding kinds). A criterion is:
   - ``fail`` only when a Verified 2/2 finding matches it,
   - ``pass`` only when its mapped check demonstrably ran on an
     audited page and produced no matching verified finding,
   - ``not_tested`` otherwise. Absence of evidence is never a pass.
3. The report carries per-criterion status + evidence, so a
   customer can see which of *their* requirements were proven,
   broken, or never exercised — the thing a one-off agent run
   does not give them.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Iterable, Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

MAX_CRITERIA = 30
GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"


class Criterion(BaseModel):
    id: str = Field(max_length=16)
    text: str = Field(min_length=4, max_length=400)
    kind: Literal["functional", "ux", "accessibility", "performance",
                  "security", "other"] = "functional"
    source_quote: str = Field(default="", max_length=400)


class CriterionList(BaseModel):
    criteria: list[Criterion] = Field(default_factory=list,
                                      max_length=MAX_CRITERIA)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

_CRITERION_HINT = re.compile(
    r"\b(must|should|shall|required|requirement|acceptance|never|always|"
    r"يجب|لازم|ينبغي|مطلوب)\b", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")

_KIND_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("security", ("xss", "injection", "password", "auth", "permission",
                  "security", "أمان", "كلمة المرور")),
    ("performance", ("load", "concurrent", "response time", "fast",
                     "performance", "أداء", "سرعة")),
    ("accessibility", ("contrast", "screen reader", "keyboard", "wcag",
                       "accessib", "إتاحة")),
    ("ux", ("rtl", "arabic", "mobile", "layout", "overflow", "عربي",
            "موبايل")),
)


def _classify_kind(text: str) -> str:
    low = text.lower()
    for kind, words in _KIND_KEYWORDS:
        if any(w in low for w in words):
            return kind
    return "functional"


def extract_criteria_deterministic(text: str) -> list[Criterion]:
    """Bullet/keyword extractor. Honest fallback, not an LLM."""
    criteria: list[Criterion] = []
    seen: set[str] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if len(line) < 8 or line.startswith("#"):
            continue
        bullet = _BULLET.match(line)
        candidate = bullet.group(1).strip() if bullet else line
        if not bullet and not _CRITERION_HINT.search(candidate):
            continue
        if len(candidate) < 8:
            continue
        key = re.sub(r"\W+", " ", candidate.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        criteria.append(Criterion(
            id=f"REQ-{len(criteria) + 1}",
            text=candidate[:400],
            kind=_classify_kind(candidate),  # type: ignore[arg-type]
            source_quote=candidate[:400],
        ))
        if len(criteria) >= MAX_CRITERIA:
            break
    return criteria


_EXTRACTION_PROMPT = (
    "Extract acceptance criteria from this product document. Reply "
    "with ONLY JSON: {\"criteria\": [{\"id\": \"REQ-1\", \"text\": "
    "\"one testable requirement\", \"kind\": \"functional|ux|"
    "accessibility|performance|security|other\", \"source_quote\": "
    "\"exact short quote from the document\"}]}. Maximum 30. Only "
    "requirements the document actually states; never invent."
)


def extract_criteria(
    text: str,
    *,
    settings: Any = None,
    client: Callable[[dict], Any] | None = None,
) -> tuple[list[Criterion], dict[str, Any]]:
    """(criteria, meta) — meta labels the extraction method honestly."""
    api_key = str(getattr(settings, "GROQ_API_KEY", "") or "")
    model = str(getattr(settings, "LLM_MODEL", "") or "")
    if client is None and api_key and model:
        client = _groq_client(api_key)
    if client is not None and model:
        try:
            payload = {
                "model": model,
                "temperature": 0,
                "max_tokens": 2500,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": _EXTRACTION_PROMPT},
                    {"role": "user", "content": (text or "")[:24000]},
                ],
            }
            response = client(payload)
            content = _response_content(response)
            parsed = CriterionList.model_validate_json(content)
            criteria = parsed.criteria[:MAX_CRITERIA]
            for i, criterion in enumerate(criteria, 1):
                criterion.id = f"REQ-{i}"
            if criteria:
                return criteria, {"method": "groq_structured_output",
                                  "model": model}
            raise ValueError("model returned no criteria")
        except Exception as exc:
            logger.warning("criteria extraction via Groq failed: %s",
                           type(exc).__name__)
            return extract_criteria_deterministic(text), {
                "method": "deterministic_fallback",
                "reason": f"groq extraction failed ({type(exc).__name__})",
            }
    # Presence only, never values: say exactly which half of the
    # configuration is missing so the operator can fix the env file.
    missing = [name for name, present in (
        ("LLM_MODEL", bool(model)), ("GROQ_API_KEY", bool(api_key)))
        if not present]
    return extract_criteria_deterministic(text), {
        "method": "deterministic_fallback",
        "reason": ("not configured: " + ", ".join(missing)
                   + " missing from server env (.env.local)"),
        "llm_model_configured": bool(model),
        "groq_key_configured": bool(api_key),
    }


def _groq_client(api_key: str) -> Callable[[dict], Any]:
    def call(payload: dict) -> Any:
        import httpx

        resp = httpx.post(
            GROQ_CHAT_COMPLETIONS_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload, timeout=45.0)
        resp.raise_for_status()
        return resp.json()

    return call


def _response_content(response: Any) -> str:
    if isinstance(response, str):
        return response
    choices = (response or {}).get("choices") or []
    message = (choices[0] or {}).get("message") or {}
    content = message.get("content") or ""
    # Tolerate code fences around the JSON object.
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
    return content


# ---------------------------------------------------------------------------
# Mapping criteria -> executed checks
# ---------------------------------------------------------------------------

# (criterion keywords, check label, personas that execute it,
#  finding title/kind keywords that prove failure)
_CHECK_RULES: tuple[tuple[tuple[str, ...], str, tuple[str, ...],
                          tuple[str, ...]], ...] = (
    (("duplicate order", "double submit", "double-submit", "twice",
      "duplicate submission", "طلب مكرر", "مرتين"),
     "double-submit probe", ("double_clicker",),
     ("duplicate submission", "duplicate order")),
    (("negative", "zero quantity", "quantity", "الكمية", "سالب"),
     "quantity boundary fuzzing", ("input_fuzzer",),
     ("negative quantity", "zero quantity", "negative values")),
    (("coupon", "dead button", "button must respond", "كوبون"),
     "dead-control click probe", ("double_clicker",),
     ("dead control",)),
    (("overflow", "rtl", "arabic layout", "horizontal scroll",
      "اتجاه", "عربي"),
     "RTL/overflow audit", ("rtl_breaker", "ux_auditor"),
     ("overflow", "bidi isolation", "without dir")),
    (("alt text", "image alt", "نص بديل"),
     "image alt-text audit", ("ux_auditor",),
     ("alt attribute",)),
    (("contrast", "wcag", "accessib", "تباين"),
     "contrast/accessibility audit", ("ux_auditor",),
     ("contrast", "accessible label", "alt attribute",
      "heading order", "tap target")),
    (("offline", "network", "connection", "api error", "500",
      "انقطع", "شبكة"),
     "network-failure probes", ("flaky_network",),
     ("stuck in loading", "unhandled error when network",
      "http 500")),
    (("broken link", "404", "links must work", "رابط"),
     "internal-link discovery", ("ux_auditor",),
     ("broken internal link",)),
    (("xss", "injection", "escape", "sanitize", "حقن"),
     "reflected-markup probe", ("input_fuzzer",),
     ("reflected as raw html",)),
    (("keyboard", "focus", "tab", "لوحة المفاتيح"),
     "keyboard journey", ("impatient_nav",),
     ("focus trap",)),
    (("back button", "navigation", "refresh", "reload", "تنقل"),
     "rapid navigation probe", ("impatient_nav", "double_clicker"),
     ("corrupted state", "blank screen", "enter key")),
    # Failure evidence must prove the TOTAL is wrong/missing.
    # "Corrupted state" (rapid-nav cart corruption) is a different
    # requirement; attaching it here failed REQ-2 ("checkout total
    # must show") on a scan where the total was never judged wrong.
    (("checkout total", "order total", "total must show",
      "الإجمالي", "المجموع"),
     "checkout page audit",
     ("impatient_nav", "ux_auditor", "input_fuzzer"),
     ("negative total", "zero quantity", "missing checkout total",
      "checkout total", "order total is missing", "no order total")),
    (("security header", "cookie flag", "httponly", "exposed key",
      "exposed secret", "هيدرز الأمان", "كوكيز"),
     "passive security audit", ("security_auditor",),
     ("missing security headers", "cookie", "exposed secret",
      "mixed content")),
    (("load", "concurrent", "breaking point", "ضغط"),
     "load test", (), ("breaking point", "load test",
                        "concurrent users")),
)


def _finding_text(finding: dict[str, Any]) -> str:
    evidence = finding.get("evidence") or {}
    return " ".join([
        str(finding.get("title") or ""),
        str(evidence.get("kind") or ""),
        str(finding.get("persona") or ""),
    ]).lower()


def evaluate_coverage(
    criteria: Iterable[Criterion],
    *,
    verified_findings: Iterable[dict[str, Any]],
    persona_outcomes: Iterable[dict[str, Any]],
    pages_visited: Iterable[str],
    load_ran: bool = False,
    extraction_meta: dict[str, Any] | None = None,
    prd: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Per-criterion pass/fail/not_tested from executed evidence only."""
    findings = list(verified_findings)
    outcomes = {str(o.get("persona")): o for o in persona_outcomes}
    pages = list(pages_visited)
    entries: list[dict[str, Any]] = []

    for criterion in criteria:
        text_low = criterion.text.lower()
        rule = next(
            (r for r in _CHECK_RULES
             if any(k in text_low for k in r[0])), None)
        entry: dict[str, Any] = {
            "id": criterion.id,
            "text": criterion.text,
            "kind": criterion.kind,
            "source_quote": criterion.source_quote,
            "status": "not_tested",
            "check": None,
            "evidence": "No executed check maps to this criterion yet.",
        }
        if rule is None:
            entries.append(entry)
            continue
        _keywords, check_label, personas, finding_keywords = rule
        entry["check"] = check_label
        # A finding only fails a criterion when it is the mapped
        # check's own evidence: keyword match AND (when the rule
        # names personas) produced by one of those personas. An
        # unrelated persona's finding must never be attached.
        matched = [
            f for f in findings
            if any(k in _finding_text(f) for k in finding_keywords)
            and (not personas
                 or str(f.get("persona") or "") in personas)
        ]
        if matched:
            entry["status"] = "fail"
            entry["evidence"] = (
                "Verified 2/2 finding: "
                + str(matched[0].get("title") or "")[:200])
            entry["finding_title"] = str(matched[0].get("title") or "")
            entries.append(entry)
            continue
        if check_label == "load test":
            if load_ran:
                entry["status"] = "pass"
                entry["evidence"] = (
                    "Load test ran; no breaking-point finding verified.")
            else:
                entry["evidence"] = (
                    "Load test did not run in this scan "
                    "(verified domain / demo only).")
            entries.append(entry)
            continue
        # Static auditors have no persona-result row; audited pages
        # are their execution evidence.
        ran = [p for p in personas
               if p in outcomes
               or (p in ("ux_auditor", "security_auditor") and pages)]
        # A persona outcome row exists for every selected persona;
        # "ran" additionally requires audited pages behind it.
        if ran and pages:
            entry["status"] = "pass"
            entry["evidence"] = (
                f"{check_label} executed by {', '.join(ran)} on "
                f"{len(pages)} audited page(s); no matching verified "
                "finding.")
        else:
            entry["evidence"] = (
                f"{check_label} did not execute (persona not selected "
                "or no page audited).")
        entries.append(entry)

    counts = {"pass": 0, "fail": 0, "not_tested": 0}
    for entry in entries:
        counts[entry["status"]] += 1
    return {
        "type": "requirement_coverage",
        "extraction": extraction_meta or {"method": "deterministic_fallback"},
        # Which document judged this site (metadata only, never
        # the full text): title, target hostname, size, and
        # whether it came with this scan or was saved for the
        # domain. Each criterion keeps its source_quote.
        "prd": (
            {
                "title": (str(prd.get("title"))[:255]
                          if prd.get("title") else None),
                "hostname": (str(prd.get("hostname"))[:255]
                             if prd.get("hostname") else None),
                "chars": prd.get("chars"),
                "source": prd.get("source")
                if prd.get("source") in ("per_scan", "saved_for_domain")
                else None,
            }
            if isinstance(prd, dict)
            else None
        ),
        "criteria": entries,
        "counts": counts,
        "total": len(entries),
    }
