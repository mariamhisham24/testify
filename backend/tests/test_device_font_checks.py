"""Device-matrix + 200% font-scaling checks (2026-12-26 round).

Pure builders are tested without a browser; the orchestrator path
(discovery pass -> aggregation -> Verified 2/2 replay) is tested
with a fake runner whose evaluate() answers the probe scripts by
marker, the same style as test_engine_orchestrator. The clean
variant is the false-positive control: no sideways scroll at any
matrix width and nothing newly cut off at 200% means zero findings.
"""

import asyncio
import json

from app.engine.aggregate import aggregate_findings
from app.engine.device_checks import (
    DEVICE_KIND,
    FONT_KIND,
    DeviceProbe,
    device_matrix_findings,
    font_scaling_findings,
)
from app.engine.enrich import template_for
from app.engine.guardrails import GuardrailConfig
from app.engine.orchestrator import MAX_VERIFY_FINDINGS, run_scan
from app.engine.schemas import (
    LAPTOP,
    SMALL_PHONE,
    TABLET,
    PersonaName,
    PersonaResult,
    ScanConfig,
    Severity,
)
from app.engine.scoring import compute_scores
from benchmark.ground_truth import match_findings

URL = "http://localhost:3001/"


def _probe(viewport, scroll_width, offenders=()):
    return DeviceProbe(
        viewport=viewport,
        scroll_width=scroll_width,
        client_width=viewport.width,
        offenders=tuple(offenders),
    )


_BANNER = {
    "selector": "#device-promo-banner",
    "text": "Weekend sale",
    "excess_px": 20,
    "box": {"x": 0, "y": 60, "width": 380, "height": 40,
            "right": 380, "bottom": 100},
}


# ---------------------------------------------------------------------------
# Device matrix (pure)
# ---------------------------------------------------------------------------

def test_device_matrix_fires_only_beyond_threshold():
    # 8px of sideways scroll is rounding/scrollbar noise; 9px is not.
    assert device_matrix_findings(
        [_probe(SMALL_PHONE, 368)], page_url=URL) == []
    findings = device_matrix_findings(
        [_probe(SMALL_PHONE, 380, [_BANNER])],
        page_url=URL, audited_widths=[1440, 390])
    assert len(findings) == 1
    finding = findings[0]
    assert finding.persona is PersonaName.UX_AUDITOR
    assert finding.severity is Severity.HIGH  # small-phone width
    assert finding.viewport == "360px"
    assert finding.selector == "#device-promo-banner"
    assert "360px device width" in finding.title
    assert "sideways by 20px" in finding.title
    assert finding.evidence["kind"] == DEVICE_KIND
    assert finding.evidence["sideways_px"] == 20
    assert finding.evidence["audited_widths"] == [390, 1440]


def test_device_matrix_silent_when_audited_viewport_already_breaks():
    # The overflow check already owns this bug; no double report.
    assert device_matrix_findings(
        [_probe(SMALL_PHONE, 480, [_BANNER])],
        page_url=URL, baseline_sideways_px=90) == []


def test_device_matrix_tablet_laptop_severity_and_grouping():
    findings = device_matrix_findings(
        [_probe(SMALL_PHONE, 380, [_BANNER]),
         _probe(TABLET, 820, [_BANNER]),
         _probe(LAPTOP, 1280)],
        page_url=URL)
    assert [f.viewport for f in findings] == ["360px", "768px"]
    assert findings[1].severity is Severity.MEDIUM
    # Same template issue at two widths groups into one candidate,
    # represented by the higher-severity small-phone instance.
    grouped = aggregate_findings(findings)
    assert len(grouped) == 1
    assert grouped[0].viewport == "360px"
    assert grouped[0].evidence["instance_count"] == 2


