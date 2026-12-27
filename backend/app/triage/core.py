"""Finding triage with structured output (2026-12-26).

Every Verified 2/2 finding gets a triage record validated by a
Pydantic schema: severity assessment, root-cause hypothesis, user
impact, fix guidance, confidence. Groq structured output when
configured (validation + one retry on schema failure);
deterministic kind-based triage otherwise — always labelled which.
Triage never changes Verified 2/2 status or scores; disagreement
with engine severity is reported, not silently applied.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"


class TriageRecord(BaseModel):
    finding_title: str = Field(max_length=300)
    severity: Literal["critical", "high", "medium", "low", "info"]
    root_cause_hypothesis: str = Field(min_length=4, max_length=500)
    user_impact: str = Field(min_length=4, max_length=500)
    fix_guidance: str = Field(min_length=4, max_length=800)
    confidence: float = Field(ge=0.0, le=1.0)
    method: Literal["groq_structured_output",
                    "deterministic_fallback"] = "deterministic_fallback"


_KIND_TRIAGE: dict[str, tuple[str, str, str]] = {
    "duplicate_submission": (
        "Submit control stays enabled in flight and the server has "
        "no idempotency guard.",
        "Customers can be charged or ordered twice.",
        "Disable the button in flight; add an idempotency key and a "
        "unique constraint server-side."),
    "negative_quantity": (
        "Quantity is not range-validated on client or server.",
        "Negative totals corrupt orders and pricing trust.",
        "Validate quantity >= 1 on both sides; reject, never clamp "
        "silently."),
    "zero_quantity": (
        "Zero quantity passes validation and prices the cart at $0.",
        "Free orders and broken fulfilment.",
        "Require quantity >= 1 before pricing."),
    "reflected_markup": (
        "User input is rendered with innerHTML instead of text "
        "encoding.",
        "Markup injection can hijack other users' sessions.",
        "Render user input with textContent or a sanitizer; add CSP."),
    "missing_security_headers": (
        "The server/edge sets no security response headers.",
        "Clickjacking and content-sniffing protections are absent.",
        "Set CSP, X-Content-Type-Options, Referrer-Policy and frame "
        "protection at the edge."),
    "cookie_flags": (
        "Session cookie is set without HttpOnly/SameSite flags.",
        "Cookie theft via script and CSRF become easier.",
        "Set HttpOnly, Secure (HTTPS) and SameSite=Lax or Strict."),
    "exposed_secret": (
        "A secret-looking key shipped in public JavaScript.",
        "Anyone can extract and abuse the key.",
        "Move the key server-side, rotate it, and proxy calls."),
    "broken_link": (
        "A same-origin link points at a removed or renamed page.",
        "Customers hit a dead end from your own navigation.",
        "Fix or redirect the URL; keep the sitemap honest."),
    "keyboard_focus_trap": (
        "A control swallows Tab keydowns outside a modal.",
        "Keyboard users cannot leave the control.",
        "Never preventDefault Tab outside a modal; return focus on "
        "modal close."),
    "bidi_number": (
        "Phone/date runs inside RTL text lack bidi isolation.",
        "Numbers render scrambled for Arabic readers.",
        "Wrap phone numbers and dates in dir=ltr spans or <bdi>."),
    "http500_unhandled": (
        "API 500 responses are rethrown without a user-facing error "
        "state.",
        "The UI sticks on loading with no recovery path.",
        "Catch non-OK responses, clear loading, show retry."),
}


def triage_deterministic(finding: dict[str, Any]) -> TriageRecord:
    kind = str((finding.get("evidence") or {}).get("kind") or "")
    cause, impact, fix = _KIND_TRIAGE.get(kind, (
        "See the proof-of-concept steps and evidence on the finding.",
        "Depends on the affected journey; severity reflects the "
        "verified behaviour.",
        str(finding.get("fix_snippet") or
            "Apply the fix guidance attached to the finding.")[:800],
    ))
    severity = str(finding.get("severity") or "medium").lower()
    if severity not in ("critical", "high", "medium", "low", "info"):
        severity = "medium"
    return TriageRecord(
        finding_title=str(finding.get("title") or "")[:300],
        severity=severity,  # type: ignore[arg-type]
        root_cause_hypothesis=cause,
        user_impact=impact,
        fix_guidance=fix,
        confidence=0.6 if kind in _KIND_TRIAGE else 0.4,
        method="deterministic_fallback",
    )


_PROMPT = (
    "Triage this verified website finding. Reply with ONLY JSON: "
    "{\"finding_title\": str, \"severity\": "
    "\"critical|high|medium|low|info\", \"root_cause_hypothesis\": "
    "str, \"user_impact\": str, \"fix_guidance\": str, "
    "\"confidence\": 0..1}. Base it only on the finding given."
)


def triage_finding(
    finding: dict[str, Any],
    *,
    settings: Any = None,
    client: Callable[[dict], Any] | None = None,
) -> TriageRecord:
    api_key = str(getattr(settings, "GROQ_API_KEY", "") or "")
    model = str(getattr(settings, "LLM_MODEL", "") or "")
    if client is None and api_key and model:
        client = _groq_client(api_key)
    if client is None or not model:
        return triage_deterministic(finding)
    payload = {
        "model": model, "temperature": 0, "max_tokens": 800,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": json.dumps({
                "title": finding.get("title"),
                "persona": finding.get("persona"),
                "severity": finding.get("severity"),
                "evidence_kind": (finding.get("evidence") or {}).get("kind"),
                "repro_steps": finding.get("repro_steps"),
            }, ensure_ascii=False)[:4000]},
        ],
    }
    # Validation + one retry: a schema-invalid reply is re-asked
    # once with the validation error, then honest fallback.
    for attempt in range(2):
        try:
            response = client(payload)
            content = _content(response)
            record = TriageRecord.model_validate_json(content)
            record.method = "groq_structured_output"
            record.finding_title = str(
                finding.get("title") or record.finding_title)[:300]
            return record
        except (ValidationError, ValueError) as exc:
            if attempt == 0:
                payload = {**payload, "messages": [
                    *payload["messages"],
                    {"role": "user", "content":
                     f"Invalid against the schema ({type(exc).__name__}). "
                     "Reply again with ONLY valid JSON."},
                ]}
                continue
            logger.warning("triage validation failed twice; fallback")
        except Exception as exc:
            logger.warning("triage via Groq failed: %s",
                           type(exc).__name__)
            break
    return triage_deterministic(finding)


def triage_findings(
    findings: list[dict[str, Any]], *, settings: Any = None,
    client: Callable[[dict], Any] | None = None,
) -> dict[str, Any]:
    records = [triage_finding(f, settings=settings, client=client)
               for f in findings]
    agreement = sum(
        1 for record, finding in zip(records, findings)
        if record.severity == str(finding.get("severity") or "").lower())
    return {
        "type": "triage",
        "records": [r.model_dump(mode="json") for r in records],
        "severity_agreement": {
            "agree": agreement, "total": len(findings),
            "rate": round(agreement / len(findings), 4)
            if findings else None,
        },
        "note": "Triage is advisory; Verified 2/2 status and scores "
                "are unchanged.",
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


def _content(response: Any) -> str:
    if isinstance(response, str):
        return response
    choices = (response or {}).get("choices") or []
    message = (choices[0] or {}).get("message") or {}
    return re.sub(r"^```(?:json)?\s*|\s*```$", "",
                  str(message.get("content") or "").strip())
