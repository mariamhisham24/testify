"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";
import { TestifyLogo } from "@/components/TestifyLogo";
import { ErrorBox, btnPrimary, cardCls, hintCls, inputCls, labelCls } from "@/components/ui";
import { authApi } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

function ResetPasswordInner() {
  const { t } = useI18n();
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [linkDead, setLinkDead] = useState(!token);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (password.length < 10) {
      setError(t("auth.err.password"));
      return;
    }
    setBusy(true);
    try {
      await authApi.resetPassword(token, password);
      setDone(true);
    } catch {
      // Invalid, expired and already-used links look the same.
      setLinkDead(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-12 sm:px-6">
      <div className={`${cardCls} p-6 sm:p-8`}>
        <div className="mb-6 flex justify-center">
          <TestifyLogo height={72} priority />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-fg">
          {t("auth.reset.title")}
        </h1>
        {done ? (
          <>
            <p className="mt-2 text-sm leading-relaxed text-muted">
              {t("auth.reset.success")}
            </p>
            <Link href="/login" className={`${btnPrimary} mt-7 w-full py-3`}>
              {t("auth.backToLogin")}
            </Link>
          </>
        ) : linkDead ? (
          <>
            <p className="mt-2 text-sm leading-relaxed text-muted">
              {t("auth.reset.failed")}
            </p>
            <Link
              href="/forgot-password"
              className={`${btnPrimary} mt-7 w-full py-3`}
            >
              {t("auth.reset.requestNew")}
            </Link>
          </>
        ) : (
          <>
            <p className="mt-2 text-sm leading-relaxed text-muted">
              {t("auth.reset.sub")}
            </p>
            <form onSubmit={onSubmit} className="mt-7 space-y-5" noValidate>
              {error && <ErrorBox message={error} />}
              <div>
                <label htmlFor="reset-password" className={labelCls}>
                  {t("auth.reset.newPassword")}
                </label>
                <input
                  id="reset-password"
                  type="password"
                  dir="ltr"
                  className={`${inputCls} mt-2 text-start`}
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
                <p className={hintCls}>{t("auth.passwordHint")}</p>
              </div>
              <button type="submit" disabled={busy} className={`${btnPrimary} w-full py-3`}>
                {busy ? t("auth.working") : t("auth.reset.cta")}
              </button>
            </form>
          </>
        )}
      </div>
    </main>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense>
      <ResetPasswordInner />
    </Suspense>
  );
}
