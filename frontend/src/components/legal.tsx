"use client";

import { PageShell, PageTitle } from "@/components/ui";
import { useI18n } from "@/lib/i18n";

export interface LegalSection {
  h: string;
  p: string;
}

export function LegalPage({
  title,
  updated,
  intro,
  sections,
}: {
  title: { en: string; ar: string };
  updated: { en: string; ar: string };
  intro: { en: string; ar: string };
  sections: { en: LegalSection[]; ar: LegalSection[] };
}) {
  const { lang } = useI18n();
  const pick = <T,>(v: { en: T; ar: T }): T => (lang === "ar" ? v.ar : v.en);
  return (
    <PageShell>
      <div className="max-w-3xl">
        <PageTitle title={pick(title)} />
        <p className="text-[13px] text-faint">{pick(updated)}</p>
        <p className="mt-4 text-[15px] leading-relaxed text-muted">
          {pick(intro)}
        </p>
        <div className="mt-8 space-y-7">
          {pick(sections).map((s) => (
            <section key={s.h}>
              <h2 className="text-base font-semibold tracking-[-0.01em] text-fg">
                {s.h}
              </h2>
              <p className="mt-1.5 text-sm leading-relaxed text-muted">
                {s.p}
              </p>
            </section>
          ))}
        </div>
      </div>
    </PageShell>
  );
}
