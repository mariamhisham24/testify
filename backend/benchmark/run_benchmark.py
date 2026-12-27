"""Run the Broken Store benchmark and print recall/precision.

Prerequisites:
  1. Demo store running:   cd demo-store && npm start   (:3001)
  2. Backend deps + Chromium installed in backend/.venv
     (playwright 1.66 + chromium already verified there).

Run from backend/:
  .\\.venv\\Scripts\\python.exe -m benchmark.run_benchmark

This harness runs the orchestrator directly (not HTTP), resets the
demo orders first, and writes benchmark/results.json. It refuses
non-localhost targets: the local-demo guardrail exception exists for
our own store, never for arbitrary sites. Results are whatever the
run actually finds — nothing here is pre-baked.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

# Allow `python benchmark/run_benchmark.py` as well as `-m`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402
from app.engine.guardrails import GuardrailConfig  # noqa: E402
from app.engine.loadtest import LoadProfile, run_load_test  # noqa: E402
from app.engine.orchestrator import run_scan  # noqa: E402
from app.engine.schemas import (  # noqa: E402
    ADVERSARIAL_PERSONAS,
    DESKTOP,
    MOBILE,
    PersonaName,
    ScanConfig,
    ScanMode,
)
from benchmark.ground_truth import (  # noqa: E402
    GROUND_TRUTH,
    match_findings,
    precision_report,
    recall_precision,
    split_genuine_nonseeded,
)

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def _check_demo_store(base_url: str) -> None:
    """Fail fast with instructions if the demo store is not up, and
    reset its in-memory orders so double-submit counts are clean."""
    try:
        health = httpx.get(f"{base_url}/health", timeout=5.0)
        health.raise_for_status()
    except httpx.HTTPError as exc:
        raise SystemExit(
            f"Broken Store is not reachable at {base_url} ({exc}).\n"
            "Start it first:  cd demo-store && npm start"
        ) from exc
    reset = httpx.post(f"{base_url}/api/orders/reset", timeout=5.0)
    reset.raise_for_status()
    print(f"Demo store OK at {base_url}; orders reset.")


async def _run(args: argparse.Namespace) -> int:
    base_url = args.base_url.rstrip("/")
    hostname = (urlsplit(base_url).hostname or "").lower()
    if hostname not in LOCAL_HOSTS:
        raise SystemExit(
            "Benchmark refuses non-localhost targets: the local-demo "
            "exception is only for our own Broken Store."
        )
    _check_demo_store(base_url)

    config = ScanConfig(
        target_url=f"{base_url}/",
        mode=ScanMode(args.mode),
        personas=[*ADVERSARIAL_PERSONAS, PersonaName.UX_AUDITOR],
        viewports=[DESKTOP, MOBILE],
        max_pages=args.max_pages,
    )

    def on_progress(event: dict) -> None:
        print(f"  [{event.get('percent', '?'):>3}%] {event.get('message', '')}")

    storage_dir = str(Path(settings.SCAN_STORAGE_DIR) / "benchmark")
    outcome = await run_scan(
        config,
        domain_verified=False,  # local demo needs no domain proof
        guardrail_config=GuardrailConfig(allow_local_targets=True),
        storage_dir=storage_dir,
        executable_path=settings.CHROMIUM_EXECUTABLE_PATH or None,
        progress=on_progress,
    )

    matches, unmatched = match_findings(outcome.verified_findings)
    recall, precision = recall_precision(
        matches, unmatched, len(outcome.verified_findings)
    )
    in_scope = [bug for bug in GROUND_TRUTH if bug.in_scope]
    out_of_scope = [bug for bug in GROUND_TRUTH if not bug.in_scope]

    print("\n=== Broken Store benchmark ===")
    print(
        f"status={outcome.status} pages={outcome.pages_visited} "
        f"requests={outcome.request_count} duration_ms={outcome.duration_ms}"
    )
    print(
        f"candidates={outcome.candidates_found} "
        f"verified={len(outcome.verified_findings)} "
        f"discarded={len(outcome.discarded)} "
        f"verification_overflow={outcome.verification_overflow_count}"
    )
    print(
        f"health_score={outcome.health_score} "
        f"clarity_score={outcome.clarity_score} "
        f"(Phase 5 formula v1, verified findings only)"
    )
    print("\nSeeded bugs (in scope):")
    for match in matches:
        mark = "DETECTED" if match.detected else "MISSED  "
        detail = f" -> {match.finding.title}" if match.finding else ""
        print(f"  [{mark}] bug {match.bug.bug_id}: {match.bug.title}{detail}")
    for bug in out_of_scope:
        print(f"  [OUT OF SCOPE] bug {bug.bug_id}: {bug.title} ({bug.notes})")
    genuine, unlabelled = split_genuine_nonseeded(unmatched)
    report = precision_report(matches, unmatched, len(outcome.verified_findings))
    if genuine:
        print("\nGenuine non-seeded findings (labelled in ground_truth):")
        for entry, finding in genuine:
            print(f"  - {entry.label} -> {finding.title}")
    if unlabelled:
        print("\nUnmatched verified findings (judge: genuine non-seeded issue or false positive):")
        for finding in unlabelled:
            print(
                f"  - [{finding.persona.value}/{finding.severity.value}] "
                f"{finding.title} ({finding.page_url} {finding.selector or ''})"
            )
    if outcome.discarded:
        print("\nDiscarded by 2/2 verification:")
        for discarded in outcome.discarded:
            print(
                f"  - [{discarded.finding.persona.value}] {discarded.finding.title}: "
                f"{discarded.discarded_reason}"
            )
    detected = sum(1 for match in matches if match.detected)
    print(
        f"\nRecall:    {detected}/{len(in_scope)} = {recall:.0%} "
        "(in-scope seeded bugs)"
    )
    print(
        f"Precision: {detected}/{len(outcome.verified_findings)} = {precision:.0%} "
        "(against the seeded set; headline number)"
    )
    print(
        f"Precision incl. labelled genuine non-seeded: "
        f"{detected + report['genuine_nonseeded']}/"
        f"{len(outcome.verified_findings)} = "
        f"{report['precision_incl_genuine']:.0%}"
    )
    print(f"Gate target: recall all {len(in_scope)} in-scope seeded "
          "(bug 10 load is separate), zero unverified findings.")

    load_section = None
    if args.with_load:
        # Bug 10 gate: demo /api/heavy-catalog errors past 10
        # concurrent requests. Small/fast profile; default
        # benchmark (without this flag) is unchanged so the 9/9
        # Phase 4 gate stays comparable.
        print("\n--- Load test (bug 10) ---")
        load_result = await run_load_test(
            base_url,
            domain_verified=False,
            is_local_demo=True,
            profile=LoadProfile(
                kind="ramp",
                steps=(5, 10, 15, 20),
                step_duration_s=3.0,
                paths=("/api/heavy-catalog",),
                max_total_requests=5_000,
            ),
            guardrail_config=GuardrailConfig(allow_local_targets=True),
        )
        for step in load_result.steps:
            print(
                f"  {step.vus:>3} VU: requests={step.requests} "
                f"errors={step.errors} error_rate={step.error_rate:.1%} "
                f"p95={step.p95_ms if step.p95_ms is None else round(step.p95_ms)}ms "
                f"throughput={step.throughput_rps:.1f} rps"
                + (" ABORTED" if step.aborted else "")
            )
        bug10_detected = (
            load_result.crossed_threshold
            and load_result.breaking_point_vus is not None
            and load_result.breaking_point_vus <= 10
        )
        print(f"  verdict: {load_result.verdict}")
        print(
            f"  bug 10: {'DETECTED' if bug10_detected else 'MISSED'} "
            f"(breaking_point={load_result.breaking_point_vus} VU, "
            "demo limit is 10 concurrent)"
        )
        overall_detected = detected + (1 if bug10_detected else 0)
        total_seeded = len(in_scope) + 1
        print(
            f"  Overall recall incl. load: {overall_detected}/"
            f"{total_seeded} = {overall_detected / total_seeded:.0%}"
        )
        load_section = {
            "bug10_detected": bug10_detected,
            "overall_recall_incl_load": overall_detected / (len(in_scope) + 1),
            **load_result.to_dict(),
        }

    bench_storage = Path(storage_dir)
    storage_files = [p for p in bench_storage.rglob("*") if p.is_file()] \
        if bench_storage.is_dir() else []
    results = {
        "storage_bytes_total_in_bench_dir": sum(
            p.stat().st_size for p in storage_files),
        "storage_files_total_in_bench_dir": len(storage_files),
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "mode": args.mode,
        "outcome": outcome.summary_dict(),
        "recall": recall,
        "precision_vs_seeded": precision,
        "precision_incl_genuine_nonseeded": report["precision_incl_genuine"],
        "genuine_nonseeded": [
            {"label": entry.label,
             "finding": finding.model_dump(mode="json")}
            for entry, finding in genuine
        ],
        "bugs": [
            {
                "bug_id": match.bug.bug_id,
                "title": match.bug.title,
                "detected": match.detected,
                "matched_finding": (
                    match.finding.model_dump(mode="json") if match.finding else None
                ),
            }
            for match in matches
        ],
        "out_of_scope_bug_ids": [bug.bug_id for bug in out_of_scope],
        "unmatched_verified": [
            finding.model_dump(mode="json") for finding in unmatched
        ],
        "discarded": [
            {
                "persona": d.finding.persona.value,
                "title": d.finding.title,
                "reproductions": d.reproductions,
                "reason": d.discarded_reason,
            }
            for d in outcome.discarded
        ],
        "persona_errors": {
            result.persona.value: result.errors
            for result in outcome.persona_results
            if result.errors
        },
        # Transparency trace: what each persona considered/clicked/
        # observed. If a bug is missed again, this shows exactly
        # where the persona diverged from the demo DOM.
        "persona_debug": outcome.persona_debug_dict(),
        "load_test": load_section,
    }
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {output_path}")

    if args.pdf:
        # Phase 6: real customer report from this exact outcome.
        # Written after results.json so a PDF failure can never mask
        # the benchmark numbers above.
        from app.report.data import report_from_outcome
        from app.report.exports import (
            combined_issues_markdown,
            playwright_script,
        )
        from app.report.pdf import generate_report_pdf

        report = report_from_outcome(outcome, load_section=load_section)
        storage_root = Path(settings.SCAN_STORAGE_DIR)
        pdf_path = storage_root.parent / "benchmark-report.pdf"
        import tempfile

        with tempfile.TemporaryDirectory(
                prefix="testify-benchmark-") as tmp:
            info = generate_report_pdf(
                report,
                pdf_path,
                storage_root=storage_root,
                annotate_dir=Path(tmp) / "annotated",
            )
        issues_path = storage_root.parent / "benchmark-issues.md"
        issues_path.write_text(
            combined_issues_markdown(report), encoding="utf-8")
        print(
            f"PDF report: {info['path']} "
            f"({info['pages']} pages, {info['size_bytes']} bytes, "
            f"{info['annotated_screenshots']} annotated screenshot(s))"
        )
        print(f"GitHub issues export: {issues_path}")
        if report["findings"]:
            script_path = storage_root.parent / "benchmark-first-finding.spec.ts"
            script_path.write_text(
                playwright_script(
                    report["findings"][0],
                    target_url=report.get("target_url")),
                encoding="utf-8")
            print(f"Playwright sample: {script_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:3001")
    parser.add_argument(
        "--mode", default="safe_live", choices=["safe_live", "full_chaos"]
    )
    parser.add_argument("--max-pages", type=int, default=3)
    parser.add_argument(
        "--with-load",
        action="store_true",
        help="also run the Phase 5 load test against the demo "
        "/api/heavy-catalog endpoint (bug 10); default off so the "
        "9/9 gate stays comparable",
    )
    parser.add_argument(
        "--pdf",
        action="store_true",
        help="also generate the Phase 6 PDF report + exports into "
        "backend/storage/ (benchmark-report.pdf); combine with "
        "--with-load for the full 10/10 report",
    )
    parser.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parent / "results.json"),
    )
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
