"""Precision fixes from the example-store.test real-scan PDF.

Evidence shape: 4 pages, 20 findings, all ux_auditor, personas
silent, Health 100 / Clarity 61, 21-page PDF. 6 findings were
header-nav + footer labels (الأسعار / المميزات / كيف تعمل) flagged
as duplicate CTAs; 13 were repeated low-contrast instances.

The example-store simulation at the bottom is a fixture shaped like that
scan (13 contrast instances assumed one colour pair, 6 nav/footer
duplicates, 1 other) — a simulation, not a rescan.
"""

import asyncio

from app.engine.aggregate import (
    aggregate_findings,
    build_persona_outcomes,
    build_summary_verdict,
    finalize_group_titles,
    summarize_findings,
)
from app.engine.coverage import PageCoverageFacts, compute_coverage
from app.engine.dom import (
    BoundingBox,
    InteractiveElement,
    PageSnapshot,
    analyze_snapshot,
    duplicate_cta_groups,
)
from app.engine.enrich import enrich_finding
from app.engine.orchestrator import run_scan, static_findings_from_snapshot
from app.engine.guardrails import GuardrailConfig
from app.engine.schemas import (
    DESKTOP,
    Finding,
    FindingCategory,
    PersonaName,
    PersonaResult,
    ScanConfig,
    Severity,
)
from app.report.pdf import _p, _shape_run_fallback, generate_report_pdf, shape_arabic


def el(selector, name, *, tag="a", region="", display="inline", y=0,
       href="/pricing", type_=""):
    return InteractiveElement(
        tag=tag, selector=selector, name=name, text=name, href=href,
        type=type_, display=display, region=region,
        box=BoundingBox(x=0, y=y, width=100, height=36,
                         right=100, bottom=y + 36),
    )


# -- 1. duplicate CTA false positives -------------------------------------

def test_header_nav_plus_footer_labels_not_flagged():
    elements = []
    for label in ("الأسعار", "المميزات", "كيف تعمل"):
        elements.append(el(f"header-{label}", label, region="header", y=10))
        # Footer link lists are commonly display:block — still nav.
        elements.append(el(f"footer-{label}", label, region="footer",
                           display="block", y=2400))
    assert duplicate_cta_groups(elements, viewport_height=900) == []


def test_header_button_plus_footer_button_not_flagged():
    elements = (
        el("#h", "Sign Up", tag="button", region="header", y=10,
           href="", type_="button"),
        el("#f", "Sign Up", tag="button", region="footer", y=300,
           href="", type_="button"),
    )
    assert duplicate_cta_groups(elements, viewport_height=900) == []


def test_same_view_duplicate_cta_still_flagged_benchmark_shape():
    # Broken Store seeded bug: #signup-cta-1 header + #signup-cta-2 hero.
    elements = (
        el("#signup-cta-1", "Sign Up", tag="button", region="header",
           y=10, href="", type_="button"),
        el("#signup-cta-2", "Sign Up", tag="button", region="main",
           y=320, href="", type_="button"),
    )
    groups = duplicate_cta_groups(elements, viewport_height=900)
    assert [label for label, _ in groups] == ["sign up"]
    assert len(groups[0][1]) == 2


def test_plain_navigation_links_excluded_button_styled_anchor_counts():
    plain = (
        el("#a", "Pricing", region="main", y=100),
        el("#b", "Pricing", region="main", y=200),
    )
    assert duplicate_cta_groups(plain, viewport_height=900) == []
    styled = (
        el("#a", "Get started", region="main", display="inline-flex",
           y=100, href="/signup"),
        el("#b", "Get started", region="main", display="inline-flex",
           y=300, href="/signup"),
    )
    assert [label for label, _ in
            duplicate_cta_groups(styled, viewport_height=900)] == ["get started"]


def test_ctas_a_viewport_apart_do_not_compete():
    elements = (
        el("#top", "Buy now", tag="button", region="main", y=100,
           href="", type_="button"),
        el("#bottom", "Buy now", tag="button", region="main", y=2400,
           href="", type_="button"),
    )
    assert duplicate_cta_groups(elements, viewport_height=900) == []


