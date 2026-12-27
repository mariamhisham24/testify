"use client";

import Link from "next/link";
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
 * Landing. Every number here is from our test-store benchmark
 * run on 2026-12-24 (10/10 planted bugs, health 26, clarity 78,
 * breaking point 10 VU) and labelled as such.
 * No testimonials, no customer logos, no pricing claims.
 */

/* Subtle per-persona variance so the six cards are not identical
   grey boxes: a tone hairline + dot, nothing louder. */
const PERSONA_TONES = [
  "border-t-fail/50", "border-t-info/50", "border-t-warn/50",
  "border-t-accent-text/50", "border-t-fail/40", "border-t-pass/50",
];
const PERSONA_DOTS = ["bg-fail", "bg-info", "bg-warn", "bg-accent-text", "bg-fail/70", "bg-pass"];

const BENCHMARK_FINDINGS: Array<{
  severity: string;
  persona: string;
  title: string;
}> = [
  { severity: "critical", persona: "double_clicker", title: "Double-click on 'Place Order' created duplicate submissions" },
  { severity: "high", persona: "input_fuzzer", title: "Negative quantity accepted and produces a negative total" },
  { severity: "high", persona: "rtl_breaker", title: "Horizontal overflow of 251px at 390px viewport" },
  { severity: "medium", persona: "double_clicker", title: "Dead control: 'Apply Coupon' does nothing when clicked" },
  { severity: "high", persona: "flaky_network", title: "UI stuck in loading state after network failure" },
];

function ReportPreview() {
  const { t, fmtNum } = useI18n();
  return (
    <div className={`${cardCls} overflow-hidden`}>
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-raised/60 px-5 py-3">
        <span className="h-2 w-2 shrink-0 bg-accent ring-1 ring-accent-text/40" aria-hidden />
        <span className="ms-1 min-w-0 truncate font-mono text-xs text-muted" dir="ltr">
          test store · safe check + load
        </span>
        <span className="badge-live ms-auto rounded-full border border-accent-text/40 bg-accent/10 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-accent-text">
          VERIFIED 2/2
        </span>
      </div>
      <div className="p-5 sm:p-6">
        <p className="micro-label text-faint">
          {t("reportPreview.title")}
        </p>
        <div className="mt-4 grid grid-cols-2 gap-3">
          <div className="rounded-lg border border-fail/25 bg-fail/5 p-4">
            <p className="micro-label text-muted">
              {t("reportPreview.health")}
            </p>
            <p className="tnum mt-1 text-3xl font-semibold tracking-tight text-fail">
              <CountUp value={26} />
              <span className="text-base text-faint"> /100</span>
            </p>
            <div className="mt-3 h-1.5 rounded-full bg-border">
              <div className="bar-grow h-full w-[26%] rounded-full bg-fail" />
            </div>
          </div>
          <div className="rounded-lg border border-warn/25 bg-warn/5 p-4">
            <p className="micro-label text-muted">
              {t("reportPreview.clarity")}
            </p>
            <p className="tnum mt-1 text-3xl font-semibold tracking-tight text-warn">
              <CountUp value={78} />
              <span className="text-base text-faint"> /100</span>
            </p>
            <div className="mt-3 h-1.5 rounded-full bg-border">
              <div className="bar-grow h-full w-[78%] rounded-full bg-warn" />
            </div>
          </div>
        </div>
        <p className="mt-4 text-sm leading-relaxed text-muted">{t("reportPreview.verdict")}</p>
        <ul className="mt-5 divide-y divide-border border-y border-border">
          {BENCHMARK_FINDINGS.map((f, i) => (
            <li
              key={f.title}
              className="row-in flex items-start gap-3 py-3"
              style={{ "--row-delay": `${350 + i * 140}ms` } as React.CSSProperties}
            >
              <SeverityChip severity={f.severity} />
              <div className="min-w-0">
                <p className="break-words text-sm font-medium leading-snug text-fg" dir="ltr">
                  {f.title}
                </p>
                <p className="mt-0.5 font-mono text-[11px] text-faint">
                  {personaLabel(f.persona, t)} · 2/2
                </p>
              </div>
            </li>
          ))}
        </ul>
        <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 font-mono text-xs text-muted">
          <span>
            breaking point{" "}
            <span className="tnum font-semibold text-fg">{fmtNum(10)} VU</span>
          </span>
          <span>
            p95 <span className="tnum font-semibold text-fg">{fmtNum(344)} ms</span>
          </span>
          <span>
            recall <span className="tnum font-semibold text-accent-text">10/10</span>
          </span>
        </div>
      </div>
    </div>
  );
}

