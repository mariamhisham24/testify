"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { TestifyLogo } from "@/components/TestifyLogo";
import { ErrorBox, btnPrimary, cardCls, inputCls, labelCls } from "@/components/ui";
import { authApi } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export default function ForgotPasswordPage() {
  const { t } = useI18n();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const cleanEmail = email.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      setError(t("auth.err.email"));
      return;
    }
    setBusy(true);
    try {
      await authApi.forgotPassword(cleanEmail);
    } catch {
      // Generic by design: the same note shows either way, so this
      // page never reveals whether the email has an account.
    } finally {
      setBusy(false);
      setSent(true);
    }
  }

  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-12 sm:px-6">
      <div className={`${cardCls} p-6 sm:p-8`}>
        <div className="mb-6 flex justify-center">
          <TestifyLogo height={72} priority />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-fg">
          {t("auth.forgot.title")}
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          {sent ? t("auth.forgot.sent") : t("auth.forgot.sub")}
        </p>
        {!sent && (
          <form onSubmit={onSubmit} className="mt-7 space-y-5" noValidate>
            {error && <ErrorBox message={error} />}
            <div>
              <label htmlFor="forgot-email" className={labelCls}>
                {t("auth.email")}
              </label>
              <input
                id="forgot-email"
                type="email"
                dir="ltr"
                className={`${inputCls} mt-2 text-start`}
                autoComplete="email"
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <button type="submit" disabled={busy} className={`${btnPrimary} w-full py-3`}>
              {busy ? t("auth.working") : t("auth.forgot.cta")}
            </button>
          </form>
        )}
        <p className="mt-6 text-center text-sm text-muted">
          <Link
            href="/login"
            className="font-medium text-accent-text underline-offset-4 hover:underline"
          >
            {t("auth.backToLogin")}
          </Link>
        </p>
      </div>
    </main>
  );
}
