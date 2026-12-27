"""Phase 5 tests: load testing, scoring, enrichment, vision.

No real network, no real Groq, no Chromium: load runs against a
fake httpx transport with demo-like concurrency behaviour, vision
against a fake client, RAG against fake search callables.
"""

import asyncio

import httpx
import pytest

from app.engine.enrich import enrich_finding, enrich_findings, template_key_for
from app.engine.guardrails import GuardrailConfig, PolicyViolation
from app.engine.loadtest import (
    LoadProfile,
    StepMetrics,
    assert_load_test_allowed,
    compute_breaking_point,
    percentile,
    run_load_test,
    verdict_for,
)
from app.engine.scoring import compute_scores, load_deduction
from app.engine.schemas import (
    Finding,
    FindingCategory,
    PersonaName,
    ScanConfig,
    Severity,
)
from app.engine.vision import analyze_screenshot, parse_vision_response


def run(coro):
    return asyncio.run(coro)


def finding(**overrides) -> Finding:
    base = {
        "persona": PersonaName.DOUBLE_CLICKER,
        "title": "Double-click on 'Place Order' created duplicate submissions",
        "severity": Severity.CRITICAL,
        "category": FindingCategory.FUNCTIONAL,
        "repro_steps": ["Open checkout", "Double-click Place Order"],
        "verified_2_of_2": True,
    }
    base.update(overrides)
    return Finding(**base)


# ---------------------------------------------------------------------------
# Load profile caps + pure metrics
# ---------------------------------------------------------------------------


def test_load_profile_hard_caps():
    with pytest.raises(ValueError):
        LoadProfile(steps=(201,))
    with pytest.raises(ValueError):
        LoadProfile(steps=(10, 5))  # ramp must increase
    with pytest.raises(ValueError):
        LoadProfile(steps=(10, 20, 30, 40, 50), step_duration_s=30)  # >120s
    with pytest.raises(ValueError):
        LoadProfile(max_total_requests=20_001)
    with pytest.raises(ValueError):
        LoadProfile(paths=("https://evil.example/",))
    with pytest.raises(ValueError):
        LoadProfile(paths=("//evil.example/x",))
    spike = LoadProfile(kind="spike", steps=(10, 50))
    assert spike.effective_steps == (50,)


def test_percentile_and_breaking_point():
    assert percentile([], 95) is None
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile([10, 20, 30, 40], 95) == 40

    def step(vus, errors, requests=100):
        return StepMetrics(vus=vus, requests=requests, errors=errors)

    assert compute_breaking_point([step(5, 0), step(10, 2), step(15, 30)]) == (10, True)
    assert compute_breaking_point([step(5, 0), step(10, 1)]) == (10, False)
    assert compute_breaking_point([step(50, 40)]) == (None, True)
    assert "Held steady up to 10" in verdict_for(
        [step(5, 0), step(10, 2), step(15, 30)], 10, True
    )
    assert "Could not sustain even 50" in verdict_for([step(50, 40)], None, True)
    assert "not proven beyond" in verdict_for([step(10, 0)], 10, False)


def test_load_safety_assertion():
    with pytest.raises(PolicyViolation):
        assert_load_test_allowed(domain_verified=False, is_local_demo=False)
    assert_load_test_allowed(domain_verified=True, is_local_demo=False)
    assert_load_test_allowed(domain_verified=False, is_local_demo=True)


class DemoLikeTransport(httpx.AsyncBaseTransport):
    """Mimics Broken Store /api/heavy-catalog: errors past a
    concurrency limit, small delay so VUs actually overlap."""

    def __init__(self, limit=10, always_fail=False):
        self.limit = limit
        self.always_fail = always_fail
        self.current = 0
        self.peak = 0
        self.seen_user_agents = set()
        self.seen_cookies = []

    async def handle_async_request(self, request):
        self.seen_user_agents.add(request.headers.get("user-agent", ""))
        self.seen_cookies.append(request.headers.get("cookie"))
        self.current += 1
        self.peak = max(self.peak, self.current)
        try:
            await asyncio.sleep(0.05)
            if self.always_fail or self.current > self.limit:
                return httpx.Response(503, json={"error": "overloaded"})
            return httpx.Response(200, json={"ok": True})
        finally:
            self.current -= 1


