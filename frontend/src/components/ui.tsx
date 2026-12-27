"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { Coverage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useI18n, type TKey } from "@/lib/i18n";
import { useTheme } from "@/lib/theme";
import { TestifyLogo } from "./TestifyLogo";

/* ------------------------------------------------------------------ */
/* Shared class strings (one button system, no dead controls)          */
/* ------------------------------------------------------------------ */

export const btnPrimary =
  "inline-flex items-center justify-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-accent-ink shadow-[0_8px_20px_-10px_rgb(101_163_13/0.7)] transition duration-200 hover:-translate-y-px hover:shadow-[0_12px_24px_-10px_rgb(101_163_13/0.8)] active:translate-y-0 active:scale-[0.98] motion-reduce:transform-none disabled:cursor-not-allowed disabled:opacity-50 dark:shadow-[0_0_18px_-6px_rgb(185_246_55/0.45)] dark:hover:shadow-[0_0_24px_-4px_rgb(185_246_55/0.55)]";
export const btnGhost =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-border-strong bg-surface px-4 py-2.5 text-sm font-medium text-fg transition duration-200 hover:-translate-y-px hover:bg-raised active:translate-y-0 active:scale-[0.98] motion-reduce:transform-none disabled:cursor-not-allowed disabled:opacity-50";
export const btnSmall =
  "inline-flex items-center justify-center gap-1.5 rounded-md border border-border bg-raised px-3 py-1.5 text-[13px] font-medium text-fg transition hover:border-border-strong disabled:cursor-not-allowed disabled:opacity-50";
export const inputCls =
  "w-full min-w-0 rounded-lg border border-border bg-raised px-3.5 py-2.5 text-sm text-fg placeholder:text-faint transition focus:border-accent-text/60 focus:shadow-[0_0_0_3px_rgb(185_246_55/0.3)]";
export const labelCls = "block text-sm font-medium text-fg";
export const hintCls = "mt-1.5 text-[13px] leading-relaxed text-muted";
export const cardCls =
  "rounded-xl border border-border bg-surface shadow-[0_1px_2px_rgb(22_24_29/0.04),0_10px_28px_-24px_rgb(22_24_29/0.4)] dark:shadow-[inset_0_1px_0_rgb(244_247_240/0.04)]";

export function ErrorBox({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-fail/40 bg-fail/10 px-4 py-3 text-sm leading-relaxed text-fg"
    >
      {message}
    </div>
  );
}

export function CopyButton({ text, label }: { text: string; label?: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={btnSmall}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1600);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? t("detail.copied") : (label ?? t("detail.copy"))}
    </button>
  );
}

/* ------------------------------------------------------------------ */
/* Chips                                                               */
/* ------------------------------------------------------------------ */

const severityStyles: Record<string, string> = {
  critical: "border-fail/50 bg-fail/15 text-fail",
  high: "border-fail/35 bg-fail/10 text-fail",
  medium: "border-warn/40 bg-warn/10 text-warn",
  low: "border-info/40 bg-info/10 text-info",
  info: "border-border-strong bg-raised text-muted",
};

export function SeverityChip({ severity }: { severity: string }) {
  const { t } = useI18n();
  const key = `severity.${severity}` as TKey;
  const label = ["critical", "high", "medium", "low", "info"].includes(severity)
    ? t(key)
    : severity;
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 micro-label font-semibold ${severityStyles[severity] ?? severityStyles.info}`}
    >
      {label}
    </span>
  );
}

const statusStyles: Record<string, string> = {
  queued: "border-border-strong bg-raised text-muted",
  running: "border-info/40 bg-info/10 text-info",
  completed: "border-pass/40 bg-pass/10 text-pass",
  partial_timeout: "border-warn/40 bg-warn/10 text-warn",
  failed: "border-fail/40 bg-fail/10 text-fail",
};

export function StatusChip({ status }: { status: string }) {
  const { t } = useI18n();
  const known = ["queued", "running", "completed", "partial_timeout", "failed"];
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${statusStyles[status] ?? statusStyles.queued}`}
    >
      {(status === "running" || status === "queued") && (
        <span className="pulse-dot h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
      )}
      {known.includes(status) ? t(`status.${status}` as TKey) : status}
    </span>
  );
}

