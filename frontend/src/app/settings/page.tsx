"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { PageShell, PageTitle, btnGhost, cardCls } from "@/components/ui";
import { YourDocsSection } from "@/components/your-docs";
import { RequireAuth, useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";
import { useTheme } from "@/lib/theme";

function SettingsInner() {
  const { t, lang, setLang, fmtNum } = useI18n();
  const { user, signOut, refreshUser } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const router = useRouter();

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  const rows: Array<{ label: string; value: string; mono?: boolean }> = [
    { label: t("settings.name"), value: user?.full_name ?? "—" },
    { label: t("settings.email"), value: user?.email ?? "—", mono: true },
    { label: t("settings.plan"), value: user?.plan ?? "free" },
    {
      label: t("settings.credits"),
      value: user ? fmtNum(user.credits_remaining) : "—",
    },
  ];

  return (
    <PageShell>
      <PageTitle title={t("settings.title")} />
      <div className="max-w-2xl space-y-4">
        <section className={`${cardCls} p-6`}>
          <h2 className="text-base font-semibold text-fg">{t("settings.account")}</h2>
          <dl className="mt-4 divide-y divide-border">
            {rows.map((row) => (
              <div key={row.label} className="flex flex-wrap items-center justify-between gap-2 py-3">
                <dt className="text-sm text-muted">{row.label}</dt>
                <dd
                  className={`min-w-0 break-all font-medium text-fg ${row.mono ? "font-mono text-[13px]" : ""}`}
                  dir={row.mono ? "ltr" : undefined}
                >
                  {row.value}
                </dd>
              </div>
            ))}
          </dl>
        </section>

        <section className={`${cardCls} p-6`}>
          <h2 className="text-base font-semibold text-fg">{t("settings.language")}</h2>
          <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label={t("settings.language")}>
            {(
              [
                { value: "en", label: "English" },
                { value: "ar", label: "العربية" },
              ] as const
            ).map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={lang === option.value}
                onClick={() => setLang(option.value)}
                className={`rounded-lg border px-4 py-2.5 text-sm font-medium transition ${
                  lang === option.value
                    ? "border-accent-text/60 bg-accent/15 text-fg"
                    : "border-border bg-surface text-muted hover:bg-raised hover:text-fg"
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>

          <h2 className="mt-8 text-base font-semibold text-fg">
            {lang === "ar" ? "المظهر" : "Appearance"}
          </h2>
          <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label="Theme">
            {(
              [
                { value: "light", label: lang === "ar" ? "فاتح" : "Light" },
                { value: "dark", label: lang === "ar" ? "داكن" : "Dark" },
              ] as const
            ).map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={theme === option.value}
                onClick={() => {
                  if (theme !== option.value) toggleTheme();
                }}
                className={`rounded-lg border px-4 py-2.5 text-sm font-medium transition ${
                  theme === option.value
                    ? "border-accent-text/60 bg-accent/15 text-fg"
                    : "border-border bg-surface text-muted hover:bg-raised hover:text-fg"
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
        </section>

        <YourDocsSection />

        <section className={`${cardCls} p-6`}>
          <h2 className="text-base font-semibold text-fg">{t("settings.session")}</h2>
          <button
            type="button"
            className={`${btnGhost} mt-4`}
            onClick={() => {
              signOut();
              router.push("/");
            }}
          >
            {t("settings.signOut")}
          </button>
          <p className="mt-5 rounded-lg border border-border bg-raised px-4 py-3 text-[13px] leading-relaxed text-muted">
            {t("settings.betaNote")}
          </p>
        </section>
      </div>
    </PageShell>
  );
}

export default function SettingsPage() {
  return (
    <RequireAuth>
      <SettingsInner />
    </RequireAuth>
  );
}
