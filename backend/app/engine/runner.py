"""Playwright browser runner with per-request guardrail enforcement.

Security model: validating the initial URL is not enough. A page can
redirect, load subresources, fire XHR/fetch and open websockets to
hosts that were never validated (DNS rebinding, redirect-to-private,
third-party scripts phoning home to the LAN). So *every* network
request the browser attempts is intercepted and re-validated through
``app.engine.guardrails.validate_target_url`` before it is allowed to
proceed:

- http/https requests: host resolved and checked (every IP global, or
  the loopback-only local-demo exception). A public root target can
  never pull the browser into the local demo exception.
- data:/blob:/about: URLs never leave the browser; allowed.
- file:/chrome:/extension schemes and anything else: aborted.
- Websockets: validated via route_web_socket where the installed
  Playwright supports it; otherwise observed and recorded (documented
  residual risk — the egress proxy layer closes it pre-launch).
- Service workers are blocked outright: they would cache/persist
  across runs and bypass route interception.
- A per-scan request budget (ModePolicy.max_requests_per_scan) caps
  total outbound requests; exceeding it aborts further requests.

Residual TOCTOU: we validate DNS, then Chromium resolves again. The
window is small and every *new host* is checked, but only an egress
proxy refusing non-global destinations (or IP pinning, impractical in
a browser) removes it entirely. See guardrails module docstring.

Playwright is imported lazily: importing this module (and the whole
API) works without Chromium installed. Attempting a scan without it
raises ``PlaywrightNotInstalledError`` with install instructions.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.engine.classify import ActionClass, classify_gate_control
from app.engine.dom import PageSnapshot, extract_snapshot
from app.engine.gates import GateOutcome, GatePlan, detect_gate
from app.engine.guardrails import (
    GuardrailConfig,
    ModePolicy,
    PolicyViolation,
    Resolver,
    ScanAction,
    TargetValidationError,
    ValidatedTarget,
    validate_target_url,
)
from app.engine.schemas import ScanConfig, Viewport

logger = logging.getLogger(__name__)

MAX_RECORDS = 500
_SAFE_SCHEMES_NO_NETWORK = frozenset({"data", "blob", "about"})


class PlaywrightNotInstalledError(RuntimeError):
    """Raised when a scan is attempted without Playwright/Chromium."""

    code = "playwright_not_installed"
    user_message = (
        "The browser engine is not installed on this server yet, so "
        "scans cannot run. (Admin: pip install playwright && "
        "playwright install chromium)"
    )

    def __init__(self, detail: str = "") -> None:
        self.detail = detail
        super().__init__(self.user_message)


class BrowserLaunchError(RuntimeError):
    code = "browser_launch_failed"
    user_message = "The browser engine failed to start. Try the scan again."

    def __init__(self, detail: str = "") -> None:
        self.detail = detail
        super().__init__(self.user_message)


def _load_async_playwright() -> Any:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise PlaywrightNotInstalledError(detail=f"import failed: {exc}") from exc
    return async_playwright


def sanitize_url(url: str) -> str:
    """Origin + path only. Query strings can carry tokens/session ids
    and must not land in findings, logs, or reports."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(unparseable url)"
    if parts.scheme in _SAFE_SCHEMES_NO_NETWORK:
        return f"{parts.scheme}:"
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


@dataclass
class RequestRecord:
    method: str
    url: str  # sanitized
    resource_type: str = ""
    status: int | None = None
    blocked: bool = False
    block_reason: str = ""
    failure: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method, "url": self.url,
            "resource_type": self.resource_type, "status": self.status,
            "blocked": self.blocked, "block_reason": self.block_reason,
            "failure": self.failure,
        }


@dataclass
class ConsoleRecord:
    level: str  # log | warning | error | pageerror
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"level": self.level, "text": self.text[:500]}


_TRACKER_HOST_MARKERS = ("google-analytics.com","googletagmanager.com","doubleclick.net","facebook.net","hotjar.com","clarity.ms","segment.io","mixpanel.com","fullstory.com","sentry.io")
EVIDENCE_MAX_WIDTH = 1100
EVIDENCE_MAX_BYTES = 350_000