/** Shield = Safe Live (gentle, green). Flame = Full Chaos (amber).
 *  The two modes must never look alike anywhere in the product. */
export function ModeIcon({ mode, size = 14 }: { mode: string; size?: number }) {
  if (mode === "full_chaos") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden className="shrink-0">
        <path
          d="M12 3c.6 3.2-.8 4.9-2.2 6.4C8.5 10.8 7.5 12.2 7.5 14a4.6 4.6 0 0 0 9.2 0c0-1.3-.6-2.4-1.4-3.6-.3 1-1 1.8-2 2.2.5-2.9.2-6.4-1.3-9.6Z"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
        <path d="M6.5 19.5h11" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden className="shrink-0">
      <path
        d="M12 3.5 5 6v5.2c0 4.4 2.9 7.6 7 9.3 4.1-1.7 7-4.9 7-9.3V6l-7-2.5Z"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <path d="m9 11.8 2.2 2.2L15.4 9.8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Amber badge when a site blocked/limited our test browser. */
export function CoverageChip({ coverage }: { coverage: Coverage | null }) {
  const { t } = useI18n();
  if (!coverage) return null;
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-warn/60 bg-warn/15 px-2.5 py-0.5 text-[11px] font-semibold text-warn">
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
      {t("coverage.badge")}
    </span>
  );
}

