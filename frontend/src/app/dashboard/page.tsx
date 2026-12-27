"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  CoverageChip,
  ErrorBox,
  ModeChip,
  PageShell,
  PageTitle,
  StatusChip,
  btnGhost,
  btnPrimary,
  cardCls,
  scoreColor,
} from "@/components/ui";
import { ApiError, coverageOf, scansApi, type Scan } from "@/lib/api";
import { RequireAuth, useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";

const PAGE_SIZE = 20;

function ScorePair({ scan }: { scan: Scan }) {
  const { t, fmtNum } = useI18n();
  const coverage = coverageOf(scan);
  if (scan.health_score === null && scan.clarity_score === null) {
    return (
      <span className="inline-flex items-center gap-2">
        <span className="text-faint">—</span>
        <CoverageChip coverage={coverage} />
        {coverage?.level === "blocked" && scan.credit_refunded && (
          <span className="text-xs font-medium text-muted">
            {t("coverage.refunded")}
          </span>
        )}
      </span>
    );
  }
  return (
    <span className="tnum inline-flex flex-wrap items-center gap-2 font-mono text-sm">
      <span style={{ color: scoreColor(scan.health_score) }}>
        {scan.health_score === null ? "—" : fmtNum(Math.round(scan.health_score))}
      </span>
      <span className="text-faint"> / </span>
      <span style={{ color: scoreColor(scan.clarity_score) }}>
        {scan.clarity_score === null ? "—" : fmtNum(Math.round(scan.clarity_score))}
      </span>
      <CoverageChip coverage={coverage} />
    </span>
  );
}

function DashboardInner() {
  const { t, fmtNum, fmtDate } = useI18n();
  const { user, refreshUser } = useAuth();
  const [scans, setScans] = useState<Scan[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  const load = useCallback(async (offset: number) => {
    const data = await scansApi.list(PAGE_SIZE, offset);
    setTotal(data.total);
    setScans((prev) =>
      offset === 0 ? data.scans : [...(prev ?? []), ...data.scans],
    );
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      await refreshUser();
      try {
        await load(0);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : t("common.error"));
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // t is stable enough for this one-shot load; language switch
    // re-renders labels without refetching.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, refreshUser]);

  // Keep running scans fresh without a manual reload.
  const hasActive = scans?.some(
    (s) => s.status === "queued" || s.status === "running",
  );
  useEffect(() => {
    if (!hasActive) return;
    const id = window.setInterval(() => {
      load(0).catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(id);
  }, [hasActive, load]);

  return (
    <PageShell>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <PageTitle title={t("dash.title")} sub={t("dash.sub")} />
        <Link href="/scans/new" className={btnPrimary}>
          {t("dash.newScan")}
        </Link>
      </div>

      <div className={`${cardCls} mb-8 flex flex-wrap items-center gap-x-8 gap-y-3 p-5`}>
        <div>
          <p className="micro-label text-muted">
            {t("dash.creditsLeft")}
          </p>
          <p className="tnum mt-1 text-3xl font-semibold text-fg">
            {user ? fmtNum(user.credits_remaining) : "—"}
          </p>
        </div>
        <p className="max-w-md text-sm leading-relaxed text-muted">{t("dash.creditsNote")}</p>
        <span className="ms-auto rounded-full border border-border bg-raised px-3 py-1 micro-label text-muted">
          {user?.plan ?? "free"}
        </span>
      </div>

      {error && (
        <div className="mb-6">
          <ErrorBox message={error} />
          <button
            type="button"
            className={`${btnGhost} mt-3`}
            onClick={() => {
              setError(null);
              load(0).catch((err) =>
                setError(err instanceof ApiError ? err.message : t("common.error")),
              );
            }}
          >
            {t("dash.retry")}
          </button>
        </div>
      )}

      {scans === null && !error && (
        <div aria-busy="true" className="space-y-3">
          <p className="text-sm text-muted">{t("dash.loading")}</p>
          {[0, 1, 2].map((i) => (
            <div key={i} className="skeleton h-16 rounded-xl border border-border" />
          ))}
        </div>
      )}

      {scans !== null && scans.length === 0 && (
        <div className={`${cardCls} px-6 py-14 text-center`}>
          <h2 className="text-lg font-semibold text-fg">{t("dash.empty.title")}</h2>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-muted">
            {t("dash.empty.body")}
          </p>
          <ol className="mx-auto mt-8 grid max-w-2xl gap-3 text-start sm:grid-cols-3">
            {(["dash.empty.step1", "dash.empty.step2", "dash.empty.step3"] as const).map(
              (key, i) => (
                <li key={key} className="rounded-xl border border-border bg-bg p-4">
                  <span className="tnum inline-flex h-7 w-7 items-center justify-center rounded-full bg-accent font-mono text-[13px] font-bold text-accent-ink">
                    {fmtNum(i + 1)}
                  </span>
                  <p className="mt-2.5 text-sm font-medium leading-snug text-fg">{t(key)}</p>
                </li>
              ),
            )}
          </ol>
          <Link href="/scans/new" className={`${btnPrimary} mt-8 px-6 py-3`}>
            {t("dash.empty.cta")}
          </Link>
          <p className="mt-4 text-[13px] text-muted">{t("credits.explain")}</p>
        </div>
      )}

      {scans !== null && scans.length > 0 && (
        <>
          <div className={`${cardCls} overflow-hidden`}>
            <div className="hidden grid-cols-[1fr_auto_auto_auto_auto] gap-4 border-b border-border bg-raised/60 px-5 py-3 micro-label text-muted md:grid">
              <span>{t("dash.col.target")}</span>
              <span>{t("dash.col.mode")}</span>
              <span>{t("dash.col.status")}</span>
              <span>{t("dash.col.scores")}</span>
              <span>{t("dash.col.date")}</span>
            </div>
            <ul className="divide-y divide-border">
              {scans.map((scan) => (
                <li key={scan.id}>
                  <Link
                    href={`/scans/${scan.id}`}
                    className="grid grid-cols-1 gap-2 px-5 py-4 transition hover:bg-raised/60 md:grid-cols-[1fr_auto_auto_auto_auto] md:items-center md:gap-4"
                  >
                    <span className="min-w-0">
                      <span className="block truncate font-medium text-fg" dir="ltr">
                        {scan.target_url}
                      </span>
                      {scan.summary_verdict && (
                        <span className="mt-0.5 block truncate text-[13px] text-muted">
                          {scan.summary_verdict}
                        </span>
                      )}
                    </span>
                    <ModeChip mode={scan.mode} />
                    <StatusChip status={scan.status} />
                    <ScorePair scan={scan} />
                    <span className="whitespace-nowrap text-[13px] text-muted">
                      {fmtDate(scan.created_at)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
          {scans.length < total && (
            <div className="mt-6 text-center">
              <button
                type="button"
                disabled={loadingMore}
                className={btnGhost}
                onClick={async () => {
                  setLoadingMore(true);
                  try {
                    await load(scans.length);
                  } catch (err) {
                    setError(err instanceof ApiError ? err.message : t("common.error"));
                  } finally {
                    setLoadingMore(false);
                  }
                }}
              >
                {loadingMore ? t("common.loading") : t("dash.loadMore")}
              </button>
            </div>
          )}
        </>
      )}
    </PageShell>
  );
}

export default function DashboardPage() {
  return (
    <RequireAuth>
      <DashboardInner />
    </RequireAuth>
  );
}