def test_load_test_finds_demo_breaking_point():
    transport = DemoLikeTransport(limit=10)
    result = run(
        run_load_test(
            "http://localhost:3001",
            is_local_demo=True,
            profile=LoadProfile(
                steps=(5, 10, 15),
                step_duration_s=0.6,
                paths=("/api/heavy-catalog",),
            ),
            guardrail_config=GuardrailConfig(allow_local_targets=True),
            transport=transport,
        )
    )
    assert result.breaking_point_vus == 10
    assert result.crossed_threshold is True
    assert result.steps[0].error_rate == 0
    assert result.steps[1].error_rate <= 0.05
    assert result.steps[2].error_rate > 0.05
    assert result.peak_p95_ms is not None
    assert "Held steady up to 10" in result.verdict
    assert any("TestifyLoadTest" in ua for ua in transport.seen_user_agents)
    assert all(cookie is None for cookie in transport.seen_cookies)


def test_load_test_aborts_to_protect_target():
    transport = DemoLikeTransport(always_fail=True)
    result = run(
        run_load_test(
            "http://localhost:3001",
            is_local_demo=True,
            profile=LoadProfile(steps=(5, 50), step_duration_s=2.0),
            guardrail_config=GuardrailConfig(allow_local_targets=True),
            transport=transport,
        )
    )
    assert result.aborted is True
    assert len(result.steps) == 1  # never escalated to 50 VU
    assert result.breaking_point_vus is None
    assert "aborted early" in result.verdict


def test_load_test_refuses_unverified_and_mismatched_demo_flag():
    transport = DemoLikeTransport()
    with pytest.raises(PolicyViolation):
        run(
            run_load_test(
                "https://example.com",
                domain_verified=False,
                is_local_demo=False,
                transport=transport,
                resolver=lambda host, port: ["93.184.216.34"],
            )
        )
    # Claiming local-demo for a public target is refused too.
    with pytest.raises(PolicyViolation):
        run(
            run_load_test(
                "https://example.com",
                is_local_demo=True,
                transport=transport,
                resolver=lambda host, port: ["93.184.216.34"],
            )
        )
    # Verified public target works against the fake transport.
    result = run(
        run_load_test(
            "https://example.com",
            domain_verified=True,
            profile=LoadProfile(steps=(2,), step_duration_s=0.5),
            transport=transport,
            resolver=lambda host, port: ["93.184.216.34"],
        )
    )
    assert result.total_requests > 0
    assert result.crossed_threshold is False


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def test_scoring_clean_and_critical():
    clean = compute_scores([])
    assert (clean.health_score, clean.clarity_score) == (100, 100)
    one_critical = compute_scores([finding()])
    assert one_critical.health_score == 75
    assert one_critical.clarity_score == 100
    assert one_critical.breakdown["health"]["deductions"]["functional"][
        "deduction"
    ] == 25.0
    # Unverified findings never move a score.
    unverified = finding(verified_2_of_2=False, repro_steps=[])
    assert compute_scores([unverified]).health_score == 100


def test_scoring_diminishing_returns_and_caps():
    vague = [
        finding(
            persona=PersonaName.UX_AUDITOR,
            title=f"Vague control label: 'Click Here' {i}",
            severity=Severity.LOW,
            category=FindingCategory.UX,
        )
        for i in range(20)
    ]
    scores = compute_scores(vague)
    # 20 low findings deduct ~7.5 total, not 60: no zeroing by spam.
    assert scores.clarity_score >= 90
    assert scores.health_score == 100

    many_critical = [finding(title=f"Critical {i}") for i in range(30)]
    capped = compute_scores(many_critical)
    assert capped.breakdown["health"]["deductions"]["functional"][
        "deduction"
    ] == 60.0  # category cap
    assert capped.health_score == 40


def test_scoring_load_component():
    assert load_deduction(10, crossed_threshold=True, max_vus_tested=20) == 25.0
    assert load_deduction(None, crossed_threshold=True, max_vus_tested=50) == 40.0
    assert load_deduction(100, crossed_threshold=False, max_vus_tested=100) == 0.0
    assert load_deduction(20, crossed_threshold=False, max_vus_tested=20) == 5.0

    load = {
        "breaking_point_vus": 10,
        "crossed_threshold": True,
        "steps": [{"vus": 5}, {"vus": 10}, {"vus": 15}],
    }
    scores = compute_scores([], load_result=load)
    assert scores.health_score == 75
    assert scores.breakdown["load"]["health_deduction"] == 25.0
    # No load test: no deduction, but breakdown says unmeasured.
    no_load = compute_scores([])
    assert no_load.breakdown["load"]["tested"] is False