def test_duplicate_cta_severity_is_low():
    snapshot = PageSnapshot.from_dict({
        "url": "https://example.com/", "title": "Shop", "lang": "en",
        "dir": "ltr", "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": "Shop " * 30, "h1_count": 1,
        "has_meta_viewport": True,
        "elements": [
            {"tag": "button", "selector": "#s1", "name": "Sign Up",
             "text": "Sign Up", "type": "button", "region": "header",
             "box": {"x": 0, "y": 10, "width": 90, "height": 36,
                     "right": 90, "bottom": 46}},
            {"tag": "button", "selector": "#s2", "name": "Sign Up",
             "text": "Sign Up", "type": "button", "region": "main",
             "box": {"x": 0, "y": 300, "width": 90, "height": 36,
                     "right": 90, "bottom": 336}},
        ],
        "fields": [], "images": [], "text_samples": [],
    })
    findings = static_findings_from_snapshot(
        snapshot, page_url="https://example.com/", viewport=DESKTOP)
    dup = [f for f in findings if f.evidence.get("kind") == "duplicate_cta"]
    assert len(dup) == 1 and dup[0].severity is Severity.LOW


# -- 2. aggregation --------------------------------------------------------

def contrast_finding(i, page, *, color="rgb(150, 150, 150)",
                     background="rgb(255, 255, 255)", ratio=2.96):
    return Finding(
        persona=PersonaName.UX_AUDITOR,
        title=f"Text contrast {ratio:.2f}:1 below WCAG 4.5:1 minimum",
        severity=Severity.MEDIUM, category=FindingCategory.ACCESSIBILITY,
        page_url=page, selector=f"#t{i}",
        repro_steps=[f"Open {page}", "Observe contrast"],
        evidence={"kind": "low_contrast", "color": color,
                  "background": background, "ratio": ratio,
                  "required": 4.5, "page_url": page,
                  "text_snippet": f"copy {i}"},
    )


def test_contrast_aggregation_13_instances_one_group():
    pages = ["https://example-store.test/", "https://example-store.test/about",
             "https://example-store.test/login", "https://example-store.test/guide"]
    findings = [contrast_finding(i, pages[i % 4]) for i in range(13)]
    grouped = aggregate_findings(findings)
    assert len(grouped) == 1
    assert grouped[0].evidence["instance_count"] == 13
    assert grouped[0].evidence["page_count"] == 4
    assert len(grouped[0].evidence["instances"]) == 12  # capped
    assert grouped[0].evidence["instances_truncated"] == 1
    # Title unchanged pre-verification (signature stability)…
    assert "instances on" not in grouped[0].title
    # …and finalized after verification.
    final = finalize_group_titles(grouped)
    assert final[0].title.endswith("13 instances on 4 page(s)")


def test_contrast_distinct_pairs_stay_separate():
    findings = [contrast_finding(1, "https://e.com/"),
                contrast_finding(2, "https://e.com/", ratio=1.42,
                                 color="rgb(201, 205, 212)",
                                 background="rgb(229, 231, 235)")]
    assert len(aggregate_findings(findings)) == 2


def test_repeated_identical_across_pages_grouped_functional_not_merged():
    alt = [
        Finding(persona=PersonaName.UX_AUDITOR,
                title="Image without alt attribute",
                severity=Severity.MEDIUM,
                category=FindingCategory.ACCESSIBILITY,
                page_url=f"https://e.com/{i}", selector=f"img.{i}",
                repro_steps=["Open", "Observe"],
                evidence={"kind": "missing_alt",
                          "page_url": f"https://e.com/{i}"})
        for i in range(4)
    ]
    dead = [
        Finding(persona=PersonaName.DOUBLE_CLICKER,
                title=f"Dead control: 'Btn {i}' does nothing when clicked",
                severity=Severity.MEDIUM, category=FindingCategory.UX,
                page_url="https://e.com/", selector=f"#btn-{i}",
                repro_steps=["Open", "Click"],
                evidence={"kind": "dead_control"})
        for i in range(2)
    ]
    grouped = aggregate_findings([*alt, *dead])
    assert len(grouped) == 3  # 1 alt group + 2 distinct dead controls
    assert grouped[0].evidence["instance_count"] == 4
    assert grouped[0].evidence["page_count"] == 4


# -- 3. verdict honesty + coverage -----------------------------------------

