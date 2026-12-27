"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ModeIcon,
  Reveal,
  SeverityChip,
  btnGhost,
  btnPrimary,
  cardCls,
} from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { useI18n, type TKey } from "@/lib/i18n";

/* Subtle per-persona variance so the six cards are not identical
   grey boxes: a tone hairline + dot, nothing louder. */
const PERSONA_TONES = [
  "border-t-fail/50", "border-t-info/50", "border-t-warn/50",
  "border-t-accent-text/50", "border-t-fail/40", "border-t-pass/50",
];
const PERSONA_DOTS = ["bg-fail", "bg-info", "bg-warn", "bg-accent-text", "bg-fail/70", "bg-pass"];

// Excerpts from the December 26 seeded benchmark. No customer data.
const excerpts = [
  { severity: "high", en: ["Negative quantity accepted", "Entering −5 items produced a negative cart total.", "Reject quantities below 1 before calculating the total."], ar: ["قبول كمية سالبة", "عند إدخال كمية تساوي سالب ٥، أصبح إجمالي السلة سالبًا.", "ارفض أي كمية أقل من واحد قبل حساب الإجمالي."] },
  { severity: "medium", en: ["Coupon button did nothing", "Pressing Apply Coupon gave no response.", "Show the new total or explain why the code was rejected."], ar: ["زر الخصم لا يستجيب", "لم تظهر أي نتيجة بعد الضغط على زر تطبيق الخصم.", "اعرض الإجمالي الجديد أو وضّح سبب رفض الرمز."] },
  { severity: "high", en: ["Search never finished", "After the connection dropped, the search indicator kept spinning.", "End the loading state and offer a retry."], ar: ["توقّف البحث", "ظلّ مؤشر البحث ظاهرًا بعد انقطاع الاتصال.", "أوقف مؤشر التحميل وأتح للمستخدم إعادة المحاولة."] },
] as const;

function EvidenceClip() {
  const { lang } = useI18n();
  const ar = lang === "ar";
  const [playing, setPlaying] = useState(false);
  const [frame, setFrame] = useState(0);
  return (
    <>
      {playing && (
        <div className="absolute inset-0 bottom-12 z-10 flex items-center justify-center bg-black">
          <video autoPlay muted playsInline controls className="h-full w-full object-contain"
            src="/scan-evidence.mp4" aria-label={ar ? "لقطات من نتائج الفحص" : "Scan evidence highlights"}
            onTimeUpdate={e => setFrame(Math.min(2, Math.floor(e.currentTarget.currentTime / 4)))} />
        </div>
      )}
      <button type="button" className="relative z-20 flex h-12 w-full cursor-pointer items-center gap-3 bg-[#182019] px-4 text-sm font-medium text-white hover:bg-[#253228]"
        onClick={() => { setFrame(0); setPlaying(!playing); }}>
        <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full bg-accent text-xs text-accent-ink">{playing ? "×" : "▶"}</span>
        {playing ? excerpts[frame][lang][0] : ar ? "شاهد لقطات من الفحص" : "Watch the scan highlights"}
        <span className="ms-auto font-mono text-xs text-accent">{playing ? (ar ? "إغلاق" : "Close") : "0:12"}</span>
      </button>
    </>
  );
}