export function ModeChip({ mode }: { mode: string }) {
  const { t } = useI18n();
  const chaos = mode === "full_chaos";
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
        chaos
          ? "border-warn/50 bg-warn/10 text-warn"
          : "border-pass/50 bg-pass/10 text-pass"
      }`}
      title={chaos ? t("mode.full_chaos.tag") : t("mode.safe_live.tag")}
    >
      <ModeIcon mode={mode} size={12} />
      {chaos ? t("mode.full_chaos") : t("mode.safe_live")}
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Motion helpers                                                      */
/* ------------------------------------------------------------------ */

/** Scroll-reveal wrapper. Fades/slides children in once when they
 *  enter the viewport; `delay` staggers siblings. Reduced-motion
 *  users get the content immediately (see globals.css). */
export function Reveal({
  children,
  delay = 0,
  className = "",
}: {
  children: ReactNode;
  delay?: number;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      const raf = requestAnimationFrame(() => setVisible(true));
      return () => cancelAnimationFrame(raf);
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
          io.disconnect();
        }
      },
      { threshold: 0.12, rootMargin: "0px 0px -40px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return (
    <div
      ref={ref}
      className={`reveal ${visible ? "is-visible" : ""} ${className}`}
      style={{ "--reveal-delay": `${delay}ms` } as CSSProperties}
    >
      {children}
    </div>
  );
}

/** Animated number counting up on mount (score cards, proof strip).
 *  Respects prefers-reduced-motion by jumping straight to the value. */
export function CountUp({
  value,
  durationMs = 1100,
  format,
}: {
  value: number;
  durationMs?: number;
  format?: (n: number) => string;
}) {
  const { fmtNum } = useI18n();
  const [shown, setShown] = useState(0);
  useEffect(() => {
    let raf = 0;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      raf = requestAnimationFrame(() => setShown(value));
      return () => cancelAnimationFrame(raf);
    }
    const start = performance.now();
    const tick = (now: number) => {
      const p = Math.min(1, (now - start) / durationMs);
      const eased = 1 - Math.pow(1 - p, 3);
      setShown(Math.round(value * eased));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, durationMs]);
  return <>{format ? format(shown) : fmtNum(shown)}</>;
}

export const PERSONAS = [
  "double_clicker",
  "rtl_breaker",
  "flaky_network",
  "input_fuzzer",
  "impatient_nav",
  "ux_auditor",
] as const;

export function personaLabel(persona: string, t: (k: TKey) => string): string {
  return (PERSONAS as readonly string[]).includes(persona)
    ? t(`persona.${persona}` as TKey)
    : persona.replaceAll("_", " ");
}

/* ------------------------------------------------------------------ */
/* Score ring                                                          */
/* ------------------------------------------------------------------ */

export function scoreColor(score: number | null): string {
  if (score === null) return "var(--faint)";
  if (score >= 80) return "var(--pass)";
  if (score >= 55) return "var(--warn)";
  return "var(--fail)";
}

export function ScoreCard({
  label,
  score,
}: {
  label: string;
  score: number | null;
}) {
  const { fmtNum } = useI18n();
  const r = 34;
  const circumference = 2 * Math.PI * r;
  const filled = score === null ? 0 : (Math.max(0, Math.min(100, score)) / 100) * circumference;
  return (
    <div className={`${cardCls} flex items-center gap-4 p-5`}>
      <svg width="84" height="84" viewBox="0 0 84 84" role="img" aria-label={`${label}: ${score ?? "—"}/100`} className="score-ring shrink-0">
        <circle cx="42" cy="42" r={r} fill="none" className="stroke-border" strokeWidth="7" />
        <circle
          cx="42"
          cy="42"
          r={r}
          fill="none"
          style={{ stroke: scoreColor(score) }}
          strokeWidth="7"
          strokeLinecap="round"
          strokeDasharray={`${filled} ${circumference}`}
          transform="rotate(-90 42 42)"
          className="transition-[stroke-dasharray] duration-1000 ease-out motion-reduce:transition-none"
        />
        <text
          x="42"
          y="47"
          textAnchor="middle"
          className="tnum fill-fg font-mono text-[19px] font-semibold"
        >
          {score === null ? "—" : fmtNum(Math.round(score))}
        </text>
      </svg>
      <div className="min-w-0">
        <p className="micro-label text-muted">{label}</p>
        <p className="mt-1 text-sm text-muted">
          <span className="tnum text-fg">
            {score === null ? "—" : <CountUp value={Math.round(score)} />}
          </span>
          {" / 100"}
        </p>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Header / footer                                                     */
/* ------------------------------------------------------------------ */

/**
 * Light is the default theme; this toggles dark and persists the
 * choice (see lib/theme.tsx). Icons are CSS-switched via the dark:
 * variant so the correct one shows before hydration.
 */
function ThemeToggle() {
  const { theme, toggleTheme } = useTheme();
  const dark = theme === "dark";
  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-pressed={dark}
      aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
      className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-border bg-surface text-muted transition hover:bg-raised hover:text-fg"
    >
      {/* Moon: shown in light mode (tap for dark) */}
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" className="dark:hidden" aria-hidden>
        <path
          d="M20.6 14.2A8.5 8.5 0 0 1 9.8 3.4a.6.6 0 0 0-.8-.8 10.5 10.5 0 1 0 12.4 12.4.6.6 0 0 0-.8-.8Z"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
      </svg>
      {/* Sun: shown in dark mode (tap for light) */}
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" className="hidden dark:block" aria-hidden>
        <circle cx="12" cy="12" r="4" stroke="currentColor" strokeWidth="1.8" />
        <path
          d="M12 2.5v2.4M12 19.1v2.4M2.5 12h2.4M19.1 12h2.4M5 5l1.7 1.7M17.3 17.3 19 19M19 5l-1.7 1.7M6.7 17.3 5 19"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
      </svg>
    </button>
  );
}

function LangToggle() {
  const { t, toggleLang } = useI18n();
  return (
    <button
      type="button"
      onClick={toggleLang}
      className="rounded-md border border-border bg-surface px-1.5 sm:px-3 py-1.5 text-[13px] font-medium text-fg transition hover:bg-raised"
      aria-label="Switch language / تبديل اللغة"
    >
      {t("lang.toggle")}
    </button>
  );
}

export function Header() {
  const { t, fmtNum } = useI18n();
  const { user, signOut } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  const appLinks: Array<{ href: string; label: string }> = [
    { href: "/dashboard", label: t("nav.dashboard") },
    { href: "/scans/new", label: t("nav.newScan") },
    { href: "/domains", label: t("nav.domains") },
    { href: "/settings", label: t("nav.settings") },
  ];
  const landingLinks: Array<{ href: string; label: string }> = [
    { href: "/#how", label: t("nav.how") },
    { href: "/#safety", label: t("nav.safety") },
    { href: "/#beta", label: t("nav.beta") },
  ];

  return (
    <header className="sticky top-0 z-40 border-b border-border bg-bg/85 backdrop-blur">
      <div className={`mx-auto flex w-full max-w-6xl items-center sm:px-6 ${pathname === "/" ? "min-h-[72px] gap-1 px-3 sm:gap-3" : "h-16 gap-3 px-4"}`}>
        <Link href={user ? "/dashboard" : "/"} className="shrink-0" aria-label="Testify">
          <TestifyLogo height={pathname === "/" ? 56 : 42} priority />
        </Link>
        <nav className="ms-4 hidden items-center gap-1 md:flex" aria-label="Primary">
          {(user ? appLinks : landingLinks).map((link) => {
            const active =
              user &&
              (pathname === link.href ||
                (link.href === "/dashboard" && pathname.startsWith("/scans/") && pathname !== "/scans/new"));
            return (
              <Link
                key={link.href}
                href={link.href}
                className={`rounded-md px-3 py-2 text-sm transition hover:bg-raised hover:text-fg ${active ? "bg-raised font-medium text-fg" : "text-muted"}`}
              >
                {link.label}
              </Link>
            );
          })}
        </nav>
        <div className="ms-auto flex flex-wrap items-center justify-end gap-1 sm:gap-3">
          <ThemeToggle />
          <LangToggle />
          {user ? (
            <>
              <span
                className="hidden items-center gap-1.5 rounded-full border border-border bg-surface px-3 py-1.5 font-mono text-xs text-muted sm:inline-flex"
                title={t("dash.creditsLeft")}
              >
                <span className="tnum font-semibold text-accent-text">
                  {fmtNum(user.credits_remaining)}
                </span>
                {user.credits_remaining === 1 ? t("nav.credit") : t("nav.credits")}
              </span>
              <Link href="/scans/new" className={`${btnPrimary} hidden !px-3.5 !py-2 sm:inline-flex`}>
                {t("nav.newScan")}
              </Link>
              <button
                type="button"
                className="rounded-md px-1 py-2 text-xs sm:px-2.5 sm:text-sm text-muted transition hover:bg-raised hover:text-fg"
                onClick={() => {
                  signOut();
                  router.push("/");
                }}
              >
                {t("nav.signOut")}
              </button>
            </>
          ) : (
            <>
              <Link
                href="/login"
                className="rounded-md px-1 py-2 text-xs sm:px-2.5 sm:text-sm text-muted transition hover:bg-raised hover:text-fg"
              >
                {t("nav.signIn")}
              </Link>
              <Link href="/register" className={`${btnPrimary} !px-2 !py-2 !text-xs sm:!px-3.5 sm:!text-sm`}>
                {t("nav.startFree")}
              </Link>
            </>
          )}
        </div>
      </div>
      {user && (
        <nav
          className="flex items-center gap-1 overflow-x-auto border-t border-border px-4 py-2 md:hidden"
          aria-label="Primary mobile"
        >
          {appLinks.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className={`shrink-0 rounded-md px-3 py-1.5 text-sm ${pathname === link.href ? "bg-raised font-medium text-fg" : "text-muted"}`}
            >
              {link.label}
            </Link>
          ))}
        </nav>
      )}
    </header>
  );
}

export function Footer() {
  const { t } = useI18n();
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 px-4 py-10 sm:px-6 md:flex-row md:items-start md:justify-between">
        <div className="max-w-md">
          <TestifyLogo height={56} />
          <p className="mt-3 text-sm leading-relaxed text-muted">{t("footer.tagline")}</p>
        </div>
        <div className="text-sm leading-relaxed text-muted">
          <p>{t("footer.beta")}</p>
          <p className="mt-2 flex gap-4">
            <Link href="/terms" className="underline-offset-4 hover:text-fg hover:underline">
              {t("footer.terms")}
            </Link>
            <Link href="/privacy" className="underline-offset-4 hover:text-fg hover:underline">
              {t("footer.privacy")}
            </Link>
          </p>
          <p className="mt-2 font-mono text-xs text-faint">
            © {t("footer.rights")} · Verified 2/2
          </p>
        </div>
      </div>
    </footer>
  );
}

export function PageShell({ children }: { children: ReactNode }) {
  return (
    <main className="page-in mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6 sm:py-10">
      {children}
    </main>
  );
}

export function PageTitle({ title, sub }: { title: string; sub?: string }) {
  return (
    <div className="mb-8">
      <h1 className="text-2xl font-semibold tracking-tight text-fg sm:text-3xl">{title}</h1>
      {sub && <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-muted">{sub}</p>}
    </div>
  );
}
