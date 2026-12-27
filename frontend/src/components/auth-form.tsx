"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, authApi } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";
import { TestifyLogo } from "./TestifyLogo";
import { ErrorBox, btnPrimary, cardCls, hintCls, inputCls, labelCls } from "./ui";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const { t } = useI18n();
  const { user, loading, signIn } = useAuth();
  const router = useRouter();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [terms, setTerms] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [checkEmail, setCheckEmail] = useState(false);
  const [resent, setResent] = useState(false);
  const [needsConfirm, setNeedsConfirm] = useState(false);

  useEffect(() => {
    if (!loading && user) router.replace("/dashboard");
  }, [loading, user, router]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const cleanEmail = email.trim();
    if (mode === "register" && name.trim().length < 2) {
      setError(t("auth.err.name"));
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      setError(t("auth.err.email"));
      return;
    }
    if (mode === "register" && password.length < 10) {
      setError(t("auth.err.password"));
      return;
    }
    if (mode === "register" && !terms) {
      setError(t("auth.err.terms"));
      return;
    }
    setBusy(true);
    setNeedsConfirm(false);
    try {
      if (mode === "register") {
        // Registration emails a confirmation link; it does not
        // sign you in. The answer is the same whether or not the
        // email already has an account.
        await authApi.register({
          email: cleanEmail,
          full_name: name.trim(),
          password,
          accepted_terms: terms,
        });
        setCheckEmail(true);
        return;
      }
      const auth = await authApi.login({ email: cleanEmail, password });
      signIn(auth);
      router.push("/dashboard");
    } catch (err) {
      const message = err instanceof ApiError ? err.message : t("common.error");
      setError(message);
      if (message.toLowerCase().includes("confirm your email")) {
        setNeedsConfirm(true);
      }
    } finally {
      setBusy(false);
    }
  }

  async function onResend() {
    setBusy(true);
    try {
      await authApi.resendConfirmation(email.trim());
    } catch {
      // The answer is generic by design; show the same note either way.
    } finally {
      setBusy(false);
      setResent(true);
    }
  }

  if (checkEmail) {
    return (
      <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-12 sm:px-6">
        <div className={`${cardCls} p-6 sm:p-8`}>
          <div className="mb-6 flex justify-center">
            <TestifyLogo height={88} priority />
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-fg">
            {t("auth.checkEmail.title")}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-muted">
            {t("auth.checkEmail.sub")}
          </p>
          {resent && (
            <p className="mt-4 text-sm leading-relaxed text-muted">
              {t("auth.checkEmail.resent")}
            </p>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={onResend}
            className={`${btnPrimary} mt-7 w-full py-3`}
          >
            {busy ? t("auth.working") : t("auth.checkEmail.resend")}
          </button>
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

  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-12 sm:px-6">
      <div className={`${cardCls} p-6 sm:p-8`}>
        <div className="mb-6 flex justify-center">
          <TestifyLogo height={88} priority />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-fg">
          {mode === "register" ? t("auth.register.title") : t("auth.login.title")}
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          {mode === "register" ? t("auth.register.sub") : t("auth.login.sub")}
        </p>
        <form onSubmit={onSubmit} className="mt-7 space-y-5" noValidate>
          {error && <ErrorBox message={error} />}
          {mode === "register" && (
            <div>
              <label htmlFor="auth-name" className={labelCls}>
                {t("auth.name")}
              </label>
              <input
                id="auth-name"
                className={`${inputCls} mt-2`}
                autoComplete="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>
          )}
          <div>
            <label htmlFor="auth-email" className={labelCls}>
              {t("auth.email")}
            </label>
            <input
              id="auth-email"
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
          <div>
            <label htmlFor="auth-password" className={labelCls}>
              {t("auth.password")}
            </label>
            <input
              id="auth-password"
              type="password"
              dir="ltr"
              className={`${inputCls} mt-2 text-start`}
              autoComplete={mode === "register" ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            {mode === "register" && <p className={hintCls}>{t("auth.passwordHint")}</p>}
          </div>
          {mode === "register" && (
            <label className="flex cursor-pointer items-start gap-3 text-sm leading-relaxed text-muted">
              <input
                type="checkbox"
                checked={terms}
                onChange={(e) => setTerms(e.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 accent-[#B9F637]"
              />
              <span>
                {t("auth.terms.before")}
                <a
                  href="/terms"
                  target="_blank"
                  rel="noreferrer"
                  onClick={(e) => e.stopPropagation()}
                  className="font-medium text-fg underline underline-offset-4"
                >
                  {t("auth.terms.terms")}
                </a>
                {t("auth.terms.and")}
                <a
                  href="/privacy"
                  target="_blank"
                  rel="noreferrer"
                  onClick={(e) => e.stopPropagation()}
                  className="font-medium text-fg underline underline-offset-4"
                >
                  {t("auth.terms.privacy")}
                </a>
                {t("auth.terms.after")}
              </span>
            </label>
          )}
          <button type="submit" disabled={busy} className={`${btnPrimary} w-full py-3`}>
            {busy
              ? t("auth.working")
              : mode === "register"
                ? t("auth.register.cta")
                : t("auth.login.cta")}
          </button>
          {mode === "login" && needsConfirm && (
            <button
              type="button"
              disabled={busy}
              onClick={onResend}
              className="w-full text-center text-sm font-medium text-accent-text underline-offset-4 hover:underline"
            >
              {resent ? t("auth.checkEmail.resent") : t("auth.resendConfirm")}
            </button>
          )}
          {mode === "login" && (
            <p className="text-center text-sm text-muted">
              <Link
                href="/forgot-password"
                className="font-medium text-accent-text underline-offset-4 hover:underline"
              >
                {t("auth.forgotLink")}
              </Link>
            </p>
          )}
        </form>
        <p className="mt-6 text-center text-sm text-muted">
          {mode === "register" ? t("auth.haveAccount") : t("auth.noAccount")}{" "}
          <Link
            href={mode === "register" ? "/login" : "/register"}
            className="font-medium text-accent-text underline-offset-4 hover:underline"
          >
            {mode === "register" ? t("auth.signInLink") : t("auth.createOne")}
          </Link>
        </p>
      </div>
      <p className="mt-5 px-1 text-center text-[13px] leading-relaxed text-faint">
        {t("auth.betaNote")}
      </p>
    </main>
  );
}
