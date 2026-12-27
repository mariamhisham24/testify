"""HTTP-level load / stress testing (Phase 5).

This is the one engine component that can hurt a target if it is
pointed at the wrong place, so the safety model is stricter than
the browser personas:

- It runs ONLY when the server has derived ``domain_verified``
  (the requesting user proved ownership of that exact hostname) or
  ``is_local_demo`` (our own Broken Store). The scan service gates
  this before queueing (403 otherwise) AND ``run_load_test``
  asserts it again at entry, so no future caller can bypass the
  service layer. Safe Live against a public, unverified target is
  never load tested.
- Hard caps regardless of plan/profile: <=200 virtual users,
  <=120s total, <=20,000 requests, <=500 requests/second.
- Same-origin GET paths only, each guardrail-validated (SSRF rules
  apply to load targets exactly as to scan targets). No cookies or
  auth headers are forwarded; redirects are not followed (a 3xx is
  recorded, never chased off-origin).
- Protect-the-target abort: a step whose error rate passes 50%
  (after a minimum sample) stops the whole test — we came to find
  the breaking point, not to keep hammering past it.
- The User-Agent identifies Testify and the test as authorized.
  robots.txt is deliberately not consulted: load testing happens
  only with proven ownership (or on our own demo), where the
  owner's explicit authorization is the governing signal, and the
  paths are owner-chosen (default: the target root only).

What this is NOT: browser virtual users. Each VU is an HTTP loop,
so it measures server/API resilience, not full-page rendering under
load. Reports must say so.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.engine.guardrails import (
    GuardrailConfig,
    PolicyViolation,
    validate_target_url,
)

USER_AGENT = (
    "TestifyLoadTest/1.0 (authorized load test by the verified site "
    "owner; HTTP-level resilience check)"
)

MAX_VUS = 200
MAX_TOTAL_DURATION_S = 120.0
MAX_TOTAL_REQUESTS = 20_000
MAX_REQUESTS_PER_SECOND = 500.0
ERROR_RATE_THRESHOLD = 0.05  # breaking point definition
ABORT_ERROR_RATE = 0.50
ABORT_MIN_SAMPLE = 20


@dataclass(frozen=True)
class LoadProfile:
    """Bounded load profile. Construction validates the hard caps;
    a profile that exceeds them cannot exist."""

    kind: str = "ramp"  # ramp | spike
    steps: tuple[int, ...] = (10, 25, 50, 100)
    step_duration_s: float = 10.0
    paths: tuple[str, ...] = ("/",)
    max_total_requests: int = MAX_TOTAL_REQUESTS
    request_timeout_s: float = 10.0
    think_time_s: float = 0.0
    max_requests_per_second: float = MAX_REQUESTS_PER_SECOND

    def __post_init__(self) -> None:
        if self.kind not in ("ramp", "spike"):
            raise ValueError("load profile kind must be 'ramp' or 'spike'")
        if not self.steps or len(self.steps) > 8:
            raise ValueError("load profile needs 1-8 VU steps")
        if any(not isinstance(v, int) or v < 1 or v > MAX_VUS for v in self.steps):
            raise ValueError(f"each VU step must be between 1 and {MAX_VUS}")
        if self.kind == "ramp" and list(self.steps) != sorted(set(self.steps)):
            raise ValueError("ramp steps must be strictly increasing")
        if not (0.5 <= self.step_duration_s <= 30.0):
            raise ValueError("step_duration_s must be between 0.5 and 30")
        if self.total_duration_s > MAX_TOTAL_DURATION_S:
            raise ValueError(
                f"total load duration must not exceed {MAX_TOTAL_DURATION_S:.0f}s"
            )
        if not (1 <= self.max_total_requests <= MAX_TOTAL_REQUESTS):
            raise ValueError(
                f"max_total_requests must be between 1 and {MAX_TOTAL_REQUESTS}"
            )
        if not (0.5 <= self.request_timeout_s <= 30.0):
            raise ValueError("request_timeout_s must be between 0.5 and 30")
        if not (0.0 <= self.think_time_s <= 5.0):
            raise ValueError("think_time_s must be between 0 and 5")
        if not (1.0 <= self.max_requests_per_second <= MAX_REQUESTS_PER_SECOND):
            raise ValueError(
                f"max_requests_per_second must be between 1 and "
                f"{MAX_REQUESTS_PER_SECOND:.0f}"
            )
        if not self.paths or len(self.paths) > 5:
            raise ValueError("load profile needs 1-5 same-origin paths")
        for path in self.paths:
            parts = urlsplit(path)
            if (
                not path.startswith("/")
                or path.startswith("//")
                or parts.scheme
                or parts.netloc
                or parts.username
                or parts.password
                or "\\" in path
                or any(ord(ch) <= 0x20 for ch in path)
            ):
                raise ValueError(
                    f"load path must be a same-origin absolute path: {path!r}"
                )

    @property
    def effective_steps(self) -> tuple[int, ...]:
        # Spike = jump straight to the peak step and hold it.
        return (max(self.steps),) if self.kind == "spike" else self.steps

    @property
    def total_duration_s(self) -> float:
        return self.step_duration_s * len(self.effective_steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "steps": list(self.effective_steps),
            "step_duration_s": self.step_duration_s,
            "paths": list(self.paths),
            "max_total_requests": self.max_total_requests,
            "request_timeout_s": self.request_timeout_s,
            "think_time_s": self.think_time_s,
            "max_requests_per_second": self.max_requests_per_second,
        }


@dataclass
class StepMetrics:
    vus: int
    requests: int = 0
    errors: int = 0  # 5xx + timeouts + connect errors
    client_errors: int = 0  # 4xx (recorded, not server failure)
    duration_s: float = 0.0
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    aborted: bool = False

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0

    @property
    def throughput_rps(self) -> float:
        return self.requests / self.duration_s if self.duration_s > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "vus": self.vus,
            "requests": self.requests,
            "errors": self.errors,
            "client_errors": self.client_errors,
            "error_rate": round(self.error_rate, 4),
            "duration_s": round(self.duration_s, 3),
            "throughput_rps": round(self.throughput_rps, 2),
            "p50_ms": _round_or_none(self.p50_ms),
            "p95_ms": _round_or_none(self.p95_ms),
            "p99_ms": _round_or_none(self.p99_ms),
            "aborted": self.aborted,
        }


@dataclass
class LoadResult:
    target_url: str
    profile: dict[str, Any]
    steps: list[StepMetrics] = field(default_factory=list)
    breaking_point_vus: int | None = None
    crossed_threshold: bool = False
    aborted: bool = False
    verdict: str = ""
    duration_ms: int = 0

    @property
    def total_requests(self) -> int:
        return sum(step.requests for step in self.steps)

    @property
    def overall_error_rate(self) -> float:
        total = self.total_requests
        return (
            sum(step.errors for step in self.steps) / total if total else 0.0
        )

    @property
    def peak_p95_ms(self) -> float | None:
        values = [s.p95_ms for s in self.steps if s.p95_ms is not None]
        return max(values) if values else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_url": self.target_url,
            "profile": self.profile,
            "steps": [step.to_dict() for step in self.steps],
            "breaking_point_vus": self.breaking_point_vus,
            "crossed_threshold": self.crossed_threshold,
            "aborted": self.aborted,
            "verdict": self.verdict,
            "total_requests": self.total_requests,
            "overall_error_rate": round(self.overall_error_rate, 4),
            "peak_p95_ms": _round_or_none(self.peak_p95_ms),
            "duration_ms": self.duration_ms,
            "method": "http_level_virtual_users",
        }


def _round_or_none(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


# ---------------------------------------------------------------------------
# Pure metrics / verdict logic (unit-tested without any network)
# ---------------------------------------------------------------------------


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile; None for an empty sample."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def summarize_step(
    vus: int,
    latencies_ms: list[float],
    errors: int,
    *,
    client_errors: int = 0,
    duration_s: float = 0.0,
    aborted: bool = False,
) -> StepMetrics:
    return StepMetrics(
        vus=vus,
        requests=len(latencies_ms),
        errors=errors,
        client_errors=client_errors,
        duration_s=duration_s,
        p50_ms=percentile(latencies_ms, 50),
        p95_ms=percentile(latencies_ms, 95),
        p99_ms=percentile(latencies_ms, 99),
        aborted=aborted,
    )


def compute_breaking_point(
    steps: list[StepMetrics],
) -> tuple[int | None, bool]:
    """(breaking_point_vus, crossed_threshold).

    Breaking point = the highest VU step that held error rate
    <=5% before the first step that crossed it. If the very first
    step already crosses, there is no proven sustainable level:
    (None, True). If nothing crosses, the breaking point is at
    least the highest step tested — reported as that step with
    crossed=False, never extrapolated beyond what was measured.
    """
    last_held: int | None = None
    for step in steps:
        if step.requests == 0:
            continue
        if step.error_rate > ERROR_RATE_THRESHOLD:
            return last_held, True
        last_held = step.vus
    return last_held, False


def verdict_for(
    steps: list[StepMetrics],
    breaking_point_vus: int | None,
    crossed_threshold: bool,
    *,
    aborted: bool = False,
) -> str:
    """Plain-language verdict; every number comes from the steps."""
    if not steps or all(step.requests == 0 for step in steps):
        return "Load test produced no completed requests; no verdict."
    peak = max(step.vus for step in steps)
    if crossed_threshold and breaking_point_vus is None:
        first = next(step for step in steps if step.requests)
        text = (
            f"Could not sustain even {first.vus} concurrent users: "
            f"error rate reached {first.error_rate:.0%} "
            f"(threshold {ERROR_RATE_THRESHOLD:.0%})."
        )
    elif crossed_threshold:
        crossing = next(
            step
            for step in steps
            if step.requests and step.error_rate > ERROR_RATE_THRESHOLD
        )
        text = (
            f"Held steady up to {breaking_point_vus} concurrent users; "
            f"errors crossed {ERROR_RATE_THRESHOLD:.0%} at "
            f"{crossing.vus} concurrent users "
            f"({crossing.error_rate:.0%} errors)."
        )
    else:
        text = (
            f"Held steady up to {peak} concurrent users "
            f"(highest level tested; not proven beyond it)."
        )
    if aborted:
        text += (
            " Test aborted early to protect the target after errors "
            f"passed {ABORT_ERROR_RATE:.0%}."
        )
    return text


def assert_load_test_allowed(
    *, domain_verified: bool, is_local_demo: bool
) -> None:
    """Entry assertion: load testing needs proven ownership or our
    own demo. Called by the service (403) and again here."""
    if not (domain_verified or is_local_demo):
        raise PolicyViolation(
            detail="load test requested for unverified non-demo target",
            user_message=(
                "Load testing is only available for domains you have "
                "verified ownership of. Verify the domain first; "
                "unverified sites are never load tested."
            ),
        )


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


class _RateLimiter:
    """Global request-start rate cap shared by all VUs."""

    def __init__(self, max_per_second: float) -> None:
        self._interval = 1.0 / max_per_second
        self._lock = asyncio.Lock()
        self._next_slot = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
            wait = slot - now
        if wait > 0:
            await asyncio.sleep(wait)


async def run_load_test(
    base_url: str,
    *,
    domain_verified: bool = False,
    is_local_demo: bool = False,
    profile: LoadProfile | None = None,
    guardrail_config: GuardrailConfig | None = None,
    resolver: Callable[..., Any] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    progress: Callable[[dict[str, Any]], Any] | None = None,
) -> LoadResult:
    """Run a bounded HTTP load test against a verified/demo target.

    ``transport`` is injectable for tests (httpx.MockTransport);
    production uses a real AsyncClient. Cancellation propagates and
    closes the client; partial steps are not reported as results.
    """
    assert_load_test_allowed(
        domain_verified=domain_verified, is_local_demo=is_local_demo
    )
    profile = profile or LoadProfile()
    guardrail_config = guardrail_config or GuardrailConfig()

    # Validate the base and every path through the same SSRF
    # guardrails as browser scans, and confirm the demo flag agrees
    # with reality in both directions.
    base_target = await asyncio.to_thread(
        validate_target_url,
        base_url,
        config=guardrail_config,
        resolver=resolver,
    )
    if base_target.is_local_demo and not is_local_demo:
        raise PolicyViolation(
            detail="load target is local demo but is_local_demo not set"
        )
    if is_local_demo and not base_target.is_local_demo:
        raise PolicyViolation(
            detail="is_local_demo claimed for a non-local load target"
        )
    urls: list[str] = []
    for path in profile.paths:
        absolute = urljoin(base_target.url, path)
        target = await asyncio.to_thread(
            validate_target_url,
            absolute,
            config=guardrail_config,
            resolver=resolver,
        )
        if urlsplit(target.url).netloc.lower() != urlsplit(
            base_target.url
        ).netloc.lower():
            raise PolicyViolation(detail=f"load path left origin: {path}")
        urls.append(target.url)

    started = time.monotonic()
    result = LoadResult(target_url=base_target.url, profile=profile.to_dict())
    limiter = _RateLimiter(profile.max_requests_per_second)
    total_started = 0
    counter_lock = asyncio.Lock()

    async def claim_request_slot() -> bool:
        nonlocal total_started
        async with counter_lock:
            if total_started >= profile.max_total_requests:
                return False
            total_started += 1
            return True

    limits = httpx.Limits(
        max_connections=max(profile.effective_steps) + 10,
        max_keepalive_connections=max(profile.effective_steps) + 10,
    )
    async with httpx.AsyncClient(
        # Never honour proxy env vars: load traffic goes directly to
        # the validated target or nowhere (also avoids broken
        # NO_PROXY patterns crashing client construction).
        trust_env=False,
        transport=transport,
        limits=limits,
        timeout=httpx.Timeout(profile.request_timeout_s),
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    ) as client:
        for vus in profile.effective_steps:
            if total_started >= profile.max_total_requests:
                break
            if progress is not None:
                event = {
                    "stage": "load_test",
                    "message": f"Load testing at {vus} concurrent users",
                    "percent": 95,
                }
                maybe = progress(event)
                if asyncio.iscoroutine(maybe):
                    await maybe
            step = await _run_step(
                client,
                urls,
                vus=vus,
                duration_s=profile.step_duration_s,
                think_time_s=profile.think_time_s,
                limiter=limiter,
                claim_request_slot=claim_request_slot,
            )
            result.steps.append(step)
            if step.aborted:
                result.aborted = True
                break

    result.breaking_point_vus, result.crossed_threshold = (
        compute_breaking_point(result.steps)
    )
    result.verdict = verdict_for(
        result.steps,
        result.breaking_point_vus,
        result.crossed_threshold,
        aborted=result.aborted,
    )
    result.duration_ms = int((time.monotonic() - started) * 1000)
    return result


async def _run_step(
    client: httpx.AsyncClient,
    urls: list[str],
    *,
    vus: int,
    duration_s: float,
    think_time_s: float,
    limiter: _RateLimiter,
    claim_request_slot: Callable[[], Any],
) -> StepMetrics:
    latencies: list[float] = []
    errors = 0
    client_errors = 0
    aborted = False
    deadline = time.monotonic() + duration_s
    step_started = time.monotonic()

    async def virtual_user(index: int) -> None:
        nonlocal errors, client_errors, aborted
        turn = index
        while time.monotonic() < deadline and not aborted:
            if not await claim_request_slot():
                return
            await limiter.acquire()
            if time.monotonic() >= deadline or aborted:
                return
            url = urls[turn % len(urls)]
            turn += 1
            request_started = time.monotonic()
            try:
                response = await client.get(url)
                # Drain (bounded by httpx timeout) so the connection
                # is reusable and latency includes the body.
                await response.aread()
                status = response.status_code
            except httpx.HTTPError:
                status = 0  # timeout / connect / transport failure
            latencies.append((time.monotonic() - request_started) * 1000)
            if status == 0 or status >= 500:
                errors += 1
            elif status >= 400:
                client_errors += 1
            # Protect the target: past 50% errors on a real sample,
            # the breaking point is proven; stop hammering.
            if (
                len(latencies) >= ABORT_MIN_SAMPLE
                and errors / len(latencies) > ABORT_ERROR_RATE
            ):
                aborted = True
                return
            if think_time_s > 0:
                await asyncio.sleep(think_time_s)

    tasks = [asyncio.create_task(virtual_user(i)) for i in range(vus)]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    return summarize_step(
        vus,
        latencies,
        errors,
        client_errors=client_errors,
        duration_s=time.monotonic() - step_started,
        aborted=aborted,
    )
