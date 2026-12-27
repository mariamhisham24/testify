"""Vision-LLM clutter audit — optional, unverified by design.

A multimodal model looking at a screenshot can suggest "this hero
is crowded, hierarchy is weak, spacing is cramped". Those are
opinions, not reproductions: they can never be Verified 2/2, so
they live in a separate ``unverified_suggestions`` channel, never
become Bug rows, and never move Health/Clarity scores.

Safety/config rules:

- Disabled unless BOTH ``VISION_ENABLED`` is on in settings AND a
  ``GROQ_API_KEY`` is present in server env AND a vision model is
  explicitly configured (``VISION_MODEL``). No key/model/flag =>
  no network call, empty result with the reason. (The Groq key
  previously pasted into a chat must be rotated; only a fresh key
  placed in server env may ever be used here.)
- The key is read from settings at call time and never logged,
  returned, or embedded in errors.
- Screenshot bytes are capped and type-checked by magic bytes;
  the model is asked for strict JSON and the response is parsed
  defensively (fences, prose, oversized lists all handled).
- ``client`` is injectable for tests: a callable taking the
  request payload dict and returning the provider response dict
  (sync or async). Tests never call the real provider.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
MAX_SUGGESTIONS = 10

_PROMPT = (
    "You are a UX auditor. Look at this web page screenshot and list "
    "visual clutter / clarity problems only: crowding, weak visual "
    "hierarchy, cramped spacing, alignment inconsistency, competing "
    "calls to action. Reply with ONLY a JSON array, no prose, each "
    "item: {\"title\": short string, \"detail\": one sentence, "
    "\"severity_hint\": \"low\"|\"medium\"|\"high\"}. "
    "Maximum 10 items. If the page looks clean, reply []."
)


@dataclass(frozen=True)
class VisionSuggestion:
    title: str
    detail: str
    severity_hint: str = "medium"
    # Typed unverified at the data level so no downstream code can
    # mistake a suggestion for a verified finding.
    verified: bool = False
    source: str = "vision_llm_unverified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "detail": self.detail,
            "severity_hint": self.severity_hint,
            "verified": False,
            "source": self.source,
        }


@dataclass
class VisionResult:
    status: str  # disabled | ok | error
    reason: str = ""
    suggestions: list[VisionSuggestion] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "unverified_suggestions": [
                suggestion.to_dict() for suggestion in self.suggestions
            ],
        }


def _setting(settings: Any, name: str, default: Any = "") -> Any:
    if isinstance(settings, dict):
        return settings.get(name, default)
    return getattr(settings, name, default)


def _image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def build_vision_payload(
    image_bytes: bytes, *, model: str
) -> dict[str, Any] | None:
    mime = _image_mime(image_bytes)
    if mime is None or len(image_bytes) > MAX_SCREENSHOT_BYTES:
        return None
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return {
        "model": model,
        "temperature": 0,
        "max_tokens": 1200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{mime};base64,{encoded}"
                        },
                    },
                ],
            }
        ],
    }


def _parse_vision_response(
    response: Any,
) -> list[VisionSuggestion] | None:
    """Parse, distinguishing "clean page" ([]) from garbage (None).

    The distinction matters for honesty in the scan trace: a model
    that replied with prose we cannot parse did NOT say the page is
    clean, and must not be recorded as a successful empty audit.
    """
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(content, str) or not content.strip():
        return None
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    if not text.startswith("["):
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end <= start:
            return None
        text = text[start : end + 1]
    try:
        items = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(items, list):
        return None
    suggestions: list[VisionSuggestion] = []
    for item in items[:MAX_SUGGESTIONS]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:200]
        detail = str(item.get("detail") or "").strip()[:600]
        if not title:
            continue
        severity = str(item.get("severity_hint") or "medium").lower()
        if severity not in ("low", "medium", "high"):
            severity = "medium"
        suggestions.append(
            VisionSuggestion(
                title=title, detail=detail, severity_hint=severity
            )
        )
    return suggestions


def parse_vision_response(response: Any) -> list[VisionSuggestion]:
    """Defensive parse of a chat-completions response dict.

    Accepts a bare JSON array, a fenced code block, or prose with
    an embedded array. Anything unparseable yields [] — a vision
    suggestion is never worth crashing a scan over. (Callers that
    need to tell "clean" from "unparseable" use the status/reason
    on the VisionResult from analyze_screenshot.)
    """
    return _parse_vision_response(response) or []


def _provider_error_reason(exc: Exception) -> str:
    """Plain, secret-free reason for a failed provider call.

    Only the HTTP status / exception type is surfaced — never the
    response body, payload, or key, any of which could echo request
    material back into the scan trace.
    """
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 429:
        return "vision provider quota/rate limit reached (HTTP 429)"
    if status in (401, 403):
        return f"vision provider rejected the server key (HTTP {status})"
    if status == 404:
        return "vision model not found at provider (HTTP 404); check VISION_MODEL"
    if isinstance(status, int) and status >= 500:
        return f"vision provider error (HTTP {status})"
    if isinstance(status, int):
        return f"vision provider call failed (HTTP {status})"
    if "timeout" in type(exc).__name__.lower():
        return "vision provider call timed out"
    return f"vision provider call failed ({type(exc).__name__})"


async def _default_client(
    payload: dict[str, Any], *, api_key: str
) -> dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
        response = await client.post(
            GROQ_CHAT_COMPLETIONS_URL,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
        )
        response.raise_for_status()
        return response.json()


async def analyze_screenshot(
    image_bytes: bytes,
    *,
    settings: Any,
    client: Callable[[dict[str, Any]], Any] | None = None,
) -> VisionResult:
    """Return unverified vision suggestions, or disabled/error.

    ``settings`` is the app Settings object (or a dict in tests).
    Without the enable flag, a fresh env key, and an explicit
    model, this makes no network call at all.
    """
    if not _setting(settings, "VISION_ENABLED", False):
        return VisionResult(
            status="disabled",
            reason="vision audit is not enabled (VISION_ENABLED)",
        )
    api_key = str(_setting(settings, "GROQ_API_KEY", "") or "").strip()
    if not api_key:
        return VisionResult(
            status="disabled",
            reason="no GROQ_API_KEY in server environment",
        )
    model = str(_setting(settings, "VISION_MODEL", "") or "").strip()
    if not model:
        return VisionResult(
            status="disabled",
            reason="no VISION_MODEL configured",
        )
    payload = build_vision_payload(image_bytes, model=model)
    if payload is None:
        return VisionResult(
            status="error",
            reason="screenshot missing, unsupported type, or over "
            f"{MAX_SCREENSHOT_BYTES // (1024 * 1024)}MB cap",
        )
    try:
        if client is not None:
            response = client(payload)
            if asyncio.iscoroutine(response):
                response = await response
        else:
            response = await _default_client(payload, api_key=api_key)
    except Exception as exc:
        # Never include the key or payload in the error surface.
        logger.warning("vision audit call failed: %s", type(exc).__name__)
        return VisionResult(
            status="error", reason=_provider_error_reason(exc)
        )
    suggestions = _parse_vision_response(response)
    if suggestions is None:
        return VisionResult(
            status="error",
            reason="vision provider returned an unparseable response",
        )
    return VisionResult(status="ok", suggestions=suggestions)
