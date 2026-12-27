"""Fixture matrix runner — proactive error hunting (2026-12-26).

Serves each fixture site on an ephemeral localhost port, runs a
full Testify scan against it, and reports coverage + verified
findings. The clean fixture is the false-positive control: any
verified finding there is a false positive to fix.

Run from backend/:
  .\\.venv\\Scripts\\python.exe -m fixtures.run_matrix [--only clean]
      [--self] [--output fixtures_results.json]

--self additionally scans Testify's own frontend at
http://localhost:3000 (must already be running).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.engine.guardrails import GuardrailConfig  # noqa: E402
from app.engine.orchestrator import run_scan  # noqa: E402
from app.engine.schemas import (  # noqa: E402
    ADVERSARIAL_PERSONAS, DESKTOP, MOBILE, PersonaName, ScanConfig,
    ScanMode)
from fixtures.sites import SITES  # noqa: E402

SECURITY_HEADERS = {
    # The fixture pages carry inline <style>/<script> by design;
    # without 'unsafe-inline' the CSP blocks the fixture's own CSS
    # and JS — the "clean" site then renders unstyled (small tap
    # targets), its form handlers never attach (console CSP errors,
    # unhandled-looking network probes) and the SPA fixture renders
    # nothing at all (blocked/near-empty). That measured our CSP,
    # not the engine. Headers still present for the security audit.
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; "
        "script-src 'unsafe-inline'; style-src 'unsafe-inline'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _handler(pages: dict[str, tuple[str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):  # quiet
            pass

        def _send(self, status: int, content_type: str, body: str):
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/search":
                self._send(200, "application/json",
                           json.dumps({"results": [{"id": 1}]}))
                return
            if path == "/api/slow-search":
                time.sleep(2.5)
                self._send(200, "application/json",
                           json.dumps({"results": [1, 2, 3]}))
                return
            page = pages.get(path)
            if page is None:
                self._send(404, "text/html; charset=utf-8",
                           "<h1>Not found</h1>")
                return
            self._send(200, page[0], page[1])

    return Handler


async def _scan(name: str, url: str, storage_root: Path) -> dict:
    config = ScanConfig(
        target_url=url,
        mode=ScanMode.SAFE_LIVE,
        personas=[*ADVERSARIAL_PERSONAS, PersonaName.UX_AUDITOR,
                  PersonaName.SECURITY_AUDITOR],
        viewports=[DESKTOP, MOBILE],
        max_pages=4,
    )
    storage_dir = storage_root / name
    before = sum(p.stat().st_size for p in storage_dir.rglob("*")
                  if p.is_file()) if storage_dir.exists() else 0
    outcome = await run_scan(
        config,
        domain_verified=False,
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        storage_dir=str(storage_dir),
        executable_path=settings.CHROMIUM_EXECUTABLE_PATH or None,
    )
    after_files = [p for p in storage_dir.rglob("*") if p.is_file()] \
        if storage_dir.exists() else []
    return {
        "fixture": name,
        "url": url,
        "status": outcome.status,
        "coverage": outcome.coverage,
        "pages_visited": outcome.pages_visited,
        "duration_ms": outcome.duration_ms,
        "health_score": outcome.health_score,
        "clarity_score": outcome.clarity_score,
        "verified_findings": [
            {"persona": f.persona.value, "title": f.title,
             "severity": f.severity.value,
             "kind": (f.evidence or {}).get("kind")}
            for f in outcome.verified_findings
        ],
        "discarded_count": len(outcome.discarded),
        "storage_bytes_delta": sum(p.stat().st_size
                                   for p in after_files) - before,
        "storage_files": len(after_files),
    }


async def _main(args: argparse.Namespace) -> int:
    names = [args.only] if args.only else list(SITES)
    storage_root = Path(settings.SCAN_STORAGE_DIR) / "fixtures"
    results = []
    for name in names:
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), _handler(SITES[name]))
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        print(f"=== fixture {name} at {url} ===", flush=True)
        try:
            result = await _scan(name, url, storage_root)
        finally:
            server.shutdown()
        results.append(result)
        print(json.dumps(result, ensure_ascii=False, indent=1),
              flush=True)
    if args.self:
        print("=== self-scan http://localhost:3000/ ===", flush=True)
        result = await _scan("self_frontend", "http://localhost:3000/",
                             storage_root)
        results.append(result)
        print(json.dumps(result, ensure_ascii=False, indent=1),
              flush=True)
    clean = next((r for r in results if r["fixture"] == "clean"), None)
    summary = {
        "results": results,
        "clean_false_positives": (
            len(clean["verified_findings"]) if clean else None),
    }
    if args.output:
        Path(args.output).write_text(
            json.dumps(summary, ensure_ascii=False, indent=1),
            encoding="utf-8")
        print(f"Wrote {args.output}")
    if clean is not None:
        print(f"CLEAN FIXTURE FALSE POSITIVES: "
              f"{len(clean['verified_findings'])}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=None)
    parser.add_argument("--self", action="store_true")
    parser.add_argument("--output", default="fixtures_results.json")
    raise SystemExit(asyncio.run(_main(parser.parse_args())))
