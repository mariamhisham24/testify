"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CopyButton,
  ErrorBox,
  PageShell,
  PageTitle,
  btnGhost,
  btnPrimary,
  btnSmall,
  cardCls,
  hintCls,
  inputCls,
  labelCls,
} from "@/components/ui";
import { ApiError, domainsApi, type Domain } from "@/lib/api";
import { RequireAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";

const HOSTNAME_RE =
  /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/i;

function TestAccountForm({
  domain,
  onChanged,
}: {
  domain: Domain;
  onChanged: (notice: string) => Promise<void>;
}) {
  const { t } = useI18n();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loginUrl, setLoginUrl] = useState(domain.test_account_login_url ?? "");
  const [busy, setBusy] = useState<"save" | "remove" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function onSave(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy("save");
    try {
      await domainsApi.saveTestAccount(domain.id, {
        username: username.trim(),
        password,
        login_url: loginUrl.trim() || undefined,
      });
      setUsername("");
      setPassword("");
      await onChanged(t("domains.testAccount.saveOk"));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(null);
    }
  }

  async function onRemove() {
    setError(null);
    setBusy("remove");
    try {
      await domainsApi.removeTestAccount(domain.id);
      await onChanged(t("domains.testAccount.removeOk"));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mt-5 border-t border-border pt-5">
      <h3 className="text-sm font-semibold text-fg">
        {t("domains.testAccount.title")}
      </h3>
      <p className="mt-1 text-sm leading-relaxed text-muted">
        {domain.has_test_account
          ? t("domains.testAccount.saved")
          : t("domains.testAccount.sub")}
      </p>
      {error && (
        <div className="mt-3">
          <ErrorBox message={error} />
        </div>
      )}
      <form onSubmit={onSave} className="mt-4 grid gap-3 sm:grid-cols-2" noValidate>
        <div>
          <label htmlFor={`ta-user-${domain.id}`} className={labelCls}>
            {t("domains.testAccount.username")}
          </label>
          <input
            id={`ta-user-${domain.id}`}
            dir="ltr"
            autoComplete="off"
            className={`${inputCls} mt-1.5 text-start`}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
        </div>
        <div>
          <label htmlFor={`ta-pass-${domain.id}`} className={labelCls}>
            {t("domains.testAccount.password")}
          </label>
          <input
            id={`ta-pass-${domain.id}`}
            dir="ltr"
            type="password"
            autoComplete="new-password"
            className={`${inputCls} mt-1.5 text-start`}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor={`ta-url-${domain.id}`} className={labelCls}>
            {t("domains.testAccount.loginUrl")}
          </label>
          <input
            id={`ta-url-${domain.id}`}
            dir="ltr"
            autoComplete="off"
            spellCheck={false}
            className={`${inputCls} mt-1.5 text-start font-mono text-[13px]`}
            placeholder={t("domains.testAccount.loginUrl.placeholder")}
            value={loginUrl}
            onChange={(e) => setLoginUrl(e.target.value)}
          />
        </div>
        <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
          <button type="submit" disabled={busy !== null} className={btnSmall}>
            {busy === "save"
              ? t("domains.testAccount.saving")
              : t("domains.testAccount.save")}
          </button>
          {domain.has_test_account && (
            <button
              type="button"
              disabled={busy !== null}
              className={`${btnGhost} !px-3.5 !py-2`}
              onClick={onRemove}
            >
              {busy === "remove"
                ? t("domains.testAccount.removing")
                : t("domains.testAccount.remove")}
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

function DomainsInner() {
  const { t, fmtDate } = useI18n();
  const [domains, setDomains] = useState<Domain[] | null>(null);
  const [hostname, setHostname] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    const data = await domainsApi.list();
    setDomains(data.domains);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await load();
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : t("common.error"));
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);

  async function onAdd(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    const clean = hostname.trim().toLowerCase();
    if (!HOSTNAME_RE.test(clean)) {
      setError(t("domains.err.hostname"));
      return;
    }
    setBusy("add");
    try {
      await domainsApi.create(clean);
      setHostname("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(null);
    }
  }

  async function onVerify(domain: Domain) {
    setError(null);
    setNotice(null);
    setBusy(domain.id);
    try {
      const result = await domainsApi.verify(domain.id);
      if (result.is_verified) setNotice(t("domains.verifyOk"));
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <PageShell>
      <PageTitle title={t("domains.title")} sub={t("domains.sub")} />

      {error && (
        <div className="mb-6 max-w-3xl">
          <ErrorBox message={error} />
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="mb-6 max-w-3xl rounded-lg border border-pass/40 bg-pass/10 px-4 py-3 text-sm text-fg"
        >
          {notice}
        </div>
      )}

      <form onSubmit={onAdd} className={`${cardCls} max-w-3xl p-6`} noValidate>
        <label htmlFor="domain-hostname" className={labelCls}>
          {t("domains.hostname")}
        </label>
        <div className="mt-2 flex flex-col gap-3 sm:flex-row">
          <input
            id="domain-hostname"
            dir="ltr"
            autoComplete="off"
            spellCheck={false}
            className={`${inputCls} text-start font-mono text-[13px]`}
            placeholder={t("domains.hostname.placeholder")}
            value={hostname}
            onChange={(e) => setHostname(e.target.value)}
            required
          />
          <button type="submit" disabled={busy === "add"} className={`${btnPrimary} shrink-0`}>
            {busy === "add" ? t("domains.adding") : t("domains.add")}
          </button>
        </div>
        <p className={hintCls}>{t("domains.hostname.hint")}</p>
      </form>

      <div className="mt-8 max-w-3xl space-y-4">
        {domains === null && !error && (
          <div aria-busy="true" className="space-y-3">
            <div className="h-24 animate-pulse rounded-xl bg-surface" />
            <div className="h-24 animate-pulse rounded-xl bg-surface" />
          </div>
        )}
        {domains !== null && domains.length === 0 && (
          <div className={`${cardCls} px-6 py-10 text-center text-sm text-muted`}>
            {t("domains.empty")}
          </div>
        )}
        {domains?.map((domain) => (
          <article key={domain.id} className={`${cardCls} p-5 sm:p-6`}>
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="min-w-0 break-all font-mono text-[15px] font-semibold text-fg" dir="ltr">
                {domain.hostname}
              </h2>
              {domain.is_verified ? (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-pass/40 bg-pass/10 px-2.5 py-0.5 text-xs font-medium text-pass">
                  <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden>
                    <path d="M3 8.5 6.5 12 13 4" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  {t("domains.verified")}
                  {domain.verified_at ? ` · ${fmtDate(domain.verified_at)}` : ""}
                </span>
              ) : (
                <span className="inline-flex items-center rounded-full border border-warn/40 bg-warn/10 px-2.5 py-0.5 text-xs font-medium text-warn">
                  {t("domains.pending")}
                </span>
              )}
              {!domain.is_verified && (
                <button
                  type="button"
                  disabled={busy === domain.id}
                  className={`${btnGhost} ms-auto !px-3.5 !py-2`}
                  onClick={() => onVerify(domain)}
                >
                  {busy === domain.id ? t("domains.verifying") : t("domains.verify")}
                </button>
              )}
            </div>

            {domain.is_verified && (
              <TestAccountForm
                domain={domain}
                onChanged={async (message) => {
                  setNotice(message);
                  await load();
                }}
              />
            )}

            {!domain.is_verified && (
              <div className="mt-5 space-y-4 border-t border-border pt-5">
                <h3 className="text-sm font-semibold text-fg">{t("domains.how")}</h3>
                <div>
                  <p className="text-sm text-muted">{t("domains.step1")}</p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <code
                      dir="ltr"
                      className="min-w-0 break-all rounded-md border border-border bg-bg px-3 py-2 font-mono text-[12.5px] text-fg"
                    >
                      {domain.verification.well_known_url}
                    </code>
                    <CopyButton text={domain.verification.well_known_url} label={t("domains.copy")} />
                  </div>
                </div>
                <div>
                  <p className="text-sm text-muted">{t("domains.step2")}</p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <code
                      dir="ltr"
                      className="min-w-0 break-all rounded-md border border-border bg-bg px-3 py-2 font-mono text-[12.5px] text-fg"
                    >
                      {domain.verification.file_content}
                    </code>
                    <CopyButton text={domain.verification.file_content} label={t("domains.copy")} />
                  </div>
                </div>
                <p className="text-sm leading-relaxed text-muted">{t("domains.step3")}</p>
                <p className="rounded-lg border border-border bg-raised px-4 py-3 text-[13px] leading-relaxed text-muted">
                  {domain.verification.dns_txt.note || t("domains.dnsNote")}
                </p>
                <button
                  type="button"
                  disabled={busy === domain.id}
                  className={btnSmall}
                  onClick={() => onVerify(domain)}
                >
                  {busy === domain.id ? t("domains.verifying") : t("domains.verify")}
                </button>
              </div>
            )}
          </article>
        ))}
      </div>
    </PageShell>
  );
}

export default function DomainsPage() {
  return (
    <RequireAuth>
      <DomainsInner />
    </RequireAuth>
  );
}
