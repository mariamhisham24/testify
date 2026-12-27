"use client";

import Link from "next/link";
import { useState } from "react";
import {
  CountUp,
  ModeIcon,
  Reveal,
  SeverityChip,
  btnGhost,
  btnPrimary,
  cardCls,
  personaLabel,
} from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { useI18n, type TKey } from "@/lib/i18n";

/**
 * Landing page — redesigned for clarity, visual hierarchy, and
 * interactive proof:
 * 1. Asymmetric Hero (focused copy + browser showcase + live telemetry card)
 * 2. 3-Step Short Version strip
 * 3. Benchmark Proof Strip (hard numbers from test-store benchmark)
 * 4. Two Modes: Safe Live vs Full Chaos (high-contrast in light & dark)
 * 5. How It Works (4 steps) + 7 Checks (5 Adversarial Robots + 2 Auditors)
 * 6. PRD Traceability
 * 7. Interactive Sample Report Preview + Deliverables
 * 8. FAQ (2-column split)
 * 9. Closed Beta spotlight CTA
 */

const SECTION = "mx-auto w-full max-w-7xl px-4 py-16 sm:px-6 lg:py-24";

type SampleFinding = {
  id: string;
  severity: "critical" | "high" | "medium";
  persona: string;
  titleEn: string;
  titleAr: string;
};

const BENCHMARK_FINDINGS: SampleFinding[] = [
  {
    id: "dup-order",
    severity: "critical",
    persona: "double_clicker",
    titleEn: "Double-click on 'Place Order' created duplicate submissions",
    titleAr: "الدبل كليك على تأكيد الطلب عمل طلبات مكررة",
  },
  {
    id: "neg-qty",
    severity: "high",
    persona: "input_fuzzer",
    titleEn: "Negative quantity accepted and produces a negative total",
    titleAr: "كمية بالسالب اتقبلت، والإجمالي بقى بالسالب",
  },
  {
    id: "rtl-overflow",
    severity: "high",
    persona: "rtl_breaker",
    titleEn: "Horizontal overflow of 251px at 390px viewport",
    titleAr: "المحتوى عدّى عرض الشاشة ٢٥١ بكسل على موبايل ٣٩٠",
  },
  {
    id: "flaky-stuck",
    severity: "high",
    persona: "flaky_network",
    titleEn: "UI stuck in loading state after network failure",
    titleAr: "الشاشة علّقت في التحميل بعد ما النت قطع",
  },
  {
    id: "dead-coupon",
    severity: "medium",
    persona: "double_clicker",
    titleEn: "Dead control: 'Apply Coupon' does nothing when clicked",
    titleAr: "زر الكوبون ما بيعملش حاجة لما تدوس عليه",
  },
];

function PersonaIcon({ persona }: { persona: string }) {
  const cls = "h-5 w-5 shrink-0";
  switch (persona) {
    case "double_clicker":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <path d="M9 11V6a2 2 0 1 1 4 0v4m0-2a2 2 0 1 1 4 0v3m0-1a2 2 0 1 1 4 0v5a6 6 0 0 1-6 6h-2.5a6 6 0 0 1-5.2-3l-2.4-4.2a1.8 1.8 0 0 1 2.5-2.4L9 13" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M5 4 3 2m4 0L6 4M2 7h2" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
        </svg>
      );
    case "rtl_breaker":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <rect x="6" y="2.5" width="12" height="19" rx="2.5" stroke="currentColor" strokeWidth="1.7" />
          <path d="M10 6h4M9 10h6M11 14h4M10 18.5h4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
        </svg>
      );
    case "flaky_network":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <path d="M4 9.5a12.5 12.5 0 0 1 16 0M7.5 13a7.5 7.5 0 0 1 9 0M11 16.5a2.5 2.5 0 0 1 2 0" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
          <path d="M3 20 21 4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
        </svg>
      );
    case "input_fuzzer":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <rect x="3" y="6" width="18" height="12" rx="2.5" stroke="currentColor" strokeWidth="1.7" />
          <path d="M7.5 10.5 10 12l-2.5 1.5M12.5 14h4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case "impatient_nav":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <path d="M13 6 7 12l6 6M19 6l-6 6 6 6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case "ux_auditor":
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12s-3.5 6.5-9.5 6.5S2.5 12 2.5 12Z" stroke="currentColor" strokeWidth="1.7" />
          <circle cx="12" cy="12" r="2.8" stroke="currentColor" strokeWidth="1.7" />
        </svg>
      );
    case "security_auditor":
    default:
      return (
        <svg viewBox="0 0 24 24" fill="none" className={cls} aria-hidden>
          <path d="M12 3 5 6v5.2c0 4.4 2.9 7.6 7 9.3 4.1-1.7 7-4.9 7-9.3V6l-7-3Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
          <path d="M9.5 12.2a2.5 2.5 0 1 1 5 0v2.3h-5v-2.3Z" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      );
  }
}