# ---------------------------------------------------------------------------
# Enrichment
# ---------------------------------------------------------------------------


def test_enrich_templates_for_known_kinds():
    cases = [
        (finding(), "double_submit", "idempotency"),
        (
            finding(
                persona=PersonaName.UX_AUDITOR,
                title="Text contrast 1.29:1 below WCAG 4.5:1 minimum",
                category=FindingCategory.ACCESSIBILITY,
                evidence={"kind": "low_contrast"},
            ),
            "low_contrast",
            "1.4.3",
        ),
        (
            finding(
                title="Dead control: 'Apply Coupon' does nothing when clicked",
                category=FindingCategory.UX,
            ),
            "dead_control",
            "Nielsen",
        ),
        (
            finding(title="Negative quantity accepted and produces a negative total"),
            "negative_quantity",
            "quantity",
        ),
        (
            finding(
                title="UI stuck in loading state after network failure",
                category=FindingCategory.NETWORK,
            ),
            "stuck_loading",
            "AbortController",
        ),
        (
            finding(
                title="Horizontal overflow of 251px at 390px viewport",
                category=FindingCategory.RTL,
                evidence={"kind": "overflow"},
            ),
            "overflow_rtl",
            "logical",
        ),
    ]
    for item, expected_key, needle in cases:
        assert template_key_for(item) == expected_key
        enriched = run(enrich_finding(item))
        assert enriched.rag_citation
        assert needle.lower() in (enriched.fix_snippet or "").lower() or (
            needle.lower() in (enriched.rag_citation or "").lower()
        )


def test_enrich_rag_hit_low_score_and_failure_fallback():
    def good_rag(query):
        return [
            {
                "title": "Preventing Double-Submit Race Conditions",
                "source": "Testify Fix Pattern #1",
                "content": "Disable the button and use an idempotency key.",
                "score": 0.91,
            }
        ]

    enriched = run(enrich_finding(finding(), rag_search=good_rag))
    assert "retrieved from the Testify knowledge base" in enriched.rag_citation
    assert "Idempotency-Key" in enriched.fix_snippet  # template code kept

    def weak_rag(query):
        return [{"title": "Unrelated", "source": "X", "content": "y", "score": 0.1}]

    enriched = run(enrich_finding(finding(), rag_search=weak_rag))
    assert "knowledge base" not in enriched.rag_citation
    assert "Fix Pattern #1" in enriched.rag_citation

    def broken_rag(query):
        raise RuntimeError("db down")

    enriched = run(enrich_finding(finding(), rag_search=broken_rag))
    assert enriched.rag_citation and enriched.fix_snippet

    # Existing enrichment is never overwritten.
    preset = finding(rag_citation="keep me", fix_snippet="keep fix")
    assert run(enrich_finding(preset, rag_search=good_rag)).rag_citation == "keep me"


def test_enrich_batch_preserves_order_and_unknowns():
    unknown = finding(title="Something entirely novel happened", category=FindingCategory.FUNCTIONAL)
    enriched = run(enrich_findings([finding(), unknown]))
    assert enriched[0].rag_citation
    assert enriched[1].title == unknown.title  # survives, unenriched


# ---------------------------------------------------------------------------
# Vision (disabled path + fake client only; never real Groq)
# ---------------------------------------------------------------------------

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ENABLED = {
    "VISION_ENABLED": True,
    "GROQ_API_KEY": "test-key-not-real",
    "VISION_MODEL": "fake-vision-model",
}


def test_vision_disabled_paths_make_no_call():
    calls = []

    def client(payload):
        calls.append(payload)
        return {}

    for settings in (
        {"VISION_ENABLED": False, "GROQ_API_KEY": "k", "VISION_MODEL": "m"},
        {"VISION_ENABLED": True, "GROQ_API_KEY": "", "VISION_MODEL": "m"},
        {"VISION_ENABLED": True, "GROQ_API_KEY": "k", "VISION_MODEL": ""},
    ):
        result = run(analyze_screenshot(PNG_BYTES, settings=settings, client=client))
        assert result.status == "disabled"
        assert result.suggestions == []
        assert result.to_dict()["unverified_suggestions"] == []
    assert calls == []


