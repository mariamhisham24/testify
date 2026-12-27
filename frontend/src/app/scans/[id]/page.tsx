"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CopyButton,
  CoverageChip,
  ErrorBox,
  ModeChip,
  PERSONAS,
  PageShell,
  ScoreCard,
  SeverityChip,
  StatusChip,
  btnGhost,
  btnSmall,
  cardCls,
  personaLabel,
} from "@/components/ui";
import {
  ApiError,
  coverageOf,
  downloadFile,
  getToken,
  scansApi,
  type ReportFinding,
  type RequirementCoverage,
  type Scan,
  type ScanReport,
} from "@/lib/api";
import { RequireAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";

const TERMINAL = ["completed", "partial_timeout", "failed"];
const SEVERITIES = ["critical", "high", "medium", "low", "info"];

/** Flatten scoring breakdown into human lines (mirrors the PDF). */
function breakdownLines(
  breakdown: Record<string, unknown> | undefined,
  loadMeasured: boolean,
  arabic: boolean,
): string[] {
  const lines: string[] = [];
  if (!breakdown || typeof breakdown !== "object") return lines;
  for (const scoreName of ["health", "clarity"] as const) {
    const section = breakdown[scoreName] as Record<string, unknown> | undefined;
    if (!section || typeof section !== "object") continue;
    const deductions = (section.deductions ?? {}) as Record<string, unknown>;
    for (const [category, detail] of Object.entries(deductions)) {
      if (!detail || typeof detail !== "object") continue;
      const d = detail as Record<string, unknown>;
      const deduction = Number(d.deduction ?? d.total);
      if (!Number.isFinite(deduction) || deduction === 0) continue;
      const count = d.findings ?? d.count ?? "?";
      const cap = Number(d.cap);
      const capNote = Number.isFinite(cap) && cap > 0 ? `, cap ${cap}` : "";
      if (arabic) {
        const names: Record<string, string> = {
          functional: "الوظائف", rtl: "اتجاه العرض", network: "الشبكة",
          security: "الأمان", ux: "تجربة المستخدم", accessibility: "إمكانية الوصول",
        };
        const arNum = (v: unknown) => String(v).replace(/[0-9]/g, (d) => "٠١٢٣٤٥٦٧٨٩"[Number(d)]);
        lines.push(`${scoreName === "health" ? "الصحة" : "الوضوح"} · ${names[category] ?? category} · خصم ${arNum(deduction)} نقطة عن ${arNum(count)} مشكلات مؤكدة${cap > 0 ? `، بحد أقصى ${arNum(cap)}` : ""}`);
        continue;
      }
      lines.push(
        `${scoreName === "health" ? "Health" : "Clarity"} −${deduction} · ${category} (${count} verified, diminishing returns${capNote})`,
      );
    }
  }
  const load = breakdown.load as Record<string, unknown> | undefined;
  if (load && load.tested === false && !loadMeasured) {
    lines.push(arabic ? "لم تُقس قدرة التحمّل لأن اختبار الضغط لم يُنفّذ. لم تُخصم نقاط بسببه." : "Load resilience unmeasured (no load test ran); no deduction taken, and none claimed.");
  }
  return lines;
}

function evidenceEntries(evidence: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(evidence ?? {})
    .filter(([key]) => !["bbox", "bboxes", "page_url"].includes(key))
    .slice(0, 14)
    .map(([key, value]) => {
      const rendered =
        typeof value === "string" ? value : JSON.stringify(value);
      return [key, (rendered ?? "").slice(0, 400)] as [string, string];
    })
    .filter(([, value]) => value.length > 0);
}


function LivePanel({ scan }: { scan: Scan }) {
  const { t, fmtNum } = useI18n();
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const urlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function fetchFrame() {
      try {
        const token = getToken();
        const res = await fetch(`/api/scans/${scan.id}/live-frame`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          cache: "no-store",
        });
        if (!res.ok || cancelled) return;
        const blob = await res.blob();
        if (cancelled) return;
        const url = URL.createObjectURL(blob);
        if (urlRef.current) URL.revokeObjectURL(urlRef.current);
        urlRef.current = url;
        setFrameUrl(url);
      } catch {
        // Best-effort: keep the last frame / placeholder.
      }
    }
    void fetchFrame();
    const frameTimer = window.setInterval(fetchFrame, 2000);
    const clockTimer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      cancelled = true;
      window.clearInterval(frameTimer);
      window.clearInterval(clockTimer);
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    };
  }, [scan.id]);

  const started = scan.created_at ? Date.parse(scan.created_at) : now;
  const elapsed = Math.max(0, Math.floor((now - started) / 1000));
  const mm = String(Math.floor(elapsed / 60)).padStart(2, "0");
  const ss = String(elapsed % 60).padStart(2, "0");
  const live = scan.live;

  return (
    <div className="mt-6 overflow-hidden rounded-xl border border-border bg-bg">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-raised/60 px-4 py-2.5 text-[13px]">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-fail px-2 py-0.5 font-mono text-[11px] font-bold text-white">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white motion-reduce:animate-none" aria-hidden />
          {t("live.badge")}
        </span>
        <span className="font-medium text-fg">{t("live.title")}</span>
        <span className="tnum ms-auto font-mono text-xs text-muted" dir="ltr">
          {mm}:{ss} {t("live.elapsed")}
        </span>
      </div>
      {frameUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={frameUrl}
          alt={t("live.title")}
          className="block aspect-[16/10] w-full object-cover object-top"
        />
      ) : (
        <div className="skeleton flex aspect-[16/10] w-full items-center justify-center text-sm text-muted">
          {t("live.waiting")}
        </div>
      )}
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5 font-mono text-[12px] text-muted">
        {live?.stage && <span dir="ltr">{live.stage}</span>}
        {live?.persona && (
          <span className="font-semibold text-accent-text">
            {personaLabel(live.persona, t)}
          </span>
        )}
        {live?.page && (
          <span className="min-w-0 truncate" dir="ltr">{live.page}</span>
        )}
        {live?.frame != null && (
          <span className="tnum ms-auto" dir="ltr">#{fmtNum(live.frame)}</span>
        )}
      </p>
    </div>
  );
}