def test_device_finding_does_not_steal_rtl_overflow_match():
    # Bug 3 matches on "overflow"; the device finding must not
    # contain that word anywhere the benchmark looks.
    finding = device_matrix_findings(
        [_probe(SMALL_PHONE, 380, [_BANNER])], page_url=URL)[0]
    haystack = (finding.title + (finding.selector or "")
                + json.dumps(finding.evidence)).lower()
    assert "overflow" not in haystack
    matches, _unmatched = match_findings([finding])
    by_id = {m.bug.bug_id: m.detected for m in matches}
    assert by_id[24] is True
    assert by_id[3] is False


# ---------------------------------------------------------------------------
# Font scaling (pure)
# ---------------------------------------------------------------------------

def _item(selector, *, client_w=280, scroll_w=280, client_h=44,
          scroll_h=44, text="See the full price list", **extra):
    item = {
        "selector": selector, "text": text,
        "client_width": client_w, "scroll_width": scroll_w,
        "client_height": client_h, "scroll_height": scroll_h,
        "text_overflow": "", "has_title": False,
        "box": {"x": 0, "y": 0, "width": client_w, "height": client_h,
                "right": client_w, "bottom": client_h},
    }
    item.update(extra)
    return item


def test_font_scaling_fires_on_newly_cut_off_label():
    baseline = [_item("#price-list-link")]
    scaled = [_item("#price-list-link", scroll_h=100)]
    findings = font_scaling_findings(baseline, scaled, page_url=URL)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.selector == "#price-list-link"
    assert finding.viewport == "1280px"
    assert finding.evidence["kind"] == FONT_KIND
    assert finding.evidence["examples"][0]["cut_off_px"] == 56
    assert finding.evidence["examples"][0]["axis"] == "vertical"
    assert "200% text size" in finding.title


def test_font_scaling_silent_when_already_cut_off_at_baseline():
    # Already broken at 100%: the truncated-text check owns it.
    item = _item("#promo-strip", client_w=150, scroll_w=560,
                 client_h=36, scroll_h=36, text="Free express shipping")
    assert font_scaling_findings([item], [item], page_url=URL) == []


def test_font_scaling_thresholds_are_conservative():
    # Descender rounding: 6px over a 44px box is not a finding.
    assert font_scaling_findings(
        [], [_item("#a", scroll_h=50)], page_url=URL) == []
    # 12px over 44px clears max(8, 25% of 44 = 11).
    assert len(font_scaling_findings(
        [], [_item("#a", scroll_h=56)], page_url=URL)) == 1
    # Horizontal needs > max(16, 15% of width).
    assert font_scaling_findings(
        [], [_item("#a", scroll_w=300)], page_url=URL) == []
    assert len(font_scaling_findings(
        [], [_item("#a", scroll_w=340)], page_url=URL)) == 1
    # Ellipsis with a title is a design choice; without, a large
    # loss counts.
    assert font_scaling_findings([], [_item(
        "#a", scroll_w=560, text_overflow="ellipsis",
        has_title=True)], page_url=URL) == []
    assert len(font_scaling_findings([], [_item(
        "#a", scroll_w=560, text_overflow="ellipsis")],
        page_url=URL)) == 1
    # Visually-hidden helpers are never judged.
    assert font_scaling_findings([], [_item(
        "#sr", client_w=1, scroll_w=200, client_h=1, scroll_h=200)],
        page_url=URL) == []


def test_font_finding_does_not_steal_truncated_match():
    finding = font_scaling_findings(
        [], [_item("#price-list-link", scroll_h=100)], page_url=URL)[0]
    haystack = (finding.title + (finding.selector or "")
                + json.dumps(finding.evidence)).lower()
    assert "truncated" not in haystack
    assert "clipped" not in haystack
    matches, _unmatched = match_findings([finding])
    by_id = {m.bug.bug_id: m.detected for m in matches}
    assert by_id[25] is True
    assert by_id[14] is False