function CheckIcon({ className = "stroke-accent-text" }: { className?: string }) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" className="mt-0.5 shrink-0" aria-hidden>
      <path
        d="M3 8.5 6.5 12 13 4"
        fill="none"
        className={className}
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function SectionHeading({
  title,
  sub,
  kicker,
  center = false,
}: {
  title: string;
  sub?: string;
  kicker?: string;
  center?: boolean;
}) {
  return (
    <div className={center ? "mx-auto mb-12 max-w-2xl text-center" : "mb-12 max-w-2xl"}>
      {kicker && (
        <p className="micro-label mb-3 inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 text-accent-text">
          <span className="h-1.5 w-1.5 rounded-full bg-accent ring-1 ring-accent-text/40" aria-hidden />
          {kicker}
        </p>
      )}
      <h2 className="text-3xl font-semibold tracking-[-0.02em] text-fg sm:text-4xl">{title}</h2>
      {sub && <p className="mt-3 text-base leading-relaxed text-muted">{sub}</p>}
    </div>
  );
}

export default function Home() {
  const { t, fmtNum, lang } = useI18n();
  const { user } = useAuth();
  const ctaHref = user ? "/scans/new" : "/register";
  const frac = (a: number, b: number) => `${fmtNum(a)}/${fmtNum(b)}`;

  const proof: Array<{ value: string; label: TKey }> = [
    { value: frac(24, 24), label: "proof.bugs" },
    { value: frac(25, 25), label: "proof.verified" },
    { value: fmtNum(0), label: "proof.breaking" },
    { value: lang === "ar" ? fmtNum(1) : "1.0", label: "proof.health" },
  ];

  const steps: Array<{ title: TKey; body: TKey }> = [
    { title: "how.step1.title", body: "how.step1.body" },
    { title: "how.step2.title", body: "how.step2.body" },
    { title: "how.step3.title", body: "how.step3.body" },
    { title: "how.step4.title", body: "how.step4.body" },
  ];

  const robotPersonas = [
    "double_clicker",
    "rtl_breaker",
    "flaky_network",
    "input_fuzzer",
    "impatient_nav",
  ] as const;

  const auditPersonas = ["ux_auditor", "security_auditor"] as const;


  return (
    <main className="flex-1 overflow-x-clip">
      {/* 1. Hero — focused hook, clear CTAs, interactive product visual */}
      <section className="relative overflow-hidden border-b border-border">
        <div className="grid-backdrop pointer-events-none absolute inset-0" aria-hidden />
        <div className="pointer-events-none absolute -top-32 end-0 h-96 w-96 rounded-full bg-accent/20 blur-3xl" aria-hidden />
        <div className="relative mx-auto grid w-full max-w-7xl gap-12 px-4 pb-16 pt-12 sm:px-6 lg:grid-cols-[1fr_1.08fr] lg:items-center lg:gap-14 lg:pb-24 lg:pt-20">
          <div className="rise">
            <p className="micro-label inline-flex items-center gap-2 rounded-full border border-border bg-surface/90 px-3.5 py-1.5 text-muted shadow-xs">
              <span className="pulse-dot h-2 w-2 rounded-full bg-accent" aria-hidden />
              {t("hero.eyebrow")}
            </p>

            <h1 className="mt-6 text-[2.75rem] font-bold leading-[1.02] tracking-[-0.035em] text-fg sm:text-6xl lg:text-[4.35rem]">
              {lang === "ar" ? (
                <>بن<span className="underline decoration-accent decoration-[0.09em] underline-offset-[0.14em]">كسّر</span> موقعك قبل عملاءك.</>
              ) : (
                <>We <span className="underline decoration-accent decoration-[0.09em] underline-offset-[0.14em]">break</span> your site before your customers do.</>
              )}
            </h1>

            <p className="mt-5 max-w-xl text-base leading-relaxed text-muted sm:text-lg">
              {t("hero.sub")}
            </p>

            <div className="mt-8 flex flex-wrap items-center gap-3.5">
              <Link href={ctaHref} className={`${btnPrimary} px-6 py-3.5 text-[15px]`}>
                {t("hero.ctaPrimary")}
                <span aria-hidden className="text-base leading-none">
                  {lang === "ar" ? "←" : "→"}
                </span>
              </Link>
              <Link href="/#how" className={`${btnGhost} px-6 py-3.5 text-[15px]`}>
                {t("hero.ctaSecondary")}
              </Link>
            </div>

            <ul className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] font-medium text-muted">
              {(lang === "ar"
                ? ["من غير تغيير كود", "٤ فحوصات مجانية", "آمن على المواقع اللايف"]
                : ["No code changes", "4 free scans", "Safe on live sites"]
              ).map((item) => (
                <li key={item} className="inline-flex items-center gap-1.5">
                  <CheckIcon /> {item}
                </li>
              ))}
            </ul>
            <p className="mt-4 text-[13px] leading-relaxed text-faint">{t("hero.note")}</p>
          </div>

          {/* Hero visual: generated robots artwork, floating chips only */}
          <div className="relative mx-auto w-full max-w-[720px]" dir="ltr">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/hero-robots-new.webp" alt="" aria-hidden width={1536} height={1024}
              className="relative z-0 block w-full rounded-3xl border border-border object-cover shadow-[0_24px_60px_-20px_rgba(132,204,22,0.35)] dark:opacity-95" />
            {([
              ["● LIVE ATTACK", { top: 14, left: 14 }],
              ["SQLi", { top: 14, right: 14 }],
              ["Cart total: −$40.00", { bottom: 14, left: 14 }],
              ["▂▄▆ 1,248 req/min", { bottom: 14, right: 14 }],
            ] as [string, React.CSSProperties][]).map(([label, pos]) => (
              <span key={label} aria-hidden style={{ position: "absolute", zIndex: 10, ...pos }}
                className="whitespace-nowrap rounded-lg border border-border bg-surface/90 px-2 py-1.5 font-mono text-[10px] font-semibold leading-none text-fg shadow-md backdrop-blur sm:text-[11px]">
                {label}
              </span>
            ))}
          </div>
        </div>
      </section>

      {/* 4. Modes — Safe Live vs Full Chaos */}
      <section id="modes" className={`${SECTION} scroll-mt-24`}>
        <Reveal>
          <SectionHeading kicker={t("modes.eyebrow")} title={t("modes.title")} sub={t("modes.sub")} />
        </Reveal>

        <div className="grid gap-6 lg:grid-cols-2">
          {/* Safe Live */}
          <Reveal delay={0} className="h-full">
            <article className="hover-lift relative flex h-full flex-col overflow-hidden rounded-2xl border-2 border-pass/40 bg-surface p-7 shadow-[0_12px_36px_-24px_rgba(21,128,61,0.35)] sm:p-9">
              <div className="absolute inset-x-0 top-0 h-1 bg-pass" aria-hidden />
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="flex items-center gap-3 text-2xl font-semibold tracking-tight text-pass">
                  <ModeIcon mode="safe_live" size={26} />
                  {t("safety.safe.title")}
                </h3>
                <span className="rounded-full border border-pass/40 bg-pass/10 px-3 py-1 text-xs font-semibold text-pass">
                  {t("mode.safe_live.tag")}
                </span>
              </div>
              <p className="mt-3 text-sm leading-relaxed text-muted">{t("safety.safe.body")}</p>
              <ul className="mt-6 space-y-3 border-t border-border pt-6">
                {(["modes.safe.point1", "modes.safe.point2", "modes.safe.point3"] as TKey[]).map((point) => (
                  <li key={point} className="flex items-start gap-3 text-[15px] text-fg">
                    <CheckIcon className="stroke-pass" />
                    {t(point)}
                  </li>
                ))}
              </ul>
            </article>
          </Reveal>

          {/* Full Chaos */}
          <Reveal delay={120} className="h-full">
            <article className="hover-lift relative flex h-full flex-col overflow-hidden rounded-2xl border-2 border-accent/50 bg-[#f7fee7] p-7 text-[#1a2e05] dark:bg-[#16220f] dark:text-[#eef7e0] shadow-[0_12px_36px_-24px_rgba(101,163,13,0.45)] sm:p-9">
              <div className="absolute inset-x-0 top-0 h-1 bg-accent" aria-hidden />
              <div className="relative flex flex-wrap items-center justify-between gap-3">
                <h3 className="flex items-center gap-3 text-2xl font-semibold tracking-tight text-[#3f6212] dark:text-[#c8ff4d]">
                  <ModeIcon mode="full_chaos" size={26} />
                  {t("safety.chaos.title")}
                </h3>
                <span className="rounded-full border border-[#c8ff4d]/35 bg-[#c8ff4d]/10 px-3 py-1 text-xs font-semibold text-[#3f6212] dark:text-[#c8ff4d]">
                  {t("mode.full_chaos.tag")}
                </span>
              </div>
              <p className="relative mt-3 text-sm leading-relaxed text-[#4d5b3a] dark:text-[#b9c4b2] dark:text-[#b9c4b2]">{t("safety.chaos.body")}</p>
              <ul className="relative mt-6 space-y-3 border-t border-[#d9f99d] pt-6 dark:border-[#2c3a2c]">
                {(["modes.chaos.point1", "modes.chaos.point2", "modes.chaos.point3"] as TKey[]).map((point) => (
                  <li key={point} className="flex items-start gap-3 text-[15px] text-[#1a2e05] dark:text-[#eef7e0]">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-sm font-bold" style={{ backgroundColor: "#a3e635", color: "#0a0a0a" }} aria-hidden>✓</span>
                    {t(point)}
                  </li>
                ))}
              </ul>
            </article>
          </Reveal>
        </div>

        {/* Security & Scope Trust Bar */}
        <div className="mt-6 grid gap-4 rounded-xl border border-border bg-surface/80 p-5 text-sm leading-relaxed text-muted sm:grid-cols-2 sm:p-6">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-raised text-accent-text">
              <PersonaIcon persona="security_auditor" />
            </span>
            <p>
              <span className="font-semibold text-fg">{t("safety.ssrf.title")}.</span> {t("safety.ssrf.body")}
            </p>
          </div>
          <div className="flex items-start gap-3">
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-raised text-accent-text">
              <ModeIcon mode="safe_live" size={16} />
            </span>
            <p>
              <span className="font-semibold text-fg">{t("safety.account.title")}.</span> {t("safety.account.body")}
            </p>
          </div>
        </div>

      </section>

      {/* 6. PRD Coverage */}
      <section id="prd" className={`${SECTION} scroll-mt-24`}>
        <Reveal>
          <SectionHeading kicker={t("prd.eyebrow")} title={t("prd.title")} sub={t("prd.sub")} />
        </Reveal>
        <div className="grid items-start gap-10 lg:grid-cols-[1fr_470px] lg:gap-16">
          <div>
            <ol className="divide-y divide-border border-y border-border">
              {(
                [
                  { title: "prd.step1.title", body: "prd.step1.body" },
                  { title: "prd.step2.title", body: "prd.step2.body" },
                  { title: "prd.step3.title", body: "prd.step3.body" },
                ] as Array<{ title: TKey; body: TKey }>
              ).map((step, i) => (
                <li key={step.title} className="flex gap-5 py-6">
                  <span className="tnum inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-bold text-accent-ink">
                    {fmtNum(i + 1)}
                  </span>
                  <div>
                    <h3 className="text-base font-semibold leading-snug text-fg">{t(step.title)}</h3>
                    <p className="mt-1.5 max-w-md text-sm leading-relaxed text-muted">{t(step.body)}</p>
                  </div>
                </li>
              ))}
            </ol>
            <Link href={ctaHref} className={`${btnPrimary} mt-8 px-6 py-3.5 text-[15px]`}>
              {t("prd.cta")}
            </Link>
          </div>

          <Reveal delay={120}>
            <div className={`${cardCls} overflow-hidden`}>
              <div className="flex flex-wrap items-center gap-2 border-b border-border bg-raised/70 px-6 py-3.5">
                <span className="h-2 w-2 shrink-0 rounded-full bg-accent ring-1 ring-accent-text/40" aria-hidden />
                <span className="ms-1 text-xs font-medium text-muted">{t("prd.example.title")}</span>
                <span className="ms-auto rounded-full border border-border bg-surface px-2.5 py-0.5 font-mono text-[11px] font-semibold text-muted">
                  PRD
                </span>
              </div>
              <ul className="divide-y divide-border px-6">
                {(
                  [
                    { status: "detail.requirements.pass", title: "prd.example.pass", quote: "prd.example.passQuote", cls: "border-pass/50 bg-pass/10 text-pass", mark: "M3 8.5 6.5 12 13 4" },
                    { status: "detail.requirements.fail", title: "prd.example.fail", quote: "prd.example.failQuote", cls: "border-fail/50 bg-fail/10 text-fail", mark: "M4 4l8 8M12 4l-8 8" },
                    { status: "detail.requirements.notTested", title: "prd.example.notTested", quote: "prd.example.notTestedQuote", cls: "border-border-strong bg-raised text-muted", mark: "M3 8h10" },
                  ] as Array<{ status: TKey; title: TKey; quote: TKey; cls: string; mark: string }>
                ).map((row) => (
                  <li key={row.title} className="py-5">
                    <p className="flex flex-wrap items-center gap-2.5">
                      <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${row.cls}`}>
                        <svg width="11" height="11" viewBox="0 0 16 16" fill="none" aria-hidden>
                          <path d={row.mark} stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                        {t(row.status)}
                      </span>
                      <span className="text-sm font-medium text-fg">{t(row.title)}</span>
                    </p>
                    <blockquote className="mt-2.5 border-s-2 border-accent-text/50 ps-3 text-[13px] leading-relaxed text-muted" dir="auto">
                      {t(row.quote)}
                    </blockquote>
                  </li>
                ))}
              </ul>
              <p className="border-t border-border bg-raised/40 px-6 py-3.5 text-[12.5px] text-faint">
                {t("prd.example.note")}
              </p>
            </div>
          </Reveal>
        </div>
      </section>


      {/* 3. Benchmark Proof Strip */}
      <section className="bg-bg px-4 py-10 sm:px-6 lg:py-14">
        <div className="mx-auto w-full max-w-7xl rounded-2xl border border-[#d9f99d] bg-[#f7fee7] px-6 py-8 text-[#1a2e05] dark:border-[#2c3a2c] dark:bg-[#16220f] dark:text-[#eef7e0] shadow-[0_12px_36px_-24px_rgba(101,163,13,0.4)] sm:px-10 sm:py-10">
          <div className="flex flex-wrap items-baseline justify-between gap-3">
            <h2 className="text-xl font-semibold tracking-tight text-[#1a2e05] dark:text-[#eef7e0] sm:text-2xl">{t("proof.title")}</h2>
            <p className="text-[13px] leading-relaxed text-[#4d5b3a] dark:text-[#b9c4b2]">{t("proof.note")}</p>
          </div>
          <dl className="mt-8 grid grid-cols-2 gap-4 lg:grid-cols-4">
            {proof.map((item, i) => (
              <Reveal key={item.label} delay={i * 80}>
                <div className="border-[#d9f99d] p-2 dark:border-[#2c3a2c] sm:border-s sm:ps-6 sm:first:border-s-0 sm:first:ps-2">
                  <dd className="tnum text-4xl font-bold tracking-tight text-[#1a2e05] dark:text-[#eef7e0] sm:text-5xl">
                    {item.value}
                  </dd>
                  <dt className="mt-2 text-sm leading-snug text-[#4d5b3a] dark:text-[#b9c4b2]">{t(item.label)}</dt>
                </div>
              </Reveal>
            ))}
          </dl>
        </div>
      </section>

      {/* 2. The short version — 3-step horizontal flow */}
      <section className="border-b border-border bg-surface/60">
        <div className="mx-auto w-full max-w-7xl px-4 py-12 sm:px-6 lg:py-16">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-fg sm:text-xl">{t("simple.title")}</h2>
            <span className="micro-label text-faint">
              {lang === "ar" ? "٣ خطوات واضحة" : "3-step workflow"}
            </span>
          </div>
          <div className="mt-7 grid gap-5 md:grid-cols-3">
            {(
              [
                { title: "simple.you.title", body: "simple.you.body" },
                { title: "simple.we.title", body: "simple.we.body" },
                { title: "simple.get.title", body: "simple.get.body" },
              ] as Array<{ title: TKey; body: TKey }>
            ).map((item, i) => (
              <Reveal key={item.title} delay={i * 90}>
                <div className={`${cardCls} hover-lift flex h-full items-start gap-4 p-5 sm:p-6`}>
                  <span className="tnum inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-bold text-accent-ink">
                    {fmtNum(i + 1)}
                  </span>
                  <div className="min-w-0">
                    <h3 className="text-base font-semibold tracking-[-0.01em] text-fg">{t(item.title)}</h3>
                    <p className="mt-1.5 text-sm leading-relaxed text-muted">{t(item.body)}</p>
                  </div>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* 5. How it works + The 7 checks */}
      <section id="how" className="scroll-mt-24 border-y border-border bg-surface/50">
        <div className={SECTION}>
          <SectionHeading title={t("how.title")} />

          <ol className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {steps.map((step, i) => (
              <Reveal key={step.title} delay={i * 90}>
                <li className={`${cardCls} flex h-full flex-col p-6`}>
                  <div className="flex items-center justify-between">
                    <span className="tnum inline-flex h-8 w-8 items-center justify-center rounded-lg bg-accent/20 font-mono text-sm font-bold text-accent-text">
                      {fmtNum(i + 1)}
                    </span>
                    <span className="h-px flex-1 bg-border ms-3" aria-hidden />
                  </div>
                  <h3 className="mt-4 text-base font-semibold leading-snug tracking-[-0.01em] text-fg">
                    {t(step.title)}
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{t(step.body)}</p>
                </li>
              </Reveal>
            ))}
          </ol>

          <div className="mt-16 lg:mt-20">
            <h3 className="text-2xl font-semibold tracking-tight text-fg sm:text-3xl">{t("personas.title")}</h3>
            <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-muted">{t("personas.sub")}</p>

            {/* 5 Adversarial Robots */}
            <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              {robotPersonas.map((persona, i) => (
                <Reveal key={persona} delay={i * 60}>
                  <article className={`${cardCls} hover-lift flex h-full flex-col p-5`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-raised text-accent-text">
                        <PersonaIcon persona={persona} />
                      </span>
                      <span className="micro-label text-faint">0{fmtNum(i + 1)}</span>
                    </div>
                    <h4 className="mt-4 text-[15px] font-semibold tracking-[-0.01em] text-fg">
                      {t(`persona.${persona}` as TKey)}
                    </h4>
                    <p className="mt-1.5 text-sm leading-relaxed text-muted">
                      {t(`persona.${persona}.desc` as TKey)}
                    </p>
                  </article>
                </Reveal>
              ))}
            </div>

            {/* 2 Auditors (UX + Security) */}
            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              {auditPersonas.map((persona, i) => (
                <Reveal key={persona} delay={i * 90}>
                  <article className={`${cardCls} hover-lift flex h-full items-start gap-4 border-accent-text/25 bg-raised/40 p-5 sm:p-6`}>
                    <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent text-accent-ink">
                      <PersonaIcon persona={persona} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <h4 className="text-base font-semibold tracking-[-0.01em] text-fg">
                          {t(`persona.${persona}` as TKey)}
                        </h4>
                        <span className="rounded-full border border-accent-text/30 bg-accent/10 px-2.5 py-0.5 micro-label text-accent-text">
                          {lang === "ar" ? "مراجعة" : "AUDIT"}
                        </span>
                      </div>
                      <p className="mt-1.5 text-sm leading-relaxed text-muted">
                        {t(`persona.${persona}.desc` as TKey)}
                      </p>
                    </div>
                  </article>
                </Reveal>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* FAQ — plain answers for site owners */}
      <section id="faq" className="mx-auto w-full max-w-6xl scroll-mt-24 px-4 py-16 sm:px-6 lg:py-24">
        <Reveal>
          <SectionHeading title={t("faq.title")} />
        </Reveal>
        <div className="mx-auto mt-10 max-w-3xl space-y-3.5">
          {(
            [
              ["faq.q1", "faq.a1"],
              ["faq.q2", "faq.a2"],
              ["faq.q3", "faq.a3"],
              ["faq.q4", "faq.a4"],
              ["faq.q5", "faq.a5"],
            ] as Array<[TKey, TKey]>
          ).map(([q, a], i) => (
            <Reveal key={q} delay={i * 80}>
              <details className={`${cardCls} group px-6 py-5 open:bg-raised/40`}>
                <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-[15px] font-medium leading-relaxed text-fg [&::-webkit-details-marker]:hidden">
                  {t(q)}
                  <span
                    aria-hidden
                    className="shrink-0 text-accent-text transition-transform duration-300 group-open:rotate-45 motion-reduce:transition-none"
                  >
                    +
                  </span>
                </summary>
                <p className="mt-3 text-sm leading-relaxed text-muted">{t(a)}</p>
              </details>
            </Reveal>
          ))}
        </div>
      </section>

      {/* 9. Closed beta spotlight CTA */}
      <section id="beta" className="scroll-mt-24 bg-white text-[#111827] dark:bg-[#0a0f0a] dark:text-[#f4f7f0]">
        <div className={SECTION}>
          <Reveal><div className="rounded-2xl border border-[#d9f99d] bg-[#f7fee7] p-8 text-[#111827] dark:border-[#2c3a2c] dark:bg-[#16220f] dark:text-[#f4f7f0] sm:p-12">
            <div className="grid gap-10 lg:grid-cols-[1.1fr_0.9fr] lg:items-center">
              <div>
                <span className="inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[11px] font-bold uppercase tracking-[0.14em]" style={{ backgroundColor: "#a3e635", color: "#0a0a0a" }}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: "#0a0a0a" }} aria-hidden />
                  {t("nav.beta")}
                </span>
                <h2 className="mt-5 text-3xl font-semibold tracking-tight text-[#111827] dark:text-[#f4f7f0] sm:text-4xl">
                  {t("beta.title")}
                </h2>
                <p className="mt-3 max-w-xl text-base leading-relaxed text-[#4b5563] dark:text-[#b9c4b2]">
                  {t("beta.body")}
                </p>
                <div className="mt-8 flex flex-wrap items-center gap-4">
                  <Link href={ctaHref} className={`${btnPrimary} px-6 py-3.5 text-[15px]`}>
                    {t("beta.cta")}
                  </Link>
                </div>
              </div>

              <ul className="space-y-3.5">
                {(["beta.point1", "beta.point2", "beta.point3"] as TKey[]).map((key) => (
                  <li
                    key={key}
                    className="flex items-center gap-3 rounded-xl border border-[#d9f99d] bg-white px-5 py-4 text-[15px] font-medium text-[#111827] dark:border-[#2c3a2c] dark:bg-[#1d281d] dark:text-[#f4f7f0]"
                  >
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-sm font-bold" style={{ backgroundColor: "#a3e635", color: "#0a0a0a" }} aria-hidden>✓</span>
                    <span>{t(key)}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div></Reveal>
        </div>
      </section>
    </main>
  );
}