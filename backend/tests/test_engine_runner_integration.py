"""Integration: real Chromium against a local broken fixture page.

Skips cleanly when Playwright/Chromium is not installed. The fixture
mirrors Broken Store bugs: RTL mobile overflow, dead Apply Coupon
button, vague "Click Here" CTA, low-contrast copy, duplicate Sign Up.
Served on 127.0.0.1 and scanned through the local-demo exception
(allow_local_targets), exactly like the Broken Store demo path.
"""

import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.engine.dom import analyze_snapshot, extract_snapshot
from app.engine.guardrails import (
    GuardrailConfig,
    policy_for_mode,
    validate_target_url,
)
from app.engine.personas import PersonaContext, run_double_clicker, run_rtl_breaker
from app.engine.runner import BrowserRunner, PlaywrightNotInstalledError
from app.engine.schemas import MOBILE, ScanConfig, ScanMode

FIXTURE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Broken fixture</title>
<style>
  body { margin:0; font-family: sans-serif; background:#e5e7eb; }
  #wide { width: 900px; white-space: nowrap; background:#fff; padding:16px; }
  #low-contrast-copy { color:#c9cdd4; background:#e5e7eb; font-size:14px; }
  .btn { padding:9px 16px; }
</style></head>
<body>
  <div id="wide">لوحة مفاتيح ميكانيكية احترافية فائقة السرعة مع إضاءة خلفية مخصصة للمبرمجين المحترفين</div>
  <p id="low-contrast-copy">Exclusive hardware deals for engineering teams</p>
  <button id="signup-cta-1" class="btn" type="button" onclick="alert('one')">Sign Up</button>
  <button id="signup-cta-2" class="btn" type="button" onclick="alert('two')">Sign Up</button>
  <button id="vague-cta-btn" class="btn" type="button"
          onclick="window.scrollTo(0, 500)">Click Here</button>
  <input id="coupon-input" type="text" placeholder="Coupon code">
  <button id="apply-coupon-btn" class="btn" type="button">Apply Coupon</button>
  <img src="/hero.png">
  <div style="height:1200px"></div>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        body = FIXTURE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def fixture_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def make_ctx(url: str, tmp_path) -> tuple[PersonaContext, BrowserRunner]:
    guardrails = GuardrailConfig(allow_local_targets=True)
    target = validate_target_url(url, config=guardrails)
    assert target.is_local_demo
    config = ScanConfig(target_url=url, mode=ScanMode.SAFE_LIVE,
                        viewports=[MOBILE])
    policy = policy_for_mode(ScanMode.SAFE_LIVE, is_local_demo=True)
    runner = BrowserRunner(
        config, policy, target,
        guardrail_config=guardrails,
        storage_dir=tmp_path,
        # Environments with a system Chromium but no Playwright browser
        # download can point here; unset = Playwright's bundled build.
        executable_path=os.environ.get(
            "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or None,
    )
    ctx = PersonaContext(config=config, policy=policy, target=target,
                         runner=runner)
    return ctx, runner


async def _run_all(url: str, tmp_path):
    ctx, runner = make_ctx(url, tmp_path)
    try:
        handle = await runner.new_page(MOBILE)
        try:
            await handle.goto(url)
            await handle.page.wait_for_timeout(400)
            snapshot = await extract_snapshot(handle.page)
        finally:
            await handle.close()
        rtl = await run_rtl_breaker(ctx)
        clicker = await run_double_clicker(ctx)
        return snapshot, rtl, clicker
    finally:
        await runner.close()


def test_runner_personas_detect_fixture_bugs(fixture_url, tmp_path):
    try:
        snapshot, rtl, clicker = asyncio.run(_run_all(fixture_url, tmp_path))
    except PlaywrightNotInstalledError:
        pytest.skip("Playwright/Chromium not installed in this environment")

    # DOM static checks: vague CTA, low contrast, duplicate CTA, alt.
    kinds = {issue.kind for issue in analyze_snapshot(snapshot)}
    assert {"overflow", "vague_label", "low_contrast", "duplicate_cta",
            "missing_alt", "dead_candidate"} <= kinds
    assert snapshot.is_rtl and snapshot.has_arabic_text

    # RTL breaker: overflow finding at mobile viewport, unverified.
    overflow = [f for f in rtl.findings if "overflow" in f.title.lower()]
    assert overflow, f"rtl findings: {[f.title for f in rtl.findings]}"
    assert overflow[0].viewport == "390px"
    assert overflow[0].verified_2_of_2 is False

    # Double clicker dead-control probe: Apply Coupon does nothing.
    dead = [f for f in clicker.findings if "Dead control" in f.title]
    assert dead, f"clicker findings: {[f.title for f in clicker.findings]}"
    assert dead[0].selector == "#apply-coupon-btn"