function SectionHeading({ title, sub }: { title: string; sub?: string }) {
  return (
    <div className="max-w-2xl">
      <h2 className="text-2xl font-semibold tracking-[-0.015em] text-fg sm:text-3xl">{title}</h2>
      {sub && <p className="mt-3 text-[15px] leading-relaxed text-muted">{sub}</p>}
    </div>
  );
}

export default function Home() {
  const { t, fmtNum } = useI18n();
  const { user } = useAuth();
  const ctaHref = user ? "/scans/new" : "/register";

  const proof: Array<{ value: string; label: TKey }> = [
    { value: "10/10", label: "proof.bugs" },
    { value: "2/2", label: "proof.verified" },
    { value: fmtNum(10), label: "proof.breaking" },
    { value: `${fmtNum(26)}/100`, label: "proof.health" },
  ];

  const steps: Array<{ title: TKey; body: TKey }> = [
    { title: "how.step1.title", body: "how.step1.body" },
    { title: "how.step2.title", body: "how.step2.body" },
    { title: "how.step3.title", body: "how.step3.body" },
    { title: "how.step4.title", body: "how.step4.body" },
  ];

  const personas = [
    "double_clicker",
    "rtl_breaker",
    "flaky_network",
    "input_fuzzer",
    "impatient_nav",
    "ux_auditor",
  ] as const;

  const reportItems: Array<{ title: TKey; body: TKey }> = [
    { title: "report.item1.title", body: "report.item1.body" },
    { title: "report.item2.title", body: "report.item2.body" },
    { title: "report.item3.title", body: "report.item3.body" },
    { title: "report.item4.title", body: "report.item4.body" },
    { title: "report.item5.title", body: "report.item5.body" },
    { title: "report.item6.title", body: "report.item6.body" },
  ];

  const safety: Array<{ title: TKey; body: TKey; mode: string; tone: string }> = [
    { title: "safety.safe.title", body: "safety.safe.body", mode: "safe_live", tone: "border-pass/50 bg-pass/5 text-pass" },
    { title: "safety.chaos.title", body: "safety.chaos.body", mode: "full_chaos", tone: "border-warn/50 bg-warn/5 text-warn" },
    { title: "safety.ssrf.title", body: "safety.ssrf.body", mode: "safe_live", tone: "border-info/50 bg-info/5 text-info" },
  ];

  return (
    <main className="flex-1">
      {/* Hero */}
      <section className="relative overflow-hidden">
        {/* Square hairline grid backdrop (kept behind the hero
            behind the hero image + copy). Pure CSS, static. */}
        <div className="grid-backdrop pointer-events-none absolute inset-0" aria-hidden />
        <div className="relative mx-auto grid w-full max-w-6xl gap-10 px-4 pb-16 pt-14 sm:px-6 lg:grid-cols-[0.92fr_1.08fr] lg:items-center lg:gap-12 lg:pb-24 lg:pt-20">
          <div>
            <p className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1.5 micro-label text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden />
              {t("hero.eyebrow")}
            </p>
            <h1 className="mt-6 text-4xl font-semibold leading-[1.05] tracking-[-0.02em] text-fg sm:text-5xl lg:text-[3.4rem]">
              {t("hero.title")}
            </h1>
            <p className="mt-5 max-w-xl text-base leading-relaxed text-muted sm:text-lg">
              {t("hero.sub")}
            </p>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <Link href={ctaHref} className={`${btnPrimary} px-5 py-3 text-[15px]`}>
                {t("hero.ctaPrimary")}
              </Link>
              <Link href="/#report" className={`${btnGhost} px-5 py-3 text-[15px]`}>
                {t("hero.ctaSecondary")}
              </Link>
            </div>
            <p className="mt-4 text-[13px] leading-relaxed text-faint">{t("hero.note")}</p>
          </div>
          <figure className="rise overflow-hidden rounded-2xl border border-border bg-surface shadow-[0_24px_60px_-24px_rgba(15,23,42,0.25)] dark:shadow-[0_24px_60px_-20px_rgba(0,0,0,0.8)]">
            <div className="flex items-center gap-1.5 border-b border-border bg-raised/60 px-4 py-2.5" aria-hidden>
              <span className="h-2.5 w-2.5 rounded-full bg-border" />
              <span className="h-2.5 w-2.5 rounded-full bg-border" />
              <span className="h-2.5 w-2.5 rounded-full bg-accent" />
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/hero-robots.webp"
              alt={t("hero.imgAlt")}
              width={1920}
              height={1200}
              className="block h-auto w-full dark:brightness-[0.92]"
              fetchPriority="high"
            />
          </figure>
        </div>
      </section>

      {/* The short version — for non-technical owners */}
      <section className="mx-auto w-full max-w-6xl px-4 pb-16 pt-14 sm:px-6 lg:pb-20">
        <Reveal>
          <SectionHeading title={t("simple.title")} />
        </Reveal>
        <div className="mt-8 grid gap-4 md:grid-cols-3">
          {(
            [
              { n: "1", title: "simple.you.title", body: "simple.you.body" },
              { n: "2", title: "simple.we.title", body: "simple.we.body" },
              { n: "3", title: "simple.get.title", body: "simple.get.body" },
            ] as Array<{ n: string; title: TKey; body: TKey }>
          ).map((item, i) => (
            <Reveal key={item.title} delay={i * 120}>
              <article className={`${cardCls} hover-lift h-full p-6 ${i === 1 ? "border-accent-text/40 bg-accent/5 dark:bg-accent/10" : ""}`}>
                <span className="tnum inline-flex h-9 w-9 items-center justify-center rounded-full bg-accent font-mono text-sm font-bold text-accent-ink">
                  {fmtNum(Number(item.n))}
                </span>
                <h3 className="mt-4 text-[15px] font-semibold tracking-[-0.01em] text-fg">{t(item.title)}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{t(item.body)}</p>
              </article>
            </Reveal>
          ))}
        </div>
      </section>

      {/* Proof strip */}
      <section className="border-y border-border bg-surface/50">
        <div className="mx-auto w-full max-w-6xl px-4 py-10 sm:px-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-fg">{t("proof.title")}</h2>
            <p className="max-w-xl text-[13px] leading-relaxed text-faint">{t("proof.note")}</p>
          </div>
          <dl className="mt-8 grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-border bg-border lg:grid-cols-4">
            {proof.map((item) => (
              <div key={item.label} className="bg-bg p-5">
                <dd className="tnum font-mono text-3xl font-semibold tracking-tight text-fg">{item.value}</dd>
                <dt className="mt-1.5 text-sm leading-snug text-muted">{t(item.label)}</dt>
              </div>
            ))}
          </dl>
        </div>
      </section>

      {/* How it works */}
      <section id="how" className="mx-auto w-full max-w-6xl scroll-mt-24 px-4 py-16 sm:px-6 lg:py-20">
        <SectionHeading title={t("how.title")} />
        <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {steps.map((step, i) => (
            <Reveal key={step.title} delay={i * 110} className="h-full">
            <li className={`${cardCls} hover-lift h-full p-5`}>
              <p className="tnum font-mono text-sm font-semibold text-accent-text">
                {String(i + 1).padStart(2, "0")}
              </p>
              <h3 className="mt-3 text-[15px] font-semibold leading-snug tracking-[-0.01em] text-fg">{t(step.title)}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted">{t(step.body)}</p>
            </li>
            </Reveal>
          ))}
        </ol>

        <h3 className="mt-14 text-lg font-semibold tracking-tight text-fg">{t("personas.title")}</h3>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted">{t("personas.sub")}</p>
        <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {personas.map((persona, i) => (
            <Reveal key={persona} delay={(i % 3) * 110} className="h-full">
            <article className={`${cardCls} hover-lift h-full border-t-2 p-5 ${PERSONA_TONES[i]}`}>
              <p className="micro-label flex items-center gap-2 text-faint" dir="ltr">
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${PERSONA_DOTS[i]}`} aria-hidden />
                {persona}
              </p>
              <h4 className="mt-2 text-[15px] font-semibold tracking-[-0.01em] text-fg">{t(`persona.${persona}` as TKey)}</h4>
              <p className="mt-2 text-sm leading-relaxed text-muted">
                {t(`persona.${persona}.desc` as TKey)}
              </p>
            </article>
            </Reveal>
          ))}
        </div>
      </section>

      {/* Report contents */}
      <section id="report" className="scroll-mt-24 border-y border-border bg-surface/50">
        <div className="mx-auto w-full max-w-6xl px-4 py-16 sm:px-6 lg:py-24">
          <SectionHeading title={t("report.title")} />
          <div className="mt-10 grid items-start gap-8 lg:grid-cols-[1fr_430px]">
          <div className="grid gap-4 sm:grid-cols-2">
            {reportItems.map((item, i) => (
              <Reveal key={item.title} delay={(i % 3) * 110} className="h-full">
              <article className="hover-lift h-full rounded-xl border border-border bg-bg p-5">
                <p className="tnum font-mono text-xs font-semibold text-accent-text">
                  {String(i + 1).padStart(2, "0")}
                </p>
                <h3 className="mt-2.5 text-[15px] font-semibold leading-snug tracking-[-0.01em] text-fg">{t(item.title)}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{t(item.body)}</p>
              </article>
              </Reveal>
            ))}
          </div>
          <ReportPreview />
          </div>
        </div>
      </section>

      {/* Safety */}
      <section id="safety" className="mx-auto w-full max-w-6xl scroll-mt-24 px-4 py-14 sm:px-6 lg:py-16">
        <SectionHeading title={t("safety.title")} />
        <div className="mt-10 grid gap-4 lg:grid-cols-3">
          {safety.map((item, i) => (
            <Reveal key={item.title} delay={i * 120} className="h-full">
            <article className={`${cardCls} hover-lift h-full border-2 p-6 ${item.tone.split(" ").slice(0, 2).join(" ")}`}>
              <h3 className={`flex items-center gap-2.5 text-base font-semibold ${item.tone.split(" ")[2]}`}>
                <ModeIcon mode={item.mode} size={20} />
                {t(item.title)}
              </h3>
              <p className="mt-3 text-sm leading-relaxed text-muted">{t(item.body)}</p>
            </article>
            </Reveal>
          ))}
        </div>
      </section>

      {/* FAQ — plain answers for site owners */}
      <section id="faq" className="mx-auto w-full max-w-6xl scroll-mt-24 px-4 pb-16 pt-4 sm:px-6 lg:pb-20">
        <Reveal>
          <SectionHeading title={t("faq.title")} />
        </Reveal>
        <div className="mt-8 max-w-3xl space-y-3">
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
              <details className={`${cardCls} group px-5 py-4 open:bg-raised/40`}>
                <summary className="flex cursor-pointer list-none items-center justify-between gap-3 font-medium text-fg [&::-webkit-details-marker]:hidden">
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

      {/* Beta */}
      <section id="beta" className="scroll-mt-24 border-t border-border">
        <div className="mx-auto w-full max-w-6xl px-4 py-16 sm:px-6 lg:py-20">
          <div className={`${cardCls} relative overflow-hidden p-6 sm:p-10`}>
            <div className="grid-backdrop absolute inset-0 opacity-60" aria-hidden />
            <div className="relative grid gap-8 lg:grid-cols-[1.2fr_0.8fr] lg:items-center">
              <div>
                <h2 className="text-2xl font-semibold tracking-tight text-fg sm:text-3xl">
                  {t("beta.title")}
                </h2>
                <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-muted">
                  {t("beta.body")}
                </p>
                <Link href={ctaHref} className={`${btnPrimary} mt-6 px-5 py-3 text-[15px]`}>
                  {t("beta.cta")}
                </Link>
              </div>
              <ul className="space-y-3">
                {(["beta.point1", "beta.point2", "beta.point3"] as TKey[]).map((key) => (
                  <li
                    key={key}
                    className="flex items-start gap-3 rounded-lg border border-border bg-bg px-4 py-3 text-sm text-fg"
                  >
                    <svg width="16" height="16" viewBox="0 0 16 16" className="mt-0.5 shrink-0" aria-hidden>
                      <path d="M3 8.5 6.5 12 13 4" fill="none" className="stroke-accent-text" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                    {t(key)}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}