function ReportPreview() {
  const { lang } = useI18n();
  const ar = lang === "ar";
  const [active, setActive] = useState<number | null>(0);
  return (
    <div className={cardCls + " overflow-hidden"}>
      <div className="flex items-center justify-between gap-3 bg-[#182019] px-5 py-4 text-sm font-semibold text-white">
        {ar ? "مقتطف من تقرير الفحص" : "Sample scan report"}
        <span className="text-xs text-accent">{ar ? "موثّق مرتين" : "Verified 2/2"}</span>
      </div>
      <div className="p-5">
        <p className="text-xl font-semibold">{ar ? "٢٦ مشكلة مؤكدة" : "26 verified issues"}</p>
        <p className="mt-2 text-sm text-muted">{ar ? "تغطية محدودة · فُحصت صفحتان من ثلاث. اختر مشكلة من الأمثلة الثلاثة." : "Limited coverage · 2 of 3 pages checked. Explore three examples below."}</p>
      </div>
      {excerpts.map(({severity, ...copy}, i) => {
        const [title, detail, fix] = copy[lang];
        return <div key={i} className="border-t border-border">
          <button type="button" aria-expanded={active === i} aria-controls={"sample-" + i}
            onClick={() => setActive(active === i ? null : i)}
            className="flex w-full cursor-pointer items-center gap-2 px-4 py-4 text-start text-sm font-semibold hover:bg-raised">
            <SeverityChip severity={severity} />{title}<span className="ms-auto text-xl" aria-hidden>{active === i ? "−" : "+"}</span>
          </button>
          <div id={"sample-" + i} hidden={active !== i} className="px-5 pb-5 text-sm leading-relaxed text-muted">
            <p>{detail}</p>
            <p className="mt-3 border-s-2 border-accent ps-3"><strong className="block text-accent-text">{ar ? "الإصلاح المقترح" : "Suggested fix"}</strong>{fix}</p>
          </div>
        </div>;
      })}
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
    { value: "24/24", label: "proof.bugs" },
    { value: "2/2", label: "proof.verified" },
    { value: fmtNum(10), label: "proof.breaking" },
    { value: fmtNum(0), label: "proof.health" },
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
        <div className="relative mx-auto grid w-full max-w-6xl gap-8 px-5 py-10 sm:px-6 lg:grid-cols-[0.95fr_1.05fr] lg:items-center lg:gap-12 lg:py-20">
          <div>
            <p className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1.5 micro-label text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden />
              {t("hero.eyebrow")}
            </p>
            <h1 className="mt-5 text-[clamp(1.8rem,8.65vw,3.15rem)] lg:text-[clamp(2.7rem,4.42vw,3.15rem)] rtl:lg:text-[clamp(2.5rem,4.15vw,2.92rem)] font-bold leading-[1.07] tracking-[-0.05em] text-balance text-fg rtl:leading-[1.48]">
              {t("hero.title")}<br /><span className="bg-[linear-gradient(transparent_80%,var(--accent)_80%)] dark:bg-none dark:text-accent">{t("hero.emphasis")}</span>
            </h1>
            <p className="mt-5 max-w-xl text-base leading-relaxed text-muted sm:text-lg">
              {t("hero.sub")}
            </p>
            <div className="mt-6 flex flex-wrap items-center gap-2">
              <Link href={ctaHref} className={`${btnPrimary} px-3.5 py-3 text-sm sm:px-5 sm:text-[15px]`}>
                {t("hero.ctaPrimary")}
              </Link>
              <Link href="/#report" className={`${btnGhost} px-3.5 py-3 text-sm sm:px-5 sm:text-[15px]`}>
                {t("hero.ctaSecondary")}
              </Link>
            </div>
            <p className="mt-3 text-[13px] leading-relaxed text-muted">{t("hero.note")}</p>
          </div>
          <figure className="relative self-center rise overflow-hidden rounded-2xl border border-border bg-surface shadow-[0_24px_60px_-24px_rgba(15,23,42,0.25)] dark:shadow-[0_24px_60px_-20px_rgba(0,0,0,0.8)]">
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
            <EvidenceClip />
          </figure>
        </div>
      </section>

      {/* Proof strip */}
      <section className="border-y border-border bg-surface/50">
        <div className="mx-auto w-full max-w-6xl px-4 py-10 sm:px-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-fg">{t("proof.title")}</h2>
            <p className="max-w-xl text-[13px] leading-relaxed text-faint">{t("proof.note")}</p>
          </div>
          <dl className="mt-5 grid grid-cols-2 gap-4 lg:grid-cols-4">
            {proof.map((item) => (
              <div key={item.label} className="border-s-2 border-accent ps-4">
                <dd dir="ltr" className="tnum font-mono text-3xl font-semibold tracking-tight text-fg">{item.value}</dd>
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
          <SectionHeading title={t("report.title")} sub={t("report.intro")} />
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
                <Link href={ctaHref} className={`${btnPrimary} mt-6 px-3.5 py-3 text-sm sm:px-5 sm:text-[15px]`}>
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