def test_vision_fake_client_parsing_and_unverified_typing():
    def client(payload):
        assert payload["model"] == "fake-vision-model"
        return {
            "choices": [
                {
                    "message": {
                        "content": "```json\n[{\"title\": \"Crowded hero\", "
                        "\"detail\": \"Three CTAs compete above the fold.\", "
                        "\"severity_hint\": \"high\"}, {\"bad\": true}]\n```"
                    }
                }
            ]
        }

    result = run(analyze_screenshot(PNG_BYTES, settings=ENABLED, client=client))
    assert result.status == "ok"
    assert len(result.suggestions) == 1
    suggestion = result.suggestions[0]
    assert suggestion.title == "Crowded hero"
    assert suggestion.verified is False
    assert suggestion.source == "vision_llm_unverified"
    # Suggestions cannot move scores: scoring only counts findings.
    assert compute_scores([]).health_score == 100


def test_vision_bad_image_and_provider_error():
    result = run(
        analyze_screenshot(b"not an image", settings=ENABLED, client=lambda p: {})
    )
    assert result.status == "error"

    def failing_client(payload):
        raise RuntimeError("provider down with secret in message")

    result = run(
        analyze_screenshot(PNG_BYTES, settings=ENABLED, client=failing_client)
    )
    assert result.status == "error"
    assert "secret" not in result.reason

    assert parse_vision_response({"choices": [{"message": {"content": "no json"}}]}) == []
    assert parse_vision_response({}) == []


# ---------------------------------------------------------------------------
# Service / orchestrator load gating
# ---------------------------------------------------------------------------


def test_service_load_test_403_for_unverified(monkeypatch):
    from fastapi import HTTPException

    from app.engine.guardrails import ValidatedTarget
    from app.scans import service as scans_service
    from app.scans.service import LoadTestOptions, ScanCreateRequest

    monkeypatch.setattr(
        scans_service,
        "validate_target_url",
        lambda url, config=None, resolver=None: ValidatedTarget(
            url="https://example.com/",
            scheme="https",
            hostname="example.com",
            port=443,
            resolved_ips=("93.184.216.34",),
            is_local_demo=False,
        ),
    )
    monkeypatch.setattr(
        scans_service, "is_domain_verified", lambda db, uid, host: False
    )

    class FakeUser:
        id = "u1"
        plan = "free"

    payload = ScanCreateRequest(
        target_url="https://example.com/",
        load_test=LoadTestOptions(steps=[10, 25]),
    )
    with pytest.raises(HTTPException) as excinfo:
        scans_service.create_scan(db=None, user=FakeUser(), payload=payload)
    assert excinfo.value.status_code == 403
    assert "verified" in excinfo.value.detail

    # Profile caps enforced through the options model too.
    with pytest.raises(ValueError):
        LoadTestOptions(steps=[500]).to_profile()


def test_orchestrator_load_gate_and_parallel_verification_order():
    import test_engine_orchestrator as orch_tests

    from app.engine.orchestrator import run_scan

    # Load requested for unverified public target: refused before
    # any browser work, even though the scan mode itself is allowed.
    config = ScanConfig(target_url="https://example.com/")
    with pytest.raises(PolicyViolation):
        run(
            run_scan(
                config,
                domain_verified=False,
                load_profile=LoadProfile(steps=(5,), step_duration_s=0.5),
                resolver=lambda host, port: ["93.184.216.34"],
            )
        )

    # Parallel verification: same findings, same order as sequential,
    # with real overlap between replay contexts.
    active = {"now": 0, "peak": 0}

    async def slow_runner(name, ctx):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        try:
            await asyncio.sleep(0.05)
            return await orch_tests.fake_persona_runner(name, ctx)
        finally:
            active["now"] -= 1

    sequential, _ = orch_tests.run_fake_scan(
        persona_runner=slow_runner, verify_concurrency=1
    )
    active["peak"] = 0
    parallel, _ = orch_tests.run_fake_scan(
        persona_runner=slow_runner, verify_concurrency=3
    )
    assert [f.title for f in parallel.verified_findings] == [
        f.title for f in sequential.verified_findings
    ]
    assert [d.finding.title for d in parallel.discarded] == [
        d.finding.title for d in sequential.discarded
    ]
    assert active["peak"] >= 2  # replays actually overlapped
    assert parallel.health_score == sequential.health_score
    assert parallel.clarity_score == sequential.clarity_score


def test_scan_create_accepts_all_seven_components():
    # Regression: frontend sends 5 personas + UX + Security auditors;
    # ScanCreateRequest capped personas at 6 and rejected every scan.
    from app.engine.schemas import PersonaName
    from app.scans.service import ScanCreateRequest

    payload = ScanCreateRequest(
        target_url="https://example.com/",
        personas=list(PersonaName),
    )
    assert len(payload.personas) == 7