type CitationKind = "standard" | "your_doc" | "template";

/** Explicit citation_source wins; older scans lack it, so infer
 *  from the citation text. Unknown -> no chip (never guess a label
 *  we can't support). */
function citationKind(finding: ReportFinding): CitationKind | null {
  const explicit = finding.citation_source;
  if (explicit === "standard" || explicit === "your_doc" || explicit === "template") {
    return explicit;
  }
  const text = finding.rag_citation ?? "";
  if (/\byour (doc|document|requirements?|prd)\b|uploaded (doc|document|requirements?)|مستندك|متطلباتك/i.test(text)) {
    return "your_doc";
  }
  if (/\btemplate\b|قالب إصلاح/i.test(text)) return "template";
  if (/wcag|nielsen|section 508|en 301|\biso\b|aria|\brtl\b|guideline|standard|heuristic|معيار/i.test(text)) {
    return "standard";
  }
  return null;
}

const citationChipStyles: Record<CitationKind, string> = {
  standard: "border-info/40 bg-info/10 text-info",
  your_doc: "border-accent-text/50 bg-accent/15 text-accent-text",
  template: "border-border-strong bg-raised text-muted",
};

function CitationChip({ kind }: { kind: CitationKind }) {
  const { t } = useI18n();
  const label =
    kind === "your_doc"
      ? t("citation.yourDoc")
      : kind === "template"
        ? t("citation.template")
        : t("citation.standard");
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${citationChipStyles[kind]}`}
    >
      {label}
    </span>
  );
}

/** Vision suggestions arrive as loose records; keep only ones with
 *  actual text so the section never renders empty shells. */
function normalizeSuggestions(
  raw: Array<Record<string, unknown>>,
): Array<{ title: string; detail: string }> {
  const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");
  return raw
    .map((s) => {
      const title = str(s.title) || str(s.suggestion) || str(s.text);
      const detail = str(s.detail) || str(s.description);
      return title
        ? { title, detail: detail === title ? "" : detail }
        : { title: detail, detail: "" };
    })
    .filter((s) => s.title.length > 0);
}


/** PRD coverage, prominent: counts first, then every requirement
 *  with its status and the verbatim PRD quote it came from.
 *  Not tested is shown as not tested — never dressed as a pass. */
function RequirementCoverageSection({ coverage }: { coverage: RequirementCoverage }) {
  const { t, fmtNum } = useI18n();
  const criteria = coverage.criteria ?? [];
  const counts = {
    pass: coverage.counts?.pass ?? criteria.filter((c) => c.status === "pass").length,
    fail: coverage.counts?.fail ?? criteria.filter((c) => c.status === "fail").length,
    not_tested:
      coverage.counts?.not_tested ??
      criteria.filter((c) => c.status !== "pass" && c.status !== "fail").length,
  };
  const total = coverage.total || criteria.length;
  const pct = (n: number) => (total > 0 ? `${(n / total) * 100}%` : "0%");
  const statusMeta = (status: string) =>
    status === "pass"
      ? { label: t("detail.requirements.pass"), cls: "border-pass/50 bg-pass/10 text-pass", mark: "M3 8.5 6.5 12 13 4" }
      : status === "fail"
        ? { label: t("detail.requirements.fail"), cls: "border-fail/50 bg-fail/10 text-fail", mark: "M4 4l8 8M12 4l-8 8" }
        : { label: t("detail.requirements.notTested"), cls: "border-border-strong bg-raised text-muted", mark: "M3 8h10" };
  return (
    <section
      aria-labelledby="prd-coverage-title"
      className="mt-6 overflow-hidden rounded-xl border-2 border-accent-text/40 bg-surface shadow-[0_16px_40px_-28px_rgb(22_24_29/0.5)]"
    >
      <div className="border-b border-border bg-accent/5 px-5 py-4 dark:bg-accent/10 sm:px-6">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="prd-coverage-title" className="text-lg font-semibold tracking-tight text-fg">
            {t("detail.requirements.title")}
          </h2>
          <span className="rounded-full border border-accent-text/40 bg-surface px-2.5 py-0.5 font-mono text-[11px] font-semibold text-accent-text">
            PRD{coverage.prd_title ? ` · ${coverage.prd_title}` : ""}
          </span>
          {total > 0 && (
            <span className="tnum ms-auto font-mono text-sm font-semibold text-fg">
              {fmtNum(counts.pass)}/{fmtNum(total)}
            </span>
          )}
        </div>
        <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-muted">
          {t("detail.requirements.sub")}
        </p>
        {total > 0 && (
          <>
            <div
              className="mt-4 flex h-2.5 overflow-hidden rounded-full bg-border"
              role="img"
              aria-label={`${t("detail.requirements.pass")} ${fmtNum(counts.pass)} · ${t("detail.requirements.fail")} ${fmtNum(counts.fail)} · ${t("detail.requirements.notTested")} ${fmtNum(counts.not_tested)}`}
            >
              <div className="bar-grow h-full bg-pass" style={{ width: pct(counts.pass) }} />
              <div className="bar-grow h-full bg-fail" style={{ width: pct(counts.fail) }} />
              <div className="bar-grow h-full bg-border-strong" style={{ width: pct(counts.not_tested) }} />
            </div>
            <dl className="mt-4 grid grid-cols-3 gap-3">
              {(
                [
                  ["pass", counts.pass, "text-pass"],
                  ["fail", counts.fail, "text-fail"],
                  ["not_tested", counts.not_tested, "text-muted"],
                ] as const
              ).map(([key, n, cls]) => (
                <div key={key} className="rounded-lg border border-border bg-bg px-4 py-3">
                  <dd className={`tnum text-2xl font-semibold ${cls}`}>{fmtNum(n)}</dd>
                  <dt className="mt-0.5 text-[12.5px] font-medium text-muted">
                    {key === "pass"
                      ? t("detail.requirements.pass")
                      : key === "fail"
                        ? t("detail.requirements.fail")
                        : t("detail.requirements.notTested")}
                  </dt>
                </div>
              ))}
            </dl>
          </>
        )}
      </div>
      {criteria.length === 0 ? (
        <p className="px-5 py-4 text-sm leading-relaxed text-muted sm:px-6">
          {t("detail.requirements.empty")}
        </p>
      ) : (
        <ul className="divide-y divide-border px-5 sm:px-6">
          {criteria.map((criterion) => {
            const meta = statusMeta(criterion.status);
            const quote =
              criterion.source_quote ?? criterion.quote ?? criterion.prd_quote ?? criterion.source;
            const evidence = criterion.evidence ?? criterion.check;
            return (
              <li key={criterion.id} className="py-4">
                <p className="flex flex-wrap items-start gap-2.5">
                  <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${meta.cls}`}>
                    <svg width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden>
                      <path d={meta.mark} stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                    {meta.label}
                  </span>
                  <span className="min-w-0 flex-1 text-sm font-medium leading-relaxed text-fg" dir="auto">
                    {criterion.text}
                  </span>
                </p>
                {quote && quote.trim() && quote.trim() !== criterion.text.trim() && (
                  <figure className="mt-2.5 ms-1">
                    <figcaption className="micro-label text-faint">
                      {t("detail.requirements.source")}
                    </figcaption>
                    <blockquote
                      className="mt-1 border-s-2 border-accent-text/60 ps-3 text-sm leading-relaxed text-muted"
                      dir="auto"
                    >
                      {quote}
                    </blockquote>
                  </figure>
                )}
                {evidence && (
                  <p className="mt-2 text-[12.5px] leading-relaxed text-muted" dir="auto">
                    <span className="font-semibold text-fg">{t("detail.requirements.evidence")}: </span>
                    {evidence}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function FindingCard({
  finding,
  scanId,
  onDownloadError,
}: {
  finding: ReportFinding;
  scanId: string;
  onDownloadError: (msg: string) => void;
}) {
  const { t, lang } = useI18n();
  const [busy, setBusy] = useState<string | null>(null);
  const evidence = evidenceEntries(finding.evidence);
  const citeKind = citationKind(finding);
  const bugId = finding.id;

  async function dl(path: string, filename: string, key: string) {
    setBusy(key);
    try {
      await downloadFile(path, filename);
    } catch (err) {
      onDownloadError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <details className={`${cardCls} group overflow-hidden`}>
      <summary className="flex cursor-pointer list-none items-start gap-3 px-5 py-4 transition hover:bg-raised/60 [&::-webkit-details-marker]:hidden">
        <SeverityChip severity={finding.severity} />
        <span className="min-w-0 flex-1">
          <span className="block break-words font-medium leading-snug text-fg" dir="auto">
            {lang === "ar" ? finding.title_ar || finding.title : finding.title}
          </span>
          <span className="mt-1 block font-mono text-[11px] text-faint">
            {personaLabel(finding.persona, t)} · {lang === "ar" ? finding.category_ar || finding.category : finding.category} · {lang === "ar" ? finding.viewport.replace("desktop", "حاسوب").replace("mobile", "هاتف").replace("tablet", "جهاز لوحي").replace("px", " بكسل").replace(/[0-9]/g, (d) => "٠١٢٣٤٥٦٧٨٩"[Number(d)]) : finding.viewport} · {lang === "ar" ? "مؤكد ٢/٢" : "VERIFIED 2/2"}
          </span>
        </span>
        <svg
          width="16"
          height="16"
          viewBox="0 0 16 16"
          className="mt-1 shrink-0 text-muted transition-transform group-open:rotate-180"
          aria-hidden
        >
          <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </summary>
      <div className="space-y-5 border-t border-border px-5 py-5">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          {finding.page_url && (
            <div className="min-w-0">
              <dt className="micro-label text-faint">
                {t("detail.page")}
              </dt>
              <dd className="mt-1 break-all font-mono text-[13px] text-muted" dir="ltr">
                {finding.page_url}
              </dd>
            </div>
          )}
          {finding.selector && (
            <div className="min-w-0">
              <dt className="micro-label text-faint">
                {t("detail.selector")}
              </dt>
              <dd className="mt-1 break-all font-mono text-[13px] text-muted" dir="ltr">
                {finding.selector}
              </dd>
            </div>
          )}
        </dl>

        {finding.repro_steps.length > 0 && (
          <div>
            <h4 className="text-sm font-semibold text-fg">{t("detail.repro")}</h4>
            {lang === "ar" && <p className="mt-1 text-xs text-muted">الخطوات والأدلة التالية محفوظة بلغتها الأصلية لتطابق ما ظهر أثناء الفحص.</p>}
            <ol className="mt-2 list-decimal space-y-1.5 ps-5 text-sm leading-relaxed text-muted">
              {finding.repro_steps.map((step, i) => (
                <li key={i} className="break-words" dir="auto">
                  {step}
                </li>
              ))}
            </ol>
          </div>
        )}

        {evidence.length > 0 && (
          <div>
            <h4 className="text-sm font-semibold text-fg">{t("detail.evidence")}</h4>
            <dl className="mt-2 space-y-1.5 rounded-lg border border-border bg-bg p-4 font-mono text-[12.5px] leading-relaxed">
              {evidence.map(([key, value]) => (
                <div key={key} className="flex min-w-0 flex-wrap gap-x-2" dir="ltr">
                  <dt className="shrink-0 text-faint">{key}:</dt>
                  <dd className="min-w-0 break-all text-muted">{value}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        {(finding.rag_citation || citeKind) && (
          <div>
            <h4 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-fg">
              {t("detail.citation")}
              {citeKind && <CitationChip kind={citeKind} />}
            </h4>
            {finding.rag_citation && (
              <p className="mt-1.5 break-words text-sm leading-relaxed text-muted" dir="auto">
                {finding.rag_citation}
              </p>
            )}
          </div>
        )}

        {finding.fix_snippet && (
          <div>
            <div className="flex items-center justify-between gap-3">
              <h4 className="text-sm font-semibold text-fg">{t("detail.fix")}</h4>
              <CopyButton text={finding.fix_snippet} />
            </div>
            <pre
              dir="ltr"
              className="mt-2 max-h-72 overflow-auto rounded-lg border border-border bg-bg p-4 text-start font-mono text-[12.5px] leading-relaxed text-muted"
            >
              {finding.fix_snippet}
            </pre>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
          {bugId && (
            <>
              <button
                type="button"
                disabled={busy !== null}
                className={btnSmall}
                onClick={() =>
                  dl(
                    `/api/scans/${scanId}/bugs/${bugId}/playwright.ts`,
                    `testify-${bugId.slice(0, 8)}.spec.ts`,
                    "pw",
                  )
                }
              >
                {busy === "pw" ? t("common.loading") : t("detail.dl.playwright")}
              </button>
              <button
                type="button"
                disabled={busy !== null}
                className={btnSmall}
                onClick={() =>
                  dl(
                    `/api/scans/${scanId}/bugs/${bugId}/issue.md`,
                    `testify-issue-${bugId.slice(0, 8)}.md`,
                    "issue",
                  )
                }
              >
                {busy === "issue" ? t("common.loading") : t("detail.dl.issue")}
              </button>
            </>
          )}
          <span className="text-[13px] text-faint">{t("detail.screenshotNote")}</span>
        </div>
      </div>
    </details>
  );
}

function ScanDetailInner() {
  const { t, lang, fmtNum, fmtDate, fmtPct } = useI18n();
  const params = useParams<{ id: string }>();
  const scanId = params.id;
  const [scan, setScan] = useState<Scan | null>(null);
  const [report, setReport] = useState<ScanReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [busyDl, setBusyDl] = useState<string | null>(null);
  const [severityFilter, setSeverityFilter] = useState("all");
  const [personaFilter, setPersonaFilter] = useState("all");
  const reportFetched = useRef(false);

  const loadScan = useCallback(async () => {
    const data = await scansApi.get(scanId);
    setScan(data);
    return data;
  }, [scanId]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    async function tick() {
      try {
        const data = await loadScan();
        if (cancelled) return;
        if (!TERMINAL.includes(data.status)) {
          timer = window.setTimeout(tick, 2500);
        } else if (data.status !== "failed" && !reportFetched.current) {
          reportFetched.current = true;
          try {
            const rep = await scansApi.report(scanId);
            if (!cancelled) setReport(rep);
          } catch {
            // Fall back to scan.bugs below; downloads still work.
          }
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : t("common.error"));
        }
      }
    }
    void tick();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadScan, scanId]);

  const findings: ReportFinding[] = useMemo(() => {
    if (report) return report.findings;
    return (scan?.bugs ?? []).map((bug) => ({
      id: bug.id,
      persona: bug.persona,
      title: bug.title,
      severity: bug.severity,
      category: bug.category,
      viewport: bug.viewport,
      page_url: null,
      selector: null,
      repro_steps: bug.repro_steps,
      evidence: {},
      rag_citation: bug.rag_citation,
      citation_source: bug.citation_source ?? null,
      fix_snippet: bug.fix_snippet,
      screenshot_path: bug.screenshot_path,
      annotated_screenshot_path: null,
      verified_2_of_2: bug.verified_2_of_2,
    }));
  }, [report, scan]);

  const filtered = findings.filter(
    (f) =>
      (severityFilter === "all" || f.severity === severityFilter) &&
      (personaFilter === "all" || f.persona === personaFilter),
  );

  async function dl(path: string, filename: string, key: string) {
    setBusyDl(key);
    setDownloadError(null);
    try {
      await downloadFile(path, filename);
    } catch (err) {
      setDownloadError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusyDl(null);
    }
  }

  if (error && !scan) {
    return (
      <PageShell>
        <ErrorBox message={error} />
        <Link href="/dashboard" className={`${btnGhost} mt-4`}>
          {t("detail.back")}
        </Link>
      </PageShell>
    );
  }

  if (!scan) {
    return (
      <PageShell>
        <div aria-busy="true" className="space-y-4">
          <div className="skeleton h-9 w-72 max-w-full rounded-md" />
          <div className="skeleton h-44 rounded-xl border border-border" />
          <div className="skeleton h-44 rounded-xl border border-border" />
        </div>
      </PageShell>
    );
  }

  const running = !TERMINAL.includes(scan.status);
  const percent = Math.max(
    0,
    Math.min(100, scan.progress?.percent ?? (scan.status === "queued" ? 2 : 10)),
  );
  const coverage = coverageOf(report, scan);
  // entry_gate can arrive as reason / blocked_reason / verdict.
  const entryGate = [coverage?.reason, coverage?.blocked_reason, coverage?.verdict].some(
    (v) => typeof v === "string" && /entry[_\s-]?gate/i.test(v),
  );
  const discoveryCapped = [coverage?.reason, coverage?.blocked_reason].some(
    (v) => typeof v === "string" && /discovery[_\s-]?capped/i.test(v),
  ) || coverage?.discovery_capped === true;
  const coverageRaw = coverage?.blocked_reason ?? coverage?.verdict ?? null;
  const coverageNotice =
    coverageRaw === "credentials_unavailable" ? t("coverage.accountUnavailable")
    : coverageRaw === "login_failed" ? t("coverage.loginFailed")
    : coverageRaw === "request_budget" ? t("coverage.requestBudget")
    : null;
  // Human sentence -> show it. Bare machine code (unknown reason)
  // -> hide it; the generic banner copy already covers it.
  const coverageDetail =
    !entryGate && !discoveryCapped && coverageRaw && !/^[a-z][a-z0-9]*(_[a-z0-9]+)+$/i.test(coverageRaw.trim())
      ? coverageRaw
      : null;
  const lines = breakdownLines(report?.score_breakdown, Boolean(report?.load), lang === "ar");
  const load = report?.load ?? null;
  const suggestions = normalizeSuggestions(report?.unverified_suggestions ?? []);

  return (
    <PageShell>
      <Link
        href="/dashboard"
        className="text-sm font-medium text-accent-text underline-offset-4 hover:underline"
      >
        ← {t("detail.back")}
      </Link>

      <div className="mt-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="break-all text-2xl font-semibold tracking-tight text-fg" dir="ltr">
            {scan.target_url}
          </h1>
          <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
            <StatusChip status={scan.status} />
            <ModeChip mode={scan.mode} />
            <span>{fmtDate(scan.created_at)}</span>
          </p>
        </div>
        {!running && scan.status !== "failed" && (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busyDl !== null}
              className={btnSmall}
              onClick={() => dl(`/api/scans/${scanId}/report.pdf?lang=${lang}`, `testify-report-${scanId.slice(0, 8)}.pdf`, "pdf")}
            >
              {busyDl === "pdf" ? t("common.loading") : t("detail.dl.pdf")}
            </button>
            <button
              type="button"
              disabled={busyDl !== null}
              className={btnSmall}
              onClick={() => dl(`/api/scans/${scanId}/issues.md`, `testify-issues-${scanId.slice(0, 8)}.md`, "issues")}
            >
              {busyDl === "issues" ? t("common.loading") : t("detail.dl.issues")}
            </button>
            <button
              type="button"
              disabled={busyDl !== null}
              className={btnSmall}
              onClick={() => dl(`/api/scans/${scanId}/export.json`, `testify-scan-${scanId.slice(0, 8)}.json`, "json")}
            >
              {busyDl === "json" ? t("common.loading") : t("detail.dl.json")}
            </button>
          </div>
        )}
      </div>

      {downloadError && (
        <div className="mt-5">
          <ErrorBox message={downloadError} />
        </div>
      )}

      {running && (
        <section className={`${cardCls} mt-8 p-6 sm:p-8`} aria-live="polite">
          <h2 className="text-lg font-semibold text-fg">{t("detail.running.title")}</h2>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted">
            {scan.status === "queued" ? t("detail.queued") : t("detail.running.body")}
          </p>
          <div
            className="mt-6 h-2.5 overflow-hidden rounded-full bg-border"
            role="progressbar"
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div
              className="progress-stripes h-full rounded-full bg-accent transition-[width] duration-700"
              style={{ width: `${percent}%` }}
            />
          </div>
          <p className="mt-3 flex flex-wrap items-center gap-x-3 font-mono text-[13px] text-muted">
            <span className="tnum font-semibold text-fg">{fmtNum(percent)}%</span>
            {scan.progress?.message && <span dir="auto">{scan.progress.message}</span>}
            {scan.progress?.stage && (
              <span className="text-faint" dir="ltr">
                {scan.progress.stage}
              </span>
            )}
          </p>
          <LivePanel scan={scan} />
          <p className="mt-6 flex items-center gap-3 text-[13px] text-muted">
            <span className="flex items-end gap-1.5" aria-hidden>
              {["bg-pass", "bg-info", "bg-warn", "bg-fail", "bg-accent-text"].map(
                (cls, i) => (
                  <span
                    key={cls}
                    className={`persona-dot h-2.5 w-2.5 rounded-full ${cls}`}
                    style={{ "--dot-delay": `${i * 160}ms` } as React.CSSProperties}
                  />
                ),
              )}
            </span>
            {t("detail.personasWorking")} · {(scan.checks_config?.personas ?? []).map((name) => personaLabel(name, t)).join(" · ")}
          </p>
        </section>
      )}

      {scan.status === "failed" && (
        <section className={`${cardCls} mt-8 p-6 sm:p-8`}>
          <h2 className="text-lg font-semibold text-fg">{t("detail.failed.title")}</h2>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted">
            {t("detail.failed.body")}
          </p>
          {lang !== "ar" && scan.summary_verdict && (
            <p className="mt-3 break-words text-sm text-muted" dir="auto">
              {scan.summary_verdict}
            </p>
          )}
          <Link href="/scans/new" className={`${btnGhost} mt-6`}>
            {t("nav.newScan")}
          </Link>
        </section>
      )}

      {!running && scan.status !== "failed" && (
        <>
          {(report?.internal_test || scan.checks_config?.is_local_demo) && scan.mode === "safe_live" && (
            <p className="mt-4 max-w-3xl rounded-lg border border-info/40 bg-info/5 p-4 text-sm leading-relaxed">
              {lang === "ar"
                ? "دي بيئة تجريبية معزولة، فمسموح هنا نبعت فورمز ونعمل ضغط. Safe Live ما بيعملش كده على المواقع العامة."
                : "Isolated test environment. Form submissions and load tests are permitted here as an exception. Safe Live excludes both on public sites."}
            </p>
          )}
          {coverage && (
            <div
              role="alert"
              className="mt-6 max-w-3xl rounded-xl border-2 border-warn/60 bg-warn/10 px-5 py-4"
            >
              <p className="flex flex-wrap items-center gap-2 font-semibold text-fg">
                {t("coverage.title")}
                <CoverageChip coverage={coverage} />
              </p>
              <p className="mt-1.5 text-sm leading-relaxed text-muted">
                {coverageNotice ?? (entryGate
                  ? t("coverage.entryGate")
                  : discoveryCapped
                    ? t("coverage.discoveryCapped")
                    : t("coverage.body"))}
                {coverage.pages_audited != null &&
                  coverage.pages_attempted != null &&
                  ` ${t("coverage.pages")
                    .replace("{a}", fmtNum(coverage.pages_audited))
                    .replace("{b}", fmtNum(coverage.pages_attempted))}.`}
              </p>
              {coverage.level === "blocked" && scan.credit_refunded && (
                <p className="mt-1.5 text-sm font-semibold text-fg">
                  {t("coverage.refunded")}
                </p>
              )}
              {coverage.blocked_pages?.some((p) => p.reason === "http_404") && (
                <p className="mt-2 text-sm text-muted">
                  {lang === "ar" ? "في صفحة رجعت ٤٠٤ — مش موجودة." : "A page returned HTTP 404 (not found)."}
                </p>
              )}
              {coverageDetail && lang !== "ar" && (
                <p className="mt-1 break-words font-mono text-[12px] text-faint" dir="auto">
                  {coverageDetail}
                </p>
              )}
            </div>
          )}
          <p className="mt-6 max-w-3xl rounded-xl border border-accent-text/30 bg-accent/10 px-5 py-4 text-[15px] font-medium leading-relaxed text-fg">
            {(report?.counts.total ?? findings.length) === 0
              ? t("detail.plain.clean")
              : load?.breaking_point_vus != null
                ? t("detail.plain.withLoad")
                    .replace("{x}", fmtNum(load.breaking_point_vus))
                    .replace("{n}", fmtNum(report?.counts.total ?? findings.length))
                    .replace(
                      "{m}",
                      fmtNum(report?.counts.instances ?? report?.counts.total ?? findings.length),
                    )
                : t("detail.plain.noLoad")
                    .replace(
                      "{n}",
                      fmtNum(report?.counts.total ?? findings.length),
                    )
                    .replace(
                      "{m}",
                      fmtNum(report?.counts.instances ?? report?.counts.total ?? findings.length),
                    )}
          </p>
          {lang === "ar" && report?.counts.functional_groups != null && report.counts.ux_groups != null && (
            <p className="mt-4 max-w-3xl text-sm leading-relaxed text-muted">
              مشاكل الوظائف: {fmtNum(report.counts.functional_groups)} · تجربة المستخدم وإمكانية الوصول: {fmtNum(report.counts.ux_groups)}.
            </p>
          )}
          {lang !== "ar" && scan.summary_verdict && (
            <p className="mt-4 max-w-3xl break-words text-[15px] leading-relaxed text-muted" dir="auto">
              {scan.summary_verdict.replace(/^We couldn.t fully check this site[^.]*\.\s*/,"")}
            </p>
          )}

          <div className="mt-6 grid gap-4 sm:grid-cols-2">
            <ScoreCard label={t("detail.health")} score={scan.health_score} />
            <ScoreCard label={t("detail.clarity")} score={scan.clarity_score} />
          </div>
          <p className="mt-2 max-w-3xl text-[13px] leading-relaxed text-muted">
            {t("detail.healthScope")}
          </p>

          {(scan.requirement_coverage ?? report?.requirement_coverage) && (
            <RequirementCoverageSection
              coverage={(scan.requirement_coverage ?? report?.requirement_coverage)!}
            />
          )}

          {lines.length > 0 && (
            <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
              <h2 className="text-sm font-semibold text-fg">{t("detail.whyScores")}</h2>
              <ul className="mt-3 space-y-1.5 text-sm leading-relaxed text-muted">
                {lines.map((line) => (
                  <li key={line} dir="auto" className="break-words">
                    • {line}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <dl className="mt-4 grid grid-cols-2 gap-4 lg:grid-cols-4">
            {[
              {
                label: t("detail.verified"),
                value: fmtNum(report?.counts.total ?? findings.length),
                note: t("detail.verifiedNote"),
              },
              {
                label: t("detail.pages"),
                value: report ? fmtNum(report.pages_visited.length) : "—",
                note: report?.pages_visited.join(" · ") ?? "",
              },
              {
                label: t("detail.duration"),
                value:
                  report?.duration_ms != null
                    ? `${fmtNum(report.duration_ms / 1000, 1)}s`
                    : "—",
                note:
                  report?.discarded_count != null
                    ? `${fmtNum(report.discarded_count)} ${t("detail.discarded")}`
                    : "",
              },
              {
                label: t("detail.requests"),
                value: report?.request_count != null ? fmtNum(report.request_count) : "—",
                note: "",
              },
            ].map((stat) => (
              <div key={stat.label} className={`${cardCls} min-w-0 p-5`}>
                <dt className="micro-label text-muted">
                  {stat.label}
                </dt>
                <dd className="tnum mt-1.5 text-2xl font-semibold text-fg">{stat.value}</dd>
                {stat.note && (
                  <dd className="mt-1 break-all text-[12.5px] leading-relaxed text-faint">
                    {stat.note}
                  </dd>
                )}
              </div>
            ))}
          </dl>

          {findings.length > 0 && (
            <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
              <h2 className="text-base font-semibold text-fg">
                {t("detail.fixFirst.title")}
              </h2>
              <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted">
                {t("detail.fixFirst.sub")}
              </p>
              <ol className="mt-4 space-y-3">
                {[...findings]
                  .sort(
                    (a, b) =>
                      ({ critical: 0, high: 1, medium: 2, low: 3, info: 4 }[
                        a.severity as "critical" | "high" | "medium" | "low" | "info"
                      ] ?? 2) -
                      ({ critical: 0, high: 1, medium: 2, low: 3, info: 4 }[
                        b.severity as "critical" | "high" | "medium" | "low" | "info"
                      ] ?? 2),
                  )
                  .slice(0, 5)
                  .map((finding, i) => {
                    const triage = scan.triage?.records?.find(
                      (r) => r.finding_title === finding.title,
                    );
                    const impact = lang === "ar"
                      ? report?.triage?.records?.find((row) => row.finding_title === finding.title)?.user_impact_ar
                      : triage?.user_impact;
                    return (
                      <li key={`${finding.title}-${i}`} className="flex gap-3">
                        <span className="font-semibold text-fg">{i + 1}.</span>
                        <span className="min-w-0 text-sm" dir="auto">
                          <span className="font-medium text-fg">{lang === "ar" ? finding.title_ar || finding.title : finding.title}</span>
                          <span className="ms-2 font-semibold uppercase text-fail">
                            {t(`severity.${finding.severity}` as Parameters<typeof t>[0])}
                          </span>
                          {impact && (
                            <span className="block text-muted">{impact}</span>
                          )}
                        </span>
                      </li>
                    );
                  })}
              </ol>
            </section>
          )}

          {["completed", "partial_timeout"].includes(scan.status) && (
            <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="text-base font-semibold text-fg">
                  {lang === "ar" ? "إيه اللي اشتغل فعلًا؟" : "What actually ran"}
                </h2>
                <ModeChip mode={scan.mode} />
              </div>
              {(scan.mode_checks?.length || report?.mode_checks?.length) ? (
                <>
                  <p className="mt-2 text-sm text-muted">
                    {lang === "ar"
                      ? "المحاولة مش معناها إن الطلب اتقبل أو الموقع سليم. مفيش دفع حقيقي."
                      : "An attempt does not confirm acceptance or rule out bugs. No real payments are made."}
                  </p>
                  <dl className="mt-4 divide-y divide-border text-sm">
                    {(scan.mode_checks?.length ? scan.mode_checks : report?.mode_checks)?.map((check) => (
                      <div key={check.key} className="grid gap-1 py-3 sm:grid-cols-[2fr_3fr] sm:gap-4">
                        <dt className="font-medium text-fg">{check.label[lang]}</dt>
                        <dd className={check.status === "ran" ? "text-pass" : check.status === "stopped" || check.status === "failed" ? "text-warn" : "text-muted"}>
                          {check.reason[lang]}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </>
              ) : (
                <p className="mt-2 text-sm text-muted">
                  {lang === "ar" ? "تفاصيل التنفيذ ما اتسجلتش في الفحص ده." : "Action details were not recorded for this scan."}
                </p>
              )}
            </section>
          )}

          {(scan.persona_outcomes?.length ?? report?.persona_outcomes?.length ?? 0) > 0 && (
            <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
              <h2 className="text-base font-semibold text-fg">
                {t("detail.personas.title")}
              </h2>
              <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted">
                {t("detail.personas.sub")}
              </p>
              <ul className="mt-4 divide-y divide-border">
                {(scan.persona_outcomes?.length
                  ? scan.persona_outcomes
                  : report?.persona_outcomes ?? []
                ).map((outcome) => (
                  <li
                    key={outcome.persona}
                    className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-3"
                  >
                    <span className="min-w-36 font-medium text-fg">
                      {personaLabel(outcome.persona, t)}
                    </span>
                    <span className="tnum text-sm text-muted">
                      {t("detail.personas.pages").replace(
                        "{n}",
                        fmtNum(outcome.pages_count ?? outcome.pages?.length ?? 0),
                      )}
                    </span>
                    <span className="min-w-0 flex-1 text-sm leading-relaxed text-muted" dir="auto">
                      {(outcome.verified_findings ?? 0) > 0
                        ? t("detail.personas.verifiedGroups").replace(
                            "{n}",
                            fmtNum(outcome.verified_findings ?? 0),
                          )
                        : humanReason(lang === "ar" ? report?.persona_outcomes?.find((row) => row.persona === outcome.persona)?.reason_ar : outcome.reason, lang) || t("detail.personas.noReason")}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {scan.regression && (
            <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
              <h2 className="text-base font-semibold text-fg">
                {t("detail.regression.title")}
              </h2>
              <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted">
                {t("detail.regression.sub")}
              </p>
              <ul className="mt-4 space-y-2 text-sm">
                <li>
                  <span className="font-semibold text-fail">
                    {t("detail.regression.new")} ({scan.regression.counts.new})
                  </span>
                  {scan.regression.new.map((title) => (
                    <span key={title} className="block text-muted" dir="auto">{title}</span>
                  ))}
                </li>
                <li>
                  <span className="font-semibold text-pass">
                    {t("detail.regression.fixed")} ({scan.regression.counts.fixed})
                  </span>
                  {scan.regression.fixed.map((title) => (
                    <span key={title} className="block text-muted" dir="auto">{title}</span>
                  ))}
                </li>
                <li>
                  <span className="font-semibold text-fg">
                    {t("detail.regression.still")} ({scan.regression.counts.still_broken})
                  </span>
                  {scan.regression.still_broken.map((title) => (
                    <span key={title} className="block text-muted" dir="auto">{title}</span>
                  ))}
                </li>
              </ul>
            </section>
          )}

          <section className={`${cardCls} mt-4 p-5 sm:p-6`}>
            <h2 className="text-base font-semibold text-fg">{t("detail.load.title")}</h2>
            {load ? (
              <>
                {(lang === "ar" ? load.verdict_ar : load.verdict) && (
                  <p className="mt-2 max-w-3xl break-words text-sm leading-relaxed text-muted" dir="auto">
                    {lang === "ar" ? load.verdict_ar : load.verdict}
                  </p>
                )}
                <dl className="mt-5 grid grid-cols-3 gap-4">
                  <div>
                    <dt className="micro-label text-muted">
                      {t("detail.load.breaking")}
                    </dt>
                    <dd className="tnum mt-1 text-xl font-semibold text-fg">
                      {load.breaking_point_vus != null
                        ? `${fmtNum(load.breaking_point_vus)} ${t("detail.load.users")}`
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="micro-label text-muted">
                      {t("detail.load.p95")}
                    </dt>
                    <dd className="tnum mt-1 text-xl font-semibold text-fg">
                      {load.p95_latency_ms != null
                        ? `${fmtNum(Math.round(load.p95_latency_ms))} ${lang === "ar" ? "مللي ثانية" : "ms"}`
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="micro-label text-muted">
                      {t("detail.load.errors")}
                    </dt>
                    <dd className="tnum mt-1 text-xl font-semibold text-fg">
                      {fmtPct(load.error_rate)}
                    </dd>
                  </div>
                </dl>
                {load.steps.length > 0 && (
                  <div className="mt-5 overflow-x-auto rounded-lg border border-border">
                    <table className="w-full min-w-[480px] text-sm">
                      <thead>
                        <tr className="border-b border-border bg-raised/60 text-start micro-label text-muted">
                          <th className="px-4 py-2.5 text-start font-medium">{t("detail.load.col.vus")}</th>
                          <th className="px-4 py-2.5 text-start font-medium">{t("detail.load.col.requests")}</th>
                          <th className="px-4 py-2.5 text-start font-medium">{t("detail.load.col.errors")}</th>
                          <th className="px-4 py-2.5 text-start font-medium">{t("detail.load.col.p95")}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {load.steps.map((step, i) => {
                          const rate =
                            typeof step.error_rate === "number"
                              ? step.error_rate
                              : step.requests
                                ? (step.errors ?? 0) / step.requests
                                : null;
                          return (
                            <tr key={i} className="tnum">
                              <td className="px-4 py-2.5 font-mono">{fmtNum(step.vus)} {lang === "ar" ? "مستخدم" : "VU"}</td>
                              <td className="px-4 py-2.5">{step.requests != null ? fmtNum(step.requests) : "—"}</td>
                              <td className="px-4 py-2.5">
                                {fmtPct(rate)}
                                {step.aborted && (
                                  <span className="ms-2 text-xs text-warn">
                                    {t("detail.load.aborted")}
                                  </span>
                                )}
                              </td>
                              <td className="px-4 py-2.5">
                                {step.p95_ms != null ? `${fmtNum(Math.round(step.p95_ms))} ${lang === "ar" ? "مللي ثانية" : "ms"}` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            ) : (
              <p className="mt-2 text-sm text-muted">{t("detail.load.notRun")}</p>
            )}
          </section>

          <section className="mt-10">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <h2 className="text-xl font-semibold tracking-tight text-fg">
                {t("detail.verified")}{" "}
                <span className="tnum text-muted">({fmtNum(filtered.length)})</span>
              </h2>
              {findings.length > 0 && (
                <div className="flex flex-wrap gap-3">
                  <label className="flex items-center gap-2 text-sm text-muted">
                    {t("detail.filter.severity")}
                    <select
                      className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm text-fg"
                      value={severityFilter}
                      onChange={(e) => setSeverityFilter(e.target.value)}
                    >
                      <option value="all">{t("detail.filter.all")}</option>
                      {SEVERITIES.filter((s) => findings.some((f) => f.severity === s)).map(
                        (s) => (
                          <option key={s} value={s}>
                            {t(`severity.${s}` as Parameters<typeof t>[0])}
                          </option>
                        ),
                      )}
                    </select>
                  </label>
                  <label className="flex items-center gap-2 text-sm text-muted">
                    {t("detail.filter.persona")}
                    <select
                      className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm text-fg"
                      value={personaFilter}
                      onChange={(e) => setPersonaFilter(e.target.value)}
                    >
                      <option value="all">{t("detail.filter.all")}</option>
                      {PERSONAS.filter((p) => findings.some((f) => f.persona === p)).map(
                        (p) => (
                          <option key={p} value={p}>
                            {personaLabel(p, t)}
                          </option>
                        ),
                      )}
                    </select>
                  </label>
                </div>
              )}
            </div>

            {findings.length === 0 ? (
              <div className={`${cardCls} mt-5 px-6 py-12 text-center`}>
                <h3 className="text-lg font-semibold text-fg">{t("detail.clean.title")}</h3>
                <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-muted">
                  {t("detail.clean.body")}
                </p>
              </div>
            ) : filtered.length === 0 ? (
              <p className="mt-5 text-sm text-muted">{t("detail.noFindings")}</p>
            ) : (
              <div className="mt-5 space-y-3">
                {filtered.map((finding, i) => (
                  <FindingCard
                    key={finding.id ?? `${finding.persona}-${lang === "ar" ? finding.title_ar || finding.title : finding.title}-${i}`}
                    finding={finding}
                    scanId={scanId}
                    onDownloadError={setDownloadError}
                  />
                ))}
              </div>
            )}
          </section>

          {suggestions.length > 0 && (
            <section className="mt-10 rounded-xl border-2 border-dashed border-warn/60 bg-warn/5 p-5 sm:p-6">
              <h2 className="text-base font-semibold text-fg">{t("detail.unverified.title")}</h2>
              <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-muted">
                {t("detail.unverified.body")}
              </p>
              <ul className="mt-4 space-y-3">
                {suggestions.map((s, i) => (
                  <li key={i} className="rounded-lg border border-dashed border-warn/40 bg-surface p-4">
                    <p className="break-words font-medium text-fg" dir="auto">
                      {s.title}
                    </p>
                    {s.detail && (
                      <p className="mt-1 break-words text-sm leading-relaxed text-muted" dir="auto">
                        {s.detail}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </PageShell>
  );
}

function humanReason(text: string | null | undefined, lang: string): string {
  const t = String(text || "");
  if (/ERR_|Page\.goto|Call log|persona error|https?:\/\//.test(t)) {
    return lang === "ar" ? "الفحص ده ما قدرش يكمل على الموقع ده (الصفحة منعته أو قطعته)." : "This check could not finish on this site (the page blocked or interrupted it).";
  }
  return t.length > 240 ? t.slice(0, 240) + "…" : t;
}

export default function ScanDetailPage() {
  return (
    <Suspense
      fallback={
        <PageShell>
          <div aria-busy="true" className="space-y-4">
            <div className="h-9 w-72 animate-pulse rounded-md bg-raised" />
            <div className="h-44 animate-pulse rounded-xl bg-surface" />
          </div>
        </PageShell>
      }
    >
      <RequireAuth>
        <ScanDetailInner />
      </RequireAuth>
    </Suspense>
  );
}
