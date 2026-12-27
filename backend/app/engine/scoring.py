"""Transparent Health / Clarity scores (Phase 5, formula v1).

Both scores are 0-100, computed ONLY from Verified 2/2 findings
(unverified candidates and vision suggestions never move a score),
and every deducted point is explainable from the returned
breakdown — a score the report cannot decompose is marketing, not
measurement.

Formula
-------
Severity weights: critical 25, high 15, medium 8, low 3, info 0.5.

Routing: functional / rtl / network / performance findings deduct
from Health; ux / accessibility findings deduct from Clarity.

Within one (score, category) group, findings are sorted by weight
descending and each subsequent finding deducts
``weight * 0.6 ** index`` (diminishing returns: the first vague
label matters, the twentieth barely does), and the group total is
capped per category so one broken template cannot zero a site:

  health caps:  functional 60, network 40, performance 40, rtl 30
  clarity caps: ux 50, accessibility 50

Load component (Health only, only when a load test actually ran):
based on the observed breaking point — the highest VU step that
held error rate <=5% before crossing:

  crossed, breaking >=200: 0 | >=100: 5 | >=50: 10 | >=25: 18
           >=10: 25 | <10: 35 | no sustainable step: 40
  not crossed: 0 if tested to >=100 VU, else 5 (resilience beyond
  the tested level is unproven, so a small honesty deduction
  remains instead of pretending a 20-VU test proves 200).

Scores are rounded to integers and clamped to [0, 100]. A clean
site with no verified findings scores 100/100; one critical
functional bug scores Health 75.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from app.engine.schemas import Finding, FindingCategory, Severity

SEVERITY_WEIGHTS: dict[Severity, float] = {
    Severity.CRITICAL: 25.0,
    Severity.HIGH: 15.0,
    Severity.MEDIUM: 8.0,
    Severity.LOW: 3.0,
    Severity.INFO: 0.5,
}

HEALTH_CATEGORIES = frozenset(
    {
        FindingCategory.FUNCTIONAL,
        FindingCategory.RTL,
        FindingCategory.NETWORK,
        FindingCategory.PERFORMANCE,
        FindingCategory.SECURITY,
    }
)
CLARITY_CATEGORIES = frozenset(
    {FindingCategory.UX, FindingCategory.ACCESSIBILITY}
)

CATEGORY_CAPS: dict[FindingCategory, float] = {
    FindingCategory.FUNCTIONAL: 60.0,
    FindingCategory.NETWORK: 40.0,
    FindingCategory.PERFORMANCE: 40.0,
    FindingCategory.RTL: 30.0,
    FindingCategory.UX: 50.0,
    FindingCategory.ACCESSIBILITY: 50.0,
    FindingCategory.SECURITY: 50.0,
}

DIMINISHING_DECAY = 0.6


@dataclass
class ScoreResult:
    health_score: int
    clarity_score: int
    breakdown: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "health_score": self.health_score,
            "clarity_score": self.clarity_score,
            "breakdown": self.breakdown,
        }


def load_deduction(
    breaking_point_vus: int | None,
    *,
    crossed_threshold: bool,
    max_vus_tested: int,
) -> float:
    """Health deduction for an observed load result (see module
    docstring table). Pure and unit-tested."""
    if not crossed_threshold:
        return 0.0 if max_vus_tested >= 100 else 5.0
    if breaking_point_vus is None:
        return 40.0
    if breaking_point_vus >= 200:
        return 0.0
    if breaking_point_vus >= 100:
        return 5.0
    if breaking_point_vus >= 50:
        return 10.0
    if breaking_point_vus >= 25:
        return 18.0
    if breaking_point_vus >= 10:
        return 25.0
    return 35.0


def _category_deduction(findings: list[Finding]) -> float:
    weights = sorted(
        (SEVERITY_WEIGHTS[f.severity] for f in findings), reverse=True
    )
    total = sum(
        weight * (DIMINISHING_DECAY**index)
        for index, weight in enumerate(weights)
    )
    if findings:
        total = min(total, CATEGORY_CAPS.get(
            findings[0].category, 50.0))
    return total


def compute_scores(
    findings: Iterable[Finding],
    *,
    load_result: Any | None = None,
) -> ScoreResult:
    """Compute Health/Clarity from verified findings (+ load).

    ``load_result`` is an ``app.engine.loadtest.LoadResult`` (or any
    object/dict with breaking_point_vus / crossed_threshold / steps);
    pass None when no load test ran — absence of a load test is not
    evidence of resilience and deducts nothing, but the breakdown
    says so explicitly.
    """
    verified = [f for f in findings if f.verified_2_of_2]
    breakdown: dict[str, Any] = {
        "formula": "v1",
        "verified_findings_counted": len(verified),
        "health": {"deductions": {}, "total_deduction": 0.0},
        "clarity": {"deductions": {}, "total_deduction": 0.0},
        "load": None,
    }

    totals = {"health": 0.0, "clarity": 0.0}
    for category in FindingCategory:
        group = [f for f in verified if f.category is category]
        if not group:
            continue
        deduction = _category_deduction(group)
        score_name = "health" if category in HEALTH_CATEGORIES else "clarity"
        breakdown[score_name]["deductions"][category.value] = {
            "findings": len(group),
            "deduction": round(deduction, 2),
            "cap": CATEGORY_CAPS.get(category, 50.0),
        }
        totals[score_name] += deduction

    if load_result is not None:
        breaking, crossed, max_tested = _load_facts(load_result)
        deduction = load_deduction(
            breaking, crossed_threshold=crossed, max_vus_tested=max_tested
        )
        breakdown["load"] = {
            "breaking_point_vus": breaking,
            "crossed_threshold": crossed,
            "max_vus_tested": max_tested,
            "health_deduction": deduction,
        }
        breakdown["health"]["deductions"]["load"] = {
            "findings": 0,
            "deduction": deduction,
            "cap": 40.0,
        }
        totals["health"] += deduction
    else:
        breakdown["load"] = {
            "tested": False,
            "note": "no load test ran; resilience unmeasured, "
            "no deduction taken",
        }

    breakdown["health"]["total_deduction"] = round(totals["health"], 2)
    breakdown["clarity"]["total_deduction"] = round(totals["clarity"], 2)
    return ScoreResult(
        health_score=max(0, min(100, round(100 - totals["health"]))),
        clarity_score=max(0, min(100, round(100 - totals["clarity"]))),
        breakdown=breakdown,
    )


def _load_facts(load_result: Any) -> tuple[int | None, bool, int]:
    if isinstance(load_result, dict):
        steps = load_result.get("steps") or []
        max_tested = max(
            (int(step.get("vus") or 0) for step in steps), default=0
        )
        return (
            load_result.get("breaking_point_vus"),
            bool(load_result.get("crossed_threshold")),
            max_tested,
        )
    steps = getattr(load_result, "steps", []) or []
    max_tested = max((int(getattr(step, "vus", 0)) for step in steps), default=0)
    return (
        getattr(load_result, "breaking_point_vus", None),
        bool(getattr(load_result, "crossed_threshold", False)),
        max_tested,
    )