def test_verdict_grouping_counts_and_health_scope():
    grouped = aggregate_findings(
        [contrast_finding(i, "https://e.com/") for i in range(13)]
        + [Finding(persona=PersonaName.DOUBLE_CLICKER,
                   title="Double-click created duplicate submissions",
                   severity=Severity.CRITICAL,
                   category=FindingCategory.FUNCTIONAL,
                   page_url="https://e.com/checkout", selector="#order",
                   repro_steps=["Open", "Double-click"], evidence={})]
    )
    counts = summarize_findings(grouped)
    assert counts == {"groups": 2, "instances": 14,
                      "functional_groups": 1, "functional_instances": 1,
                      "ux_groups": 1, "ux_instances": 13}
    verdict = build_summary_verdict(
        grouped, pages_visited=4, discarded=0,
        health_score=100, clarity_score=61)
    assert "2 verified issue group(s) (14 instance(s))" in verdict
    assert "1 functional bug group(s) (1 instance(s))" in verdict
    assert "1 UX/accessibility issue group(s) (13 instance(s))" in verdict
    assert "Health reflects functional checks on audited pages only" in verdict
    assert "verified bug(s) across" not in verdict


def _audited(url, elements=40):
    return PageCoverageFacts(url=url, audited=True,
                             elements_seen=elements, final_url=url)


def test_coverage_discovery_capped_is_limited_not_full():
    pages = [_audited("https://example-store.test/"),
             _audited("https://example-store.test/about"),
             _audited("https://example-store.test/login"),
             _audited("https://example-store.test/guide")]
    capped = compute_coverage(pages, discovery_capped=True, queued_pages=7)
    assert capped["level"] == "limited"
    assert capped["blocked_reason"] == "discovery_capped"
    assert capped["discovery_capped"] is True
    assert capped["queued_pages"] == 7
    # Same pages, nothing queued: a login page alone is not a wall.
    full = compute_coverage(pages)
    assert full["level"] == "full" and full["blocked_reason"] is None


# -- 4. persona zero-result outcomes ----------------------------------------

def test_persona_outcome_present_for_zero_result():
    results = [
        PersonaResult(persona=PersonaName.UX_AUDITOR),
        PersonaResult(
            persona=PersonaName.DOUBLE_CLICKER,
            debug=[{"event": "double_click_candidates", "candidates": []},
                   {"event": "dead_probe_candidates", "candidate_count": 0}]),
        PersonaResult(persona=PersonaName.RTL_BREAKER),
        PersonaResult(
            persona=PersonaName.FLAKY_NETWORK,
            debug=[{"event": "flaky_selection", "search_control": None}]),
        PersonaResult(
            persona=PersonaName.INPUT_FUZZER,
            errors=["note: no fuzzable fields found on the target page"]),
        PersonaResult(persona=PersonaName.IMPATIENT_NAV),
    ]
    assigned = {
        name.value: [{"url": "https://example-store.test/",
                      "has_form": False, "has_submit": False,
                      "has_search": False}]
        for name in PersonaName
    }
    outcomes = build_persona_outcomes(
        results, assigned_pages=assigned, verified_findings=[],
        coverage={"level": "limited", "blocked_reason": "discovery_capped"})
    assert [o["persona"] for o in outcomes] == [n.value for n in PersonaName] or \
        len(outcomes) == 6
    by_persona = {o["persona"]: o for o in outcomes}
    for outcome in outcomes:
        assert outcome["ran"] is True
        assert outcome["status"] == "no_findings"
        assert outcome["pages_count"] == 1
        assert outcome["verified_findings"] == 0
        assert outcome["reason"]  # silence explains itself
    assert "No submit controls" in by_persona["double_clicker"]["reason"]
    assert "No fuzzable fields" in by_persona["input_fuzzer"]["reason"]
    assert "No search control" in by_persona["flaky_network"]["reason"]
    assert "discovery_capped" in by_persona["rtl_breaker"]["reason"]


def test_persona_outcome_skipped_gate_cap():
    results = [PersonaResult(
        persona=PersonaName.DOUBLE_CLICKER,
        errors=["skipped: entry gate could not be passed and fewer "
                "than 2 distinct pages could be audited; static "
                "audit only"])]
    outcomes = build_persona_outcomes(
        results, coverage={"level": "limited",
                           "blocked_reason": "entry_gate"})
    assert outcomes[0]["ran"] is False
    assert outcomes[0]["status"] == "skipped"
    assert "Entry gate" in outcomes[0]["reason"]


# -- 5/6. Arabic shaping + fix snippet relevance ----------------------------

def test_arabic_shaping_fallback_matches_presentation_forms():
    # الأسعار shaped+visual order (same output as arabic-reshaper+bidi).
    assert [hex(ord(c)) for c in _shape_run_fallback("الأسعار")] == [
        "0xfead", "0xfe8e", "0xfecc", "0xfeb3", "0xfef7", "0xfe8d"]
    shaped = shape_arabic("Duplicate CTA 'الأسعار' appears 2 times")
    assert "الأسعار" not in shaped  # shaped, not logical-order raw
    assert "ﺭ" in shaped
    # _p (title/evidence flow) carries the shaped run.
    assert "ﺭ" in _p("Duplicate CTA 'الأسعار' appears 2 times")