def test_new_kinds_have_fix_templates_and_score_in_clarity():
    device = device_matrix_findings(
        [_probe(SMALL_PHONE, 380, [_BANNER])], page_url=URL)[0]
    font = font_scaling_findings(
        [], [_item("#price-list-link", scroll_h=100)], page_url=URL)[0]
    assert "1.4.10" in template_for(device).citation
    assert "1.4.4" in template_for(font).citation
    verified = [f.model_copy(update={"verified_2_of_2": True})
                for f in (device, font)]
    scores = compute_scores(verified)
    assert scores.health_score == 100  # clarity findings only
    assert scores.clarity_score < 100


def test_verification_cap_covers_new_candidate_groups():
    # 24 seeded + 2 genuine groups already sat at the old cap of 25;
    # the two new groups must not push low-severity bugs out.
    assert MAX_VERIFY_FINDINGS >= 28


# ---------------------------------------------------------------------------
# Orchestrator integration with a fake runner (no Chromium)
# ---------------------------------------------------------------------------

class _FakePage:
    def __init__(self, viewport, broken):
        self.viewport = viewport
        self.broken = broken
        self.url = "about:blank"
        self.scaled = False

    async def evaluate(self, script):
        if "testify-device-probe" in script:
            if self.broken and self.viewport.width == 360:
                return {"scroll_width": 380, "client_width": 360,
                        "offenders": [_BANNER]}
            return {"scroll_width": self.viewport.width,
                    "client_width": self.viewport.width,
                    "offenders": []}
        if "testify-font-scale" in script:
            self.scaled = True
            return 32.0
        if "testify-font-probe" in script:
            items = []
            if self.broken and self.scaled:
                items = [_item("#price-list-link", scroll_h=100)]
            return {"root_font_size_px": 32.0 if self.scaled else 16.0,
                    "items": items}
        # DOM snapshot script.
        return {
            "url": self.url, "title": "Shop", "lang": "en",
            "dir": "ltr",
            "viewport_width": self.viewport.width,
            "viewport_height": self.viewport.height,
            "scroll_width": self.viewport.width,
            "client_width": self.viewport.width,
            "body_text_sample": "Developer Gear Store " * 20,
            "h1_count": 1, "has_meta_viewport": True,
            "elements": [], "fields": [], "images": [],
            "text_samples": [],
        }

    async def wait_for_timeout(self, _ms):
        return None


class _FakeHandle:
    def __init__(self, viewport, broken):
        self.page = _FakePage(viewport, broken)
        self.viewport = viewport
        self.requests = []
        self.console = []
        self.dialogs_seen = 0

    async def goto(self, url, wait_until="domcontentloaded"):
        self.page.url = url
        return None

    async def screenshot(self, _name):
        return None

    async def close(self):
        return None


class _FakeRunner:
    def __init__(self, broken):
        self.broken = broken
        self.request_count = 3

    async def new_page(self, viewport):
        return _FakeHandle(viewport, self.broken)

    async def close(self):
        return None


async def _no_personas(name, _ctx):
    return PersonaResult(persona=name, findings=[])


def _run_fake_scan(broken):
    config = ScanConfig(
        target_url=URL, max_pages=1,
        personas=[PersonaName.UX_AUDITOR])
    return asyncio.run(run_scan(
        config,
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        runner_factory=lambda c, p, root: _FakeRunner(broken),
        persona_runner=_no_personas,
        resolver=lambda hostname, port: ["127.0.0.1"],
    ))


def test_orchestrator_verifies_device_and_font_findings_2_of_2():
    outcome = _run_fake_scan(broken=True)
    kinds = sorted(
        f.evidence.get("kind") for f in outcome.verified_findings)
    assert kinds == [DEVICE_KIND, FONT_KIND]
    assert all(f.verified_2_of_2 for f in outcome.verified_findings)
    matches, unmatched = match_findings(outcome.verified_findings)
    by_id = {m.bug.bug_id: m.detected for m in matches}
    assert by_id[24] is True and by_id[25] is True
    assert unmatched == []


def test_orchestrator_clean_page_stays_zero_findings():
    outcome = _run_fake_scan(broken=False)
    assert outcome.verified_findings == []
    assert outcome.candidates_found == 0
