"""Site memory: regression comparison between scans (2026-12-26).

Testify remembers what it
verified on this target last time and reports what is new, what
got fixed, and what is still broken. Signature = persona +
normalized title (instance counts stripped).
"""

from __future__ import annotations

import re
from typing import Any, Iterable


def finding_signature(persona: str, title: str) -> str:
    normalized = re.sub(r"—\s*\d+\s+instances?.*$", "", title or "")
    normalized = re.sub(r"\d+", "#", normalized.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return f"{persona}|{normalized}"


def compare_scans(
    current: Iterable[dict[str, Any]],
    previous: Iterable[dict[str, Any]],
    *,
    previous_scan_id: str | None = None,
    previous_completed_at: str | None = None,
) -> dict[str, Any]:
    cur = {finding_signature(str(f.get("persona") or ""),
                             str(f.get("title") or "")): f
           for f in current}
    prev = {finding_signature(str(f.get("persona") or ""),
                              str(f.get("title") or "")): f
            for f in previous}
    def titles(signatures: Iterable[str], source: dict) -> list[str]:
        return [str(source[s].get("title") or "") for s in signatures]
    new = sorted(set(cur) - set(prev))
    fixed = sorted(set(prev) - set(cur))
    still = sorted(set(cur) & set(prev))
    return {
        "previous_scan_id": previous_scan_id,
        "previous_completed_at": previous_completed_at,
        "new": titles(new, cur),
        "fixed": titles(fixed, prev),
        "still_broken": titles(still, cur),
        "counts": {"new": len(new), "fixed": len(fixed),
                   "still_broken": len(still)},
    }