def test_duplicate_cta_fix_snippet_uses_actual_label():
    finding = Finding(
        persona=PersonaName.UX_AUDITOR,
        title="Duplicate CTA 'الاسعار' appears 2 times",
        severity=Severity.LOW, category=FindingCategory.UX,
        page_url="https://example-store.test/", selector="header a",
        repro_steps=["Open", "Observe"],
        evidence={"kind": "duplicate_cta", "label": "الاسعار"},
        verified_2_of_2=True,
    )
    enriched = asyncio.run(enrich_finding(finding))
    assert "الاسعار" in (enriched.fix_snippet or "")
    assert "Sign up" not in (enriched.fix_snippet or "")
    assert enriched.evidence.get("citation_source") == "template"


# -- orchestrator wiring: capped discovery + outcomes + verdict -------------

class _FakePage:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.url = "about:blank"

    async def evaluate(self, _script):
        return self._snapshots[self.url]

    async def wait_for_timeout(self, _ms):
        return None


class _FakeHandle:
    def __init__(self, snapshots):
        self.page = _FakePage(snapshots)

    async def goto(self, url, wait_until="domcontentloaded"):
        self.page.url = url
        return None

    async def close(self):
        return None


class _FakeRunner:
    def __init__(self, snapshots):
        self._snapshots = snapshots
        self.request_count = 3

    async def new_page(self, viewport):
        return _FakeHandle(self._snapshots)

    async def close(self):
        return None


def _snap(url, links=()):
    elements = [
        {"tag": "a", "selector": f"#l{i}", "name": f"Page {i}",
         "text": f"Page {i}", "href": href, "type": "",
         "display": "inline", "region": "main",
         "box": {"x": 0, "y": i * 40, "width": 100, "height": 30,
                 "right": 100, "bottom": i * 40 + 30},
         "visible": True, "disabled": False}
        for i, href in enumerate(links)
    ]
    # Pad interactive count so coverage is not few-elements limited.
    elements += [
        {"tag": "button", "selector": f"#b{i}", "name": f"Action {i}",
         "text": f"Action {i}", "href": "", "type": "button",
         "display": "inline-block", "region": "main",
         "box": {"x": 0, "y": 500 + i * 40, "width": 100, "height": 36,
                 "right": 100, "bottom": 536 + i * 40},
         "visible": True, "disabled": False}
        for i in range(10)
    ]
    return {
        "url": url, "title": "Site", "lang": "ar", "dir": "rtl",
        "viewport_width": 1440, "viewport_height": 900,
        "scroll_width": 1440, "client_width": 1440,
        "body_text_sample": "موقع تجريبي " * 40,
        "h1_count": 1, "has_meta_viewport": True,
        "elements": elements, "fields": [], "images": [],
        "text_samples": [],
    }


def test_orchestrator_discovery_capped_and_persona_outcomes():
    root = "http://localhost:3001/"
    links = ["/about", "/pricing", "/features", "/guide", "/contact"]
    snapshots = {root: _snap(root, links)}
    for link in links:
        snapshots[f"http://localhost:3001{link}"] = _snap(
            f"http://localhost:3001{link}")

    async def silent_persona(name, ctx):
        return PersonaResult(persona=name)

    outcome = asyncio.run(run_scan(
        ScanConfig(target_url=root, max_pages=2),
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        runner_factory=lambda c, p, r: _FakeRunner(snapshots),
        persona_runner=silent_persona,
        resolver=lambda host, port: ["127.0.0.1"],
    ))
    assert len(outcome.pages_visited) == 2
    assert outcome.coverage["level"] == "limited"
    assert outcome.coverage["blocked_reason"] == "discovery_capped"
    assert outcome.coverage["queued_pages"] >= 1
    # Every component reports an outcome; silent personas say why.
    personas = {o["persona"] for o in outcome.persona_outcomes}
    assert personas == {n.value for n in PersonaName}
    for row in outcome.persona_outcomes:
        if not row["verified_findings"]:
            assert row["reason"]
    assert "issue group(s)" in (outcome.summary_verdict or "")
    assert "Health reflects functional checks on audited pages only" \
        in (outcome.summary_verdict or "")
    summary = outcome.summary_dict()
    assert summary["persona_outcomes"] == outcome.persona_outcomes
    assert summary["coverage"]["discovery_capped"] is True