def _compress_evidence(raw: bytes) -> bytes:
    """Downscale + re-encode evidence JPEG; original on failure."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw)).convert("RGB")
        for width, quality in ((EVIDENCE_MAX_WIDTH, 68), (880, 58),
                               (680, 48)):
            candidate = img
            if candidate.width > width:
                candidate = candidate.resize(
                    (width, max(1, int(candidate.height * width
                                       / candidate.width))))
            out = io.BytesIO()
            candidate.save(out, format="JPEG", quality=quality,
                           optimize=True)
            data = out.getvalue()
            if len(data) <= EVIDENCE_MAX_BYTES:
                return data
        return data
    except Exception:
        return raw


@dataclass
class PageHandle:
    """One isolated browser context + page, with captured evidence."""

    runner: "BrowserRunner"
    context: Any
    page: Any
    viewport: Viewport
    requests: list[RequestRecord] = field(default_factory=list)
    console: list[ConsoleRecord] = field(default_factory=list)
    dialogs_seen: int = 0
    _closed: bool = False
    private: bool = False
    # Deterministic network-fault injection (flaky-network persona):
    # while armed, the route layer aborts matching resource types.
    # This exists because context.set_offline() proved unreliable in
    # combination with a CDP throttling session (offline=False on
    # the page session can win over context offline emulation, so
    # the "offline" search fetch quietly succeeded and the persona
    # judged a broken UI healthy). Route abort cannot be overridden
    # by network-condition emulation.
    _fault_resource_types: frozenset[str] = field(default_factory=frozenset)
    # "abort" drops the request (connection lost); "http500" fulfils
    # it with a 500 JSON body (server error). UIs often handle one
    # and crash on the other, so the flaky persona probes both.
    _fault_mode: str = "abort"
    fault_aborted_urls: list[str] = field(default_factory=list)
    # Entry-gate pass on this handle (see pass_entry_gate): repro
    # steps in order, for trace/live metadata and finding repro.
    gate_repro_steps: list[str] = field(default_factory=list)
    # Last main-document response headers / Set-Cookie values, for
    # the passive security audit. Header names lowercased.
    last_document_headers: dict[str, str] = field(default_factory=dict)
    last_set_cookies: list[str] = field(default_factory=list)
    gate_outcome: GateOutcome | None = None

    def arm_request_fault(
        self, resource_types: tuple[str, ...] = ("xhr", "fetch"),
        *, mode: str = "abort",
    ) -> None:
        """Abort matching in-page requests until cleared.

        Only XHR/fetch by default: the document and static assets
        keep loading, exactly like a connection dropping mid-session
        after the page rendered. Armed only by personas, only for
        the bounded window around the action under test.
        """
        self._fault_resource_types = frozenset(
            t.lower() for t in resource_types)
        self._fault_mode = mode if mode in ("abort", "http500") else "abort"

    def clear_request_fault(self) -> None:
        self._fault_resource_types = frozenset()
        self._fault_mode = "abort"

    def fault_matches(self, resource_type: str) -> bool:
        return (resource_type or "").lower() in self._fault_resource_types

    # -- evidence helpers -------------------------------------------------
    @property
    def errors(self) -> list[ConsoleRecord]:
        return [c for c in self.console if c.level in ("error", "pageerror")]

    @property
    def failed_requests(self) -> list[RequestRecord]:
        return [r for r in self.requests if r.failure or (r.status or 0) >= 400]

    @property
    def blocked_requests(self) -> list[RequestRecord]:
        return [r for r in self.requests if r.blocked]

    def post_requests(self) -> list[RequestRecord]:
        return [r for r in self.requests
                if r.method.upper() == "POST" and not r.blocked]

    def _record_request(self, record: RequestRecord) -> None:
        if len(self.requests) < MAX_RECORDS:
            self.requests.append(record)

    def _record_console(self, level: str, text: str) -> None:
        if len(self.console) < MAX_RECORDS:
            self.console.append(ConsoleRecord(level=level, text=text[:500]))

    # -- actions ----------------------------------------------------------
    async def goto(self, url: str, *, wait_until: str = "domcontentloaded") -> Any:
        """Navigate. The URL is validated before navigation and every
        redirect hop / subresource is re-validated by route
        interception, so a public page cannot bounce us somewhere
        private mid-load."""
        target = await self.runner.validate_url(url)
        response = await self.page.goto(
            target.url,
            wait_until=wait_until,
            timeout=self.runner.config.page_timeout_ms,
        )
        try:
            headers = getattr(response, "headers", None) or {}
            self.last_document_headers = {
                str(k).lower(): str(v) for k, v in headers.items()}
            cookies: list[str] = []
            headers_array = getattr(response, "headers_array", None)
            if headers_array is not None:
                for entry in await headers_array():
                    if str(entry.get("name", "")).lower() == "set-cookie":
                        cookies.append(str(entry.get("value", "")))
            self.last_set_cookies = cookies
        except Exception:
            pass  # header capture is best-effort evidence
        return response

    async def screenshot(self, name: str, *, full_page: bool = False) -> str | None:
        """Save compressed evidence; return its path (or None).

        Storage discipline (2026-12-26 round): evidence is a
        downscaled JPEG (<=1100px wide, quality ~68, hard-capped),
        never a full PNG, and identical frames dedupe by content
        hash inside the scan dir — the same page audited at two
        viewports, or five findings sharing one frame, costs one
        file. Verification replays run with no storage dir at all,
        so replay evidence is never written. Bytes never enter
        findings — only the path does. Never raises: evidence is
        best-effort, the finding itself must survive.
        """
        if self.private or self.runner.storage_dir is None:
            return None
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "shot"
        try:
            raw = await self.page.screenshot(
                type="jpeg", quality=72, full_page=full_page)
            data = await asyncio.to_thread(_compress_evidence, raw)
            digest = hashlib.sha256(data).hexdigest()[:16]
            path = self.runner.storage_dir / f"evidence-{digest}.jpg"
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp.jpg")
                await asyncio.to_thread(tmp.write_bytes, data)
                tmp.replace(path)
            return str(path)
        except Exception as exc:  # page may be mid-navigation/crashed
            logger.warning("screenshot failed (%s): %s", safe, exc)
            return None

    async def set_offline(self, offline: bool) -> None:
        # A live CDP throttling session carries its own
        # emulateNetworkConditions(offline=False); leaving it in
        # place while toggling context offline made the offline
        # state unreliable on the page target. Clear it first so
        # there is exactly one source of network conditions.
        if offline:
            await self.clear_throttling()
        await self.context.set_offline(offline)

    async def throttle_network(
        self, *, download_bps: int = 50_000, upload_bps: int = 20_000,
        latency_ms: int = 400,
    ) -> bool:
        """CDP network throttling (slow-3G-ish defaults).

        Returns False when CDP is unavailable (non-Chromium) so the
        flaky-network persona can degrade to offline toggling.
        """
        try:
            session = await self.context.new_cdp_session(self.page)
            await session.send("Network.enable")
            await session.send(
                "Network.emulateNetworkConditions",
                {
                    "offline": False,
                    "latency": latency_ms,
                    "downloadThroughput": download_bps,
                    "uploadThroughput": upload_bps,
                },
            )
            self._cdp_session = session
            return True
        except Exception as exc:
            logger.info("CDP throttling unavailable: %s", exc)
            return False

    async def clear_throttling(self) -> None:
        session = getattr(self, "_cdp_session", None)
        if session is not None:
            try:
                await session.send(
                    "Network.emulateNetworkConditions",
                    {"offline": False, "latency": 0,
                     "downloadThroughput": -1, "uploadThroughput": -1},
                )
            except Exception:
                pass
            self._cdp_session = None

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.runner.active_handles.remove(self)
        except (ValueError, AttributeError):
            pass
        await self.clear_throttling()
        try:
            await self.context.close()
        except Exception:
            pass


@dataclass
class RequestBudget:
    """Shared by all browser contexts and replays of one scan on one event loop."""
    limit: int
    used: int = 0
    exceeded: bool = False

    def take(self) -> bool:
        # No await between checking and reserving a slot.
        if self.used >= self.limit:
            self.exceeded = True
            return False
        self.used += 1
        return True


class BrowserRunner:
    """Owns one Chromium instance for a scan; contexts are per-run.

    ``root_target`` is the validated scan target: it decides whether
    the local-demo exception may be used by subresource requests at
    all. A public root means *no* request in the scan may resolve to
    loopback, even if the server has the demo exception enabled.
    """

    def __init__(
        self,
        config: ScanConfig,
        policy: ModePolicy,
        root_target: ValidatedTarget,
        *,
        guardrail_config: GuardrailConfig | None = None,
        storage_dir: str | Path | None = None,
        resolver: Resolver | None = None,
        headless: bool = True,
        executable_path: str | None = None,
        storage_state: dict[str, Any] | None = None,
    ) -> None:
        # executable_path: server-configured system Chromium (e.g. a
        # container image shipping Chrome) instead of Playwright's
        # bundled build. Never client-supplied.
        self.config = config
        self.policy = policy
        self.root_target = root_target
        self.guardrail_config = guardrail_config or GuardrailConfig()
        self.storage_dir = Path(storage_dir) if storage_dir else None
        self._resolver = resolver
        self._headless = headless
        self._executable_path = executable_path
        # Authenticated session (test-account login) shared by every
        # context this runner opens, so personas and Verified 2/2
        # replays audit behind the login. In-memory only, per scan.
        self.storage_state = storage_state
        self._playwright: Any = None
        self._browser: Any = None
        self._request_count = 0
        self.budget = RequestBudget(policy.max_requests_per_scan)
        # Open pages, newest last — live view captures the newest.
        self.active_handles: list[PageHandle] = []
        # (scheme, hostname, port) -> validated target or error detail.
        # Per-scan cache: a host validated once is not re-resolved for
        # every asset (cost), but a *new* host always is. The cache
        # dies with the runner, so rebinding across scans re-checks.
        self._host_cache: dict[tuple[str, str, int], ValidatedTarget | str] = {}
        self._counted_static: set[str] = set()
        self._total_network = 0

    async def __aenter__(self) -> "BrowserRunner":
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def start(self) -> None:
        if self._browser is not None:
            return
        async_playwright = _load_async_playwright()
        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=self._headless,
                executable_path=self._executable_path,
                args=[
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    # The scanned page is hostile input; keep the
                    # renderer sandboxed where the host allows it.
                    "--disable-extensions",
                ],
            )
        except PlaywrightNotInstalledError:
            raise
        except Exception as exc:
            await self.close()
            detail = str(exc)
            if "Executable doesn't exist" in detail or "playwright install" in detail:
                raise PlaywrightNotInstalledError(detail=detail) from exc
            raise BrowserLaunchError(detail=detail) from exc

    async def close(self) -> None:
        # Teardown must survive partial startup and crashed pages.
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    # -- validation -------------------------------------------------------
    async def validate_url(self, url: str) -> ValidatedTarget:
        """Validate a navigation URL (DNS in a thread; never blocks loop)."""
        target = await asyncio.to_thread(
            validate_target_url, url,
            config=self.guardrail_config, resolver=self._resolver,
        )
        if target.is_local_demo and not self.root_target.is_local_demo:
            from app.engine.guardrails import BlockedTarget

            raise BlockedTarget(
                detail="public scan attempted to navigate to local demo"
            )
        return target

    async def _validate_request_url(self, url: str) -> tuple[bool, str]:
        """(allowed, block_reason) for one intercepted request."""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme in _SAFE_SCHEMES_NO_NETWORK:
            return True, ""
        if scheme not in ("http", "https"):
            return False, f"scheme {scheme!r} blocked"
        hostname = (parts.hostname or "").lower()
        try:
            port = parts.port or (443 if scheme == "https" else 80)
        except ValueError:
            return False, "invalid port"
        key = (scheme, hostname, port)
        cached = self._host_cache.get(key)
        if cached is None:
            try:
                cached = await asyncio.to_thread(
                    validate_target_url, url,
                    config=self.guardrail_config, resolver=self._resolver,
                )
            except TargetValidationError as exc:
                cached = exc.detail or exc.code
            except Exception as exc:  # resolver blew up: fail closed
                cached = f"validation error: {exc!r}"
            self._host_cache[key] = cached
        if isinstance(cached, str):
            return False, cached
        if cached.is_local_demo and not self.root_target.is_local_demo:
            return False, "public page attempted a local/loopback request"
        return True, ""

    def _spend_request_budget(self) -> bool:
        if not self.budget.take():
            return False
        self._request_count += 1
        return True

    @property
    def budget_exceeded(self) -> bool:
        return self.budget.exceeded

    @property
    def request_count(self) -> int:
        return self._request_count

    # -- pages ------------------------------------------------------------
    async def new_page(self, viewport: Viewport, *, private: bool = False) -> PageHandle:
        """Fresh context + page. Isolated, except the scan's
        authenticated test-account session when one was established."""
        await self.start()
        context = await self._browser.new_context(
            viewport={"width": viewport.width, "height": viewport.height},
            service_workers="block",
            ignore_https_errors=False,
            bypass_csp=False,
            storage_state=self.storage_state,
        )
        context.set_default_timeout(self.config.page_timeout_ms)
        context.set_default_navigation_timeout(self.config.page_timeout_ms)
        page = await context.new_page()
        handle = PageHandle(runner=self, context=context, page=page,
                            viewport=viewport, private=private)
        # Login pages must never enter the live frame pool, even for one tick.
        if not private:
            self.active_handles.append(handle)
            self._wire_capture(handle)
        await context.route(
            "**/*",
            lambda route, request=None: self._handle_route(handle, route),
        )
        await self._wire_websockets(handle)
        return handle

    def _wire_capture(self, handle: PageHandle) -> None:
        page = handle.page

        def on_console(msg: Any) -> None:
            level = msg.type if msg.type in ("error", "warning") else "log"
            handle._record_console(level, msg.text)

        def on_pageerror(exc: Any) -> None:
            handle._record_console("pageerror", str(exc))

        def on_request_failed(request: Any) -> None:
            handle._record_request(RequestRecord(
                method=request.method, url=sanitize_url(request.url),
                resource_type=request.resource_type,
                failure=str(request.failure or "request failed")[:200],
            ))

        def on_response(response: Any) -> None:
            if response.status >= 400:
                handle._record_request(RequestRecord(
                    method=response.request.method,
                    url=sanitize_url(response.url),
                    resource_type=response.request.resource_type,
                    status=response.status,
                ))

        async def on_dialog(dialog: Any) -> None:
            # Never let a page block the scan on alert/confirm; dismiss
            # (the safe choice: confirm() returns False).
            handle.dialogs_seen += 1
            try:
                await dialog.dismiss()
            except Exception:
                pass

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("requestfailed", on_request_failed)
        page.on("response", on_response)
        page.on("dialog", on_dialog)

    async def _handle_route(self, handle: PageHandle, route: Any) -> None:
        request = route.request
        url = request.url
        scheme = urlsplit(url).scheme.lower()
        # data:/blob:/about: never touch the network: do not count.
        if scheme in _SAFE_SCHEMES_NO_NETWORK:
            await route.continue_()
            return
        if request.resource_type in ("media",):
            await route.abort("blockedbyclient")
            return
        host = (urlsplit(url).hostname or "").lower()
        # Analytics/trackers are noise for QA and repeat on every
        # persona reload: block them, never count them.
        if any(m in host for m in _TRACKER_HOST_MARKERS):
            await route.abort("blockedbyclient")
            return
        allowed, reason = await self._validate_request_url(url)
        if not allowed:
            logger.warning(
                "Blocked in-page request url=%s reason=%s",
                sanitize_url(url), reason,
            )
            handle._record_request(RequestRecord(
                method=request.method, url=sanitize_url(url),
                resource_type=request.resource_type, blocked=True,
                block_reason=reason[:200],
            ))
            await route.abort("blockedbyclient")
            return
        # Count only requests that will actually hit the network.
        # Blocked/fault-injected requests above/below cost the target
        # nothing. Repeated static GETs (same JS/CSS/image/font on
        # every persona's fresh context) count once per scan; a hard
        # total ceiling still stops runaway pages hammering a target.
        self._total_network += 1
        if self._total_network > self.budget.limit * 3:
            self.budget.exceeded = True
            await route.abort("blockedbyclient")
            return
        static_key = url if (request.method.upper() == "GET" and request.resource_type in ("script","stylesheet","image","font","media")) else None
        if static_key is None or static_key not in self._counted_static:
            if static_key:
                self._counted_static.add(static_key)
            if not handle.fault_matches(request.resource_type):
                if not self._spend_request_budget():
                    handle._record_request(RequestRecord(
                        method=request.method, url=sanitize_url(url),
                        resource_type=request.resource_type, blocked=True,
                        block_reason="per-scan request budget exceeded",
                    ))
                    await route.abort("blockedbyclient")
                    return
        if handle.fault_matches(request.resource_type):
            # Injected network failure (flaky-network persona).
            # Recorded as a failure, not a guardrail block: the
            # request was allowed, the "network" dropped it.
            if len(handle.fault_aborted_urls) < 20:
                handle.fault_aborted_urls.append(sanitize_url(url))
            if handle._fault_mode == "http500":
                handle._record_request(RequestRecord(
                    method=request.method, url=sanitize_url(url),
                    resource_type=request.resource_type, status=500,
                    failure="injected HTTP 500 (flaky-network persona)",
                ))
                await route.fulfill(
                    status=500, content_type="application/json",
                    body='{"error": {"message": "injected server error"}}')
                return
            handle._record_request(RequestRecord(
                method=request.method, url=sanitize_url(url),
                resource_type=request.resource_type,
                failure="injected network fault (flaky-network persona)",
            ))
            await route.abort("internetdisconnected")
            return
        handle._record_request(RequestRecord(
            method=request.method, url=sanitize_url(url),
            resource_type=request.resource_type,
        ))
        await route.continue_()

    async def _wire_websockets(self, handle: PageHandle) -> None:
        route_ws = getattr(handle.context, "route_web_socket", None)
        if route_ws is None:
            # Older Playwright: websockets cannot be intercepted.
            # Record attempts so the report can disclose the gap.
            def on_ws(ws: Any) -> None:
                handle._record_request(RequestRecord(
                    method="WS", url=sanitize_url(ws.url),
                    resource_type="websocket",
                    block_reason="websocket observed; interception unsupported",
                ))

            handle.page.on("websocket", on_ws)
            return

        async def handler(ws_route: Any) -> None:
            url = ws_route.url
            # ws/wss validate as http/https equivalents (same host/port
            # policy, standard ports only for public targets).
            http_url = re.sub(r"^ws", "http", url, count=1)
            if not self._spend_request_budget():
                await ws_route.close(code=1008, reason="request budget exceeded")
                return
            allowed, reason = await self._validate_request_url(http_url)
            handle._record_request(RequestRecord(
                method="WS", url=sanitize_url(url), resource_type="websocket",
                blocked=not allowed, block_reason=reason[:200],
            ))
            if not allowed:
                await ws_route.close(code=1008, reason="blocked by guardrails")
                return
            ws_route.connect_to_server()

        try:
            await route_ws("**/*", handler)
        except Exception as exc:
            logger.info("websocket routing unavailable: %s", exc)


# ---------------------------------------------------------------------------
# Entry-gate executor
# ---------------------------------------------------------------------------
# Pure detection/choice lives in app.engine.gates; this is the only
# place gate plans are clicked. It is replayed deterministically at
# the start of every fresh context (discovery per viewport, each
# persona's _open, verifier replay) because contexts deliberately
# share no cookies/storage — persisting gate state across contexts
# would break the isolation the verifier's 2/2 guarantee rests on.
# Same snapshot in -> same Egypt/Arabic/first-enabled choice out.

_GATE_CLICK_TIMEOUT_MS = 4_000
_GATE_SETTLE_MS = 600


async def _gate_snapshot(handle: PageHandle) -> PageSnapshot | None:
    try:
        return await extract_snapshot(handle.page)
    except Exception:
        return None


async def _gate_settle(handle: PageHandle) -> None:
    try:
        await handle.page.wait_for_timeout(_GATE_SETTLE_MS)
    except Exception:
        pass
    try:
        await handle.page.wait_for_load_state(
            "domcontentloaded", timeout=3_000)
    except Exception:
        pass  # SPA gate: no navigation is a normal outcome


async def _click_gate_selector(handle: PageHandle, selector: str) -> None:
    locator = handle.page.locator(selector).first
    try:
        await locator.click(timeout=_GATE_CLICK_TIMEOUT_MS)
    except Exception:
        # Hidden radio/checkbox behind a styled label, or an overlay
        # intercepting the point: the selector came from our own
        # snapshot of a gate-classified control, so a forced click on
        # exactly that element is the bounded fallback.
        await locator.click(timeout=_GATE_CLICK_TIMEOUT_MS, force=True)


async def _select_gate_option(
    handle: PageHandle, plan: GatePlan,
) -> str:
    """Choose in a <select> gate; return the label actually chosen."""
    locator = handle.page.locator(plan.option_selector).first
    for candidate in plan.option_candidates:
        try:
            await locator.select_option(
                label=candidate, timeout=_GATE_CLICK_TIMEOUT_MS)
            return candidate
        except Exception:
            continue
    # No preferred label exists: first enabled, non-placeholder option,
    # read from the live DOM (the snapshot cannot list <option>s).
    chosen = await handle.page.evaluate(
        """(selector) => {
          const sel = document.querySelector(selector);
          if (!sel) return null;
          const opt = Array.from(sel.options).find(
            o => !o.disabled && o.value && o.textContent.trim());
          if (!opt) return null;
          sel.value = opt.value;
          sel.dispatchEvent(new Event('input', {bubbles: true}));
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return opt.textContent.trim();
        }""",
        plan.option_selector,
    )
    if not chosen:
        raise RuntimeError("gate select has no enabled option")
    return str(chosen)[:80]


def _gate_click_allowed(
    plan: GatePlan, *, label: str | None, is_confirm: bool,
    policy: ModePolicy | None,
) -> bool:
    """Re-classify at click time: the plan is never trusted blindly."""
    classification = classify_gate_control(
        text=label, gate_kind=plan.kind,
        known_option=not is_confirm,
    )
    if classification.action_class is not ActionClass.GATE:
        return False
    if policy is not None:
        try:
            policy.assert_action_allowed(ScanAction.CLICK_CTA)
        except PolicyViolation:
            return False
    return True


async def pass_entry_gate(
    handle: PageHandle,
    *,
    policy: ModePolicy | None = None,
    snapshot: PageSnapshot | None = None,
    max_gates: int = 3,
    target_url: str | None = None,
) -> GateOutcome:
    """Detect and pass entry gates on an already-loaded page.

    Loops because gates stack (country modal, then cookie banner).
    Never raises: a click failure or a gate that survives its plan is
    an honest ``detected=True, passed=False, reason="entry_gate"``
    outcome for coverage, not a scan crash. Only controls the pure
    planner selected *and* classify_gate_control approves are
    clicked — never login/checkout/payment/destructive, in any mode.
    """
    snap = snapshot if snapshot is not None else await _gate_snapshot(handle)
    if snap is None:
        return GateOutcome(final_snapshot=None)
    plans: list[GatePlan] = []
    steps: list[str] = []
    actions: list[dict[str, Any]] = []
    clicked_options: set[tuple[str, str]] = set()
    clicked_confirms: set[tuple[str, str]] = set()

    for _ in range(max(1, max_gates)):
        plan = detect_gate(snap)
        if plan is None:
            break
        plans.append(plan)
        if not plan.passable or not plan.option_selector:
            actions.append({**plan.to_dict(), "clicked": False})
            break
        chosen_label = plan.option_label or ""
        # Same gate again after its option was clicked (confirm button
        # only appeared/enabled after selection): do not re-click the
        # option — a toggle button would deselect it. Go straight to
        # confirm; with no confirm, repeating the click cannot help.
        repeat = (plan.kind, plan.option_selector) in clicked_options
        if repeat and plan.confirm_selector and (
                plan.kind, plan.confirm_selector) in clicked_confirms:
            actions.append({**plan.to_dict(), "clicked": False,
                            "error": "gate still present after confirm click"})
            break
        if repeat and not plan.confirm_selector:
            actions.append({**plan.to_dict(), "clicked": False,
                            "error": "gate still present after option click"})
            break
        try:
            if not repeat:
                if not _gate_click_allowed(
                        plan, label=chosen_label, is_confirm=False,
                        policy=policy):
                    actions.append({**plan.to_dict(), "clicked": False,
                                    "error": "gate click refused by policy/classifier"})
                    break
                if plan.option_tag == "select":
                    chosen_label = await _select_gate_option(handle, plan)
                else:
                    await _click_gate_selector(handle, plan.option_selector)
                clicked_options.add((plan.kind, plan.option_selector))
                await _gate_settle(handle)
                refreshed = await _gate_snapshot(handle)
                if refreshed is not None:
                    snap = refreshed
            # Confirm only if the gate is still up and the planned
            # confirm control is still there, visible and enabled —
            # an option link that navigated straight into the store
            # must not be followed by a blind confirm click.
            if plan.confirm_selector and detect_gate(snap) is not None:
                confirm_el = next(
                    (el for el in snap.elements
                     if el.selector == plan.confirm_selector
                     and el.visible and not el.disabled),
                    None)
                if confirm_el is not None and _gate_click_allowed(
                        plan, label=plan.confirm_label, is_confirm=True,
                        policy=policy):
                    clicked_confirms.add((plan.kind, plan.confirm_selector))
                    await _click_gate_selector(
                        handle, plan.confirm_selector)
                    await _gate_settle(handle)
                    refreshed = await _gate_snapshot(handle)
                    if refreshed is not None:
                        snap = refreshed
        except Exception as exc:
            actions.append({
                **plan.to_dict(), "clicked": True,
                "error": f"{type(exc).__name__}: {exc}"[:200],
            })
            break
        step = plan.repro_step_for(chosen_label) \
            if plan.kind in ("country", "language") else plan.repro_step
        if step and step not in steps:
            steps.append(step)
        actions.append({
            **plan.to_dict(), "clicked": True,
            "chosen_label": chosen_label, "repro_step": step,
        })

    # Gate choices commonly bounce to the storefront home: requesting
    # /products in a fresh context shows the country gate, choosing
    # Egypt lands on /home, and the audit would re-audit home for
    # every deep link (fingerprint dedupe then hides the real pages).
    # With the gate choice now in this context's cookies, navigate
    # back to the originally requested page and re-pass once if the
    # site re-gates. Root targets keep the landing page as-is.
    if plans and detect_gate(snap) is None and target_url:
        target_path = urlsplit(target_url).path or "/"
        current_path = urlsplit(snap.url or "").path or "/"
        if target_path not in ("", "/") and current_path != target_path:
            try:
                await handle.goto(target_url)
                await _gate_settle(handle)
                refreshed = await _gate_snapshot(handle)
                if refreshed is not None:
                    snap = refreshed
                    if detect_gate(snap) is not None:
                        again = await pass_entry_gate(
                            handle, policy=policy, snapshot=snap,
                            max_gates=max_gates)
                        plans.extend(again.plans)
                        for step in again.repro_steps:
                            if step not in steps:
                                steps.append(step)
                        actions.extend(again.actions)
                        if again.final_snapshot is not None:
                            snap = again.final_snapshot
            except Exception as exc:
                actions.append({"clicked": False, "error":
                    f"return to target after gate failed: "
                    f"{type(exc).__name__}: {exc}"[:200]})
    detected = bool(plans)
    # Passed = a gate was there and the final snapshot has none left.
    # A gate that survived its plan (or was unpassable) stays detected
    # on the final snapshot, which is exactly the coverage signal.
    passed = detected and detect_gate(snap) is None
    outcome = GateOutcome(
        detected=detected,
        passed=passed,
        plans=tuple(plans),
        repro_steps=tuple(steps) if passed or steps else (),
        reason="" if (not detected or passed) else "entry_gate",
        actions=tuple(actions),
        final_snapshot=snap,
    )
    # Duck-typed handles (tests) may not carry the gate fields.
    try:
        handle.gate_outcome = outcome
        steps_attr = getattr(handle, "gate_repro_steps", None)
        if not isinstance(steps_attr, list):
            steps_attr = []
            handle.gate_repro_steps = steps_attr
        for step in outcome.repro_steps:
            if step not in steps_attr:
                steps_attr.append(step)
    except Exception:
        pass
    return outcome