# -- example-store shape simulation (fixture, not a rescan) ------------------------

def test_example_store_shape_simulation_20_findings_collapse():
    """SIMULATION on the reported shape: 13 contrast instances
    (assumed one fg/bg/ratio pair — the PDF showed many identical;
    distinct pairs would add one group each), 6 header/footer nav
    duplicates (3 labels x 2 pages), 1 other issue.

    Before: 20 findings. After: 6 nav duplicates dropped as false
    positives at detection; 13 contrast -> 1 group; total
    2 issue groups / 14 instances.
    """
    pages = ["https://example-store.test/", "https://example-store.test/about",
             "https://example-store.test/login", "https://example-store.test/guide"]
    # Detection: nav/footer labels produce no duplicate-CTA issue.
    for page in pages[:2]:
        elements = []
        for label in ("الأسعار", "المميزات", "كيف تعمل"):
            elements.append(el(f"h-{label}", label, region="header", y=10))
            elements.append(el(f"f-{label}", label, region="footer",
                               display="block", y=2600))
        snapshot = PageSnapshot(
            url=page, viewport_width=1440, viewport_height=900,
            elements=tuple(elements))
        kinds = [i.kind for i in analyze_snapshot(snapshot)]
        assert "duplicate_cta" not in kinds

    findings = [contrast_finding(i, pages[i % 4]) for i in range(13)]
    findings.append(Finding(
        persona=PersonaName.UX_AUDITOR, title="Image without alt attribute",
        severity=Severity.MEDIUM, category=FindingCategory.ACCESSIBILITY,
        page_url=pages[0], selector="img.hero",
        repro_steps=["Open", "Observe"],
        evidence={"kind": "missing_alt", "page_url": pages[0]}))
    grouped = finalize_group_titles(aggregate_findings(findings))
    counts = summarize_findings(grouped)
    assert counts["groups"] == 2
    assert counts["instances"] == 14
    assert counts["functional_groups"] == 0
    assert counts["ux_groups"] == 2


def test_pdf_grouped_arabic_report_is_compact(tmp_path):
    findings = finalize_group_titles(aggregate_findings(
        [contrast_finding(i, "https://example-store.test/") for i in range(13)]))
    report = {
        "target_url": "https://example-store.test/", "mode": "safe_live",
        "status": "completed", "generated_at": "2026-12-24T20:00:00",
        "health_score": 100, "clarity_score": 61,
        "summary_verdict": build_summary_verdict(
            findings, pages_visited=4, discarded=0,
            health_score=100, clarity_score=61),
        "coverage": {"level": "limited", "pages_audited": 4,
                     "pages_attempted": 4, "elements_seen": 120,
                     "blocked_reason": "discovery_capped",
                     "discovery_capped": True, "queued_pages": 5},
        "pages_visited": ["https://example-store.test/"],
        "candidates_found": 1, "candidate_instances": 13,
        "discarded_count": 0,
        "persona_outcomes": [{
            "persona": "double_clicker", "ran": True,
            "status": "no_findings", "pages": ["https://example-store.test/"],
            "pages_count": 1, "verified_findings": 0,
            "reason": "No forms or submit controls on the audited pages",
        }],
        "findings": [{
            "persona": "ux_auditor",
            "title": "Duplicate CTA 'الأسعار' appears 2 times",
            "severity": "low", "category": "ux", "viewport": "1440px",
            "page_url": "https://example-store.test/", "selector": "header a",
            "repro_steps": ["Open https://example-store.test/", "Observe"],
            "evidence": {"kind": "duplicate_cta", "label": "الأسعار",
                         "instance_count": 13, "page_count": 4,
                         "pages": ["https://example-store.test/"],
                         "instances": [{
                             "page_url": "https://example-store.test/",
                             "selector": "header a", "viewport": "1440px",
                             "text": "الأسعار"}]},
            "rag_citation": "Nielsen heuristic 8",
            "citation_source": "template",
            "fix_snippet": "<!-- keep one primary 'الأسعار' action -->",
            "instance_count": 13,
        }],
        "counts": {"total": 1, "instances": 13, "functional_groups": 0,
                   "functional_instances": 0, "ux_groups": 1,
                   "ux_instances": 13, "by_severity": {"low": 1},
                   "by_persona": {"ux_auditor": 1}},
        "unverified_suggestions": [],
    }
    result = generate_report_pdf(report, tmp_path / "report.pdf")
    assert result["pages"] is not None and result["pages"] <= 4
    assert (tmp_path / "report.pdf").stat().st_size > 1000
