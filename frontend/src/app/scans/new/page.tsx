"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import Link from "next/link";
import {
  ErrorBox,
  ModeIcon,
  PageShell,
  PageTitle,
  btnGhost,
  btnPrimary,
  cardCls,
  hintCls,
  inputCls,
  labelCls,
  personaLabel,
} from "@/components/ui";
import { ApiError, scansApi, type ScanCreatePayload } from "@/lib/api";
import { RequireAuth, useAuth } from "@/lib/auth";
import { useI18n, type TKey } from "@/lib/i18n";

const ADVERSARIAL = [
  "double_clicker",
  "rtl_breaker",
  "flaky_network",
  "input_fuzzer",
  "impatient_nav",
] as const;

const VIEWPORTS = ["desktop", "tablet", "mobile"] as const;

/** Same cap as the account-wide docs upload; the backend is the
 *  final word, this just fails fast with plain copy. */
const PRD_MAX_CHARS = 60_000;
const PRD_MAX_BYTES = PRD_MAX_CHARS * 4;

type LoadPreset = "gentle" | "standard" | "spike";

const LOAD_PRESETS: Record<
  LoadPreset,
  { kind: "ramp" | "spike"; steps: number[]; step_duration_s: number }
> = {
  gentle: { kind: "ramp", steps: [5, 10, 15, 20], step_duration_s: 3 },
  standard: { kind: "ramp", steps: [10, 25, 50, 100], step_duration_s: 10 },
  spike: { kind: "spike", steps: [50], step_duration_s: 10 },
};

function ToggleChip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`rounded-full border px-3.5 py-2 text-sm font-medium transition ${
        active
          ? "border-accent-text/60 bg-accent/15 text-fg"
          : "border-border bg-surface text-muted hover:bg-raised hover:text-fg"
      }`}
    >
      {children}
    </button>
  );
}

function NewScanInner() {
  const { t, fmtNum } = useI18n();
  const { user } = useAuth();
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [mode, setMode] = useState<"safe_live" | "full_chaos">("safe_live");
  const [loadOn, setLoadOn] = useState(false);
  const [preset, setPreset] = useState<LoadPreset>("standard");
  const [maxPages, setMaxPages] = useState(3);
  const [personas, setPersonas] = useState<string[]>([...ADVERSARIAL]);
  const [viewports, setViewports] = useState<string[]>(["desktop", "mobile"]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Per-website PRD: travels with THIS scan (prd_text/prd_title),
  // unlike the account-wide docs in Settings.
  const [prdText, setPrdText] = useState("");
  const [prdFilename, setPrdFilename] = useState<string | null>(null);
  const [prdError, setPrdError] = useState<string | null>(null);
  const prdFileRef = useRef<HTMLInputElement>(null);

  const targetHost = (() => {
    try {
      return new URL(url.trim()).hostname;
    } catch {
      return null;
    }
  })();

  async function onPrdFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // re-choosing the same file must re-fire
    if (!file) return;
    setPrdError(null);
    if (!/\.(txt|md)$/i.test(file.name)) {
      setPrdError(t("docs.err.type"));
      return;
    }
    if (file.size > PRD_MAX_BYTES) {
      setPrdError(t("docs.err.tooBig"));
      return;
    }
    let text: string;
    try {
      text = await file.text();
    } catch {
      setPrdError(t("docs.err.read"));
      return;
    }
    if (!text.trim()) {
      setPrdError(t("docs.err.empty"));
      return;
    }
    if (text.length > PRD_MAX_CHARS) {
      setPrdError(t("docs.err.tooBig"));
      return;
    }
    setPrdText(text);
    setPrdFilename(file.name);
  }

  function toggle(list: string[], value: string, set: (v: string[]) => void) {
    set(list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
  }

  function friendlyError(err: unknown): string {
    if (err instanceof ApiError) {
      const key = `scan.err.${err.status}` as TKey;
      const known = [402, 403, 409, 422, 429, 503].includes(err.status);
      // Plain-language lead, backend detail after it — the detail
      // names the exact guardrail/gate that fired.
      return known ? `${t(key)} (${err.message})` : err.message;
    }
    return t("common.error");
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setError(null);
    const target = url.trim();
    let parsed: URL;
    try {
      parsed = new URL(target);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        throw new Error("scheme");
      }
    } catch {
      setError(t("scan.err.url"));
      return;
    }
    if (personas.length === 0) {
      setError(t("scan.err.persona"));
      return;
    }
    if (viewports.length === 0) {
      setError(t("scan.err.viewport"));
      return;
    }
    if (prdText.length > PRD_MAX_CHARS) {
      setPrdError(t("docs.err.tooBig"));
      return;
    }
    const payload: ScanCreatePayload = {
      target_url: target,
      // Only sent when the user actually added a PRD for this site.
      ...(prdText.trim()
        ? { prd_text: prdText.trim(), prd_title: prdFilename }
        : {}),
      mode,
      max_pages: maxPages,
      personas: [...personas, "ux_auditor", "security_auditor"],
      viewports,
      load_test: mode === "full_chaos" && loadOn
        ? {
            ...LOAD_PRESETS[preset],
            paths: ["/"],
          }
        : null,
    };
    setBusy(true);
    try {
      const created = await scansApi.create(payload);
      router.push(`/scans/${created.id}`);
    } catch (err) {
      setError(friendlyError(err));
      setBusy(false);
    }
  }

  return (
    <PageShell>
      <PageTitle title={t("scan.new.title")} sub={t("scan.new.sub")} />
      <form onSubmit={onSubmit} className={`${cardCls} w-full min-w-0 max-w-3xl space-y-6 p-4 sm:p-8`} noValidate>
        {error && <ErrorBox message={error} />}

        <div>
          <label htmlFor="scan-url" className={labelCls}>
            {t("scan.url")}
          </label>
          <input
            id="scan-url"
            dir="ltr"
            inputMode="url"
            autoComplete="url"
            className={`${inputCls} mt-2 text-start font-mono text-[13px]`}
            placeholder={t("scan.url.placeholder")}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            required
          />
          <p className={hintCls}>{t("scan.url.hint")}</p>
        </div>

        {/* Per-website PRD — prominent, tied to the target above,
            sent with this scan only. */}
        <section
          aria-labelledby="scan-prd-title"
          className="rounded-xl border-2 border-accent-text/40 bg-accent/5 p-4 sm:p-5 dark:bg-accent/10"
        >
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="scan-prd-title" className="text-[15px] font-semibold text-fg">
              {t("scan.prd.title")}
            </h2>
            <span className="rounded-full border border-accent-text/40 bg-surface px-2.5 py-0.5 text-[11px] font-semibold text-accent-text">
              {t("scan.prd.optional")}
            </span>
            {targetHost && (
              <span className="ms-auto max-w-full truncate rounded-full bg-surface px-2.5 py-0.5 font-mono text-[11.5px] text-muted" dir="ltr">
                {targetHost}
              </span>
            )}
          </div>
          <p className="mt-1.5 text-sm leading-relaxed text-muted">
            {t("scan.prd.sub").replace("{host}", targetHost ?? t("scan.prd.thisSite"))}
          </p>
          <label htmlFor="scan-prd" className="sr-only">
            {t("scan.prd.title")}
          </label>
          <textarea
            id="scan-prd"
            value={prdText}
            rows={5}
            dir="auto"
            placeholder={t("scan.prd.placeholder")}
            onChange={(e) => {
              setPrdText(e.target.value);
              setPrdFilename(null); // hand-edited: it's a paste now
              setPrdError(null);
            }}
            className={`${inputCls} mt-3 resize-y bg-surface leading-relaxed`}
          />
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <input
              ref={prdFileRef}
              type="file"
              accept=".txt,.md,text/plain,text/markdown"
              className="hidden"
              aria-label={t("scan.prd.file")}
              onChange={onPrdFile}
            />
            <button
              type="button"
              className={btnGhost}
              onClick={() => prdFileRef.current?.click()}
            >
              {t("scan.prd.file")}
            </button>
            {prdText.trim() && (
              <>
                <span className="inline-flex min-w-0 items-center gap-1.5 text-[12.5px] font-medium text-accent-text">
                  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="shrink-0">
                    <path d="M3 8.5 6.5 12 13 4" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  <span className="truncate" dir="auto">
                    {prdFilename ?? t("scan.prd.attached")}
                  </span>
                </span>
                <button
                  type="button"
                  className="text-[12.5px] font-medium text-muted underline-offset-4 hover:text-fg hover:underline"
                  onClick={() => {
                    setPrdText("");
                    setPrdFilename(null);
                    setPrdError(null);
                  }}
                >
                  {t("scan.prd.clear")}
                </button>
              </>
            )}
            {prdText.length > 0 && (
              <span className={`tnum ms-auto text-[12.5px] ${prdText.length > PRD_MAX_CHARS ? "font-semibold text-fail" : "text-faint"}`}>
                {t("scan.prd.chars").replace("{n}", fmtNum(prdText.length))}
              </span>
            )}
          </div>
          {prdError && (
            <p role="alert" className="mt-3 rounded-lg border border-fail/40 bg-fail/10 px-4 py-3 text-sm leading-relaxed text-fg">
              {prdError}
            </p>
          )}
        </section>

        <fieldset className="min-w-0">
          <legend className={labelCls}>{t("scan.mode")}</legend>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
            {(
              [
                {
                  value: "safe_live",
                  title: t("scan.mode.safe"),
                  tag: t("mode.safe_live.tag"),
                  desc: t("scan.mode.safe.desc"),
                  selectedCls: "border-pass bg-pass/10 shadow-[0_10px_28px_-16px_rgb(21_128_61/0.65)]",
                  iconCls: "bg-pass/15 text-pass",
                  checkCls: "bg-pass text-white",
                },
                {
                  value: "full_chaos",
                  title: t("scan.mode.chaos"),
                  tag: t("mode.full_chaos.tag"),
                  desc: t("scan.mode.chaos.desc"),
                  selectedCls: "border-warn bg-warn/10 shadow-[0_10px_28px_-16px_rgb(180_83_9/0.65)]",
                  iconCls: "bg-warn/15 text-warn",
                  checkCls: "bg-warn text-white",
                },
              ] as const
            ).map((option) => {
              const selected = mode === option.value;
              return (
              <label
                key={option.value}
                className={`relative cursor-pointer rounded-xl border-2 p-4 transition duration-200 motion-reduce:transform-none ${
                  selected
                    ? `${option.selectedCls} scale-[1.015]`
                    : "border-border bg-surface opacity-75 hover:bg-raised hover:opacity-100"
                }`}
              >
                {selected && (
                  <span
                    aria-hidden
                    className={`absolute end-3 top-3 inline-flex h-6 w-6 items-center justify-center rounded-full ${option.checkCls}`}
                  >
                    <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
                      <path d="M3 8.5 6.5 12 13 4" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                )}
                <span className="flex items-center gap-3 pe-8">
                  <input
                    type="radio"
                    name="scan-mode"
                    value={option.value}
                    checked={selected}
                    onChange={() => {
                      setMode(option.value);
                      if (option.value === "safe_live") setLoadOn(false);
                    }}
                    className="sr-only"
                  />
                  <span className={`inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${option.iconCls}`}>
                    <ModeIcon mode={option.value} size={21} />
                  </span>
                  <span className="min-w-0">
                    <span className="block font-semibold text-fg">{option.title}</span>
                    <span className="block text-[12.5px] font-medium text-muted">{option.tag}</span>
                  </span>
                </span>
                <span className="mt-3 block text-sm leading-relaxed text-muted">
                  {option.desc}
                </span>
              </label>
              );
            })}
          </div>

          <p className="mt-3 text-sm text-muted">{t("scan.scope.note")}</p>
          {/* Plain comparison so the choice is obvious */}
          <div className="mt-4 overflow-x-auto rounded-xl border border-border">
            <table className="w-full table-fixed text-start text-xs leading-5 [overflow-wrap:anywhere] sm:text-sm">
              <caption className="bg-raised/60 px-4 py-2.5 text-start font-semibold text-fg">
                {t("scan.compare.title")}
              </caption>
              <thead>
                <tr className="border-b border-border text-muted">
                  <th scope="col" className="px-1.5 sm:px-4 py-2 text-start font-medium">{t("scan.cmp.action")}</th>
                  <th scope="col" className="px-1.5 sm:px-4 py-2 text-start font-semibold text-pass">
                    <span className="inline-flex items-center gap-1.5"><ModeIcon mode="safe_live" size={13} />{t("scan.mode.safe")}</span>
                  </th>
                  <th scope="col" className="px-1.5 sm:px-4 py-2 text-start font-semibold text-warn">
                    <span className="inline-flex items-center gap-1.5"><ModeIcon mode="full_chaos" size={13} />{t("scan.mode.chaos")}</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {(
                  [
                    ["scan.cmp.submits", "scan.cmp.never", "scan.cmp.yesPurpose"],
                    ["scan.cmp.wrong", "scan.cmp.yesPurpose", "scan.cmp.yesPurpose"],
                    ["scan.cmp.load", "scan.cmp.never", "scan.cmp.optional"],
                    ["scan.cmp.proof", "scan.cmp.no", "scan.cmp.yes"],
                    ["scan.cmp.safeFor", "scan.cmp.yes", "scan.cmp.notLive"],
                  ] as Array<[TKey, TKey, TKey]>
                ).map(([action, safe, chaos]) => (
                  <tr key={action}>
                    <th scope="row" className="px-1.5 sm:px-4 py-2.5 text-start font-normal text-fg">{t(action)}</th>
                    <td className="px-1.5 sm:px-4 py-2.5 text-muted">{t(safe)}</td>
                    <td className="px-1.5 sm:px-4 py-2.5 text-muted">{t(chaos)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {url.trim() && mode === "full_chaos" && (
            <p role="alert" className="mt-4 rounded-lg border border-warn/50 bg-warn/10 px-4 py-3 text-sm leading-relaxed text-fg">
              {t("scan.warn.chaos")}{" "}
              <Link href="/domains" className="font-semibold text-accent-text underline-offset-4 hover:underline">
                {t("scan.warn.link")}
              </Link>
            </p>
          )}
        </fieldset>

        {mode === "full_chaos" && (
        <div className="rounded-xl border border-border bg-surface p-4">
          <label className="flex cursor-pointer items-start gap-3">
            <input
              type="checkbox"
              checked={loadOn}
              onChange={(e) => setLoadOn(e.target.checked)}
              className="mt-1 h-4 w-4 shrink-0 accent-[#65a30d]"
            />
            <span>
              <span className="font-semibold text-fg">{t("scan.load")}</span>
              <span className="mt-1 block text-sm leading-relaxed text-muted">
                {t("scan.load.desc")}
              </span>
            </span>
          </label>
          {loadOn && (
            <div className="mt-4 ps-7">
              <label htmlFor="load-preset" className={labelCls}>
                {t("scan.load.steps")}
              </label>
              <select
                id="load-preset"
                className={`${inputCls} mt-2`}
                value={preset}
                onChange={(e) => setPreset(e.target.value as LoadPreset)}
              >
                <option value="gentle">{t("scan.load.gentle")}</option>
                <option value="standard">{t("scan.load.standard")}</option>
                <option value="spike">{t("scan.load.spike")}</option>
              </select>
              {url.trim() && (
                <p role="alert" className="mt-3 rounded-lg border border-warn/50 bg-warn/10 px-3.5 py-2.5 text-[13px] leading-relaxed text-fg">
                  {t("scan.warn.load")}{" "}
                  <Link href="/domains" className="font-semibold text-accent-text underline-offset-4 hover:underline">
                    {t("scan.warn.link")}
                  </Link>
                </p>
              )}
            </div>
          )}
        </div>
        )}

        <fieldset className="min-w-0">
          <legend className={labelCls}>{t("scan.personas")}</legend>
          <div className="mt-3 flex flex-wrap gap-2">
            {ADVERSARIAL.map((persona) => (
              <ToggleChip
                key={persona}
                active={personas.includes(persona)}
                onClick={() => toggle(personas, persona, setPersonas)}
              >
                {personaLabel(persona, t)}
              </ToggleChip>
            ))}
          </div>
          <p className={hintCls}>{t("scan.personas.hint")} {t("scan.personas.always")}</p>
        </fieldset>

        <div className="grid gap-6 sm:grid-cols-2">
          <fieldset className="min-w-0">
            <legend className={labelCls}>{t("scan.viewports")}</legend>
            <div className="mt-3 flex flex-wrap gap-2">
              {VIEWPORTS.map((viewport) => (
                <ToggleChip
                  key={viewport}
                  active={viewports.includes(viewport)}
                  onClick={() => toggle(viewports, viewport, setViewports)}
                >
                  {t(`viewport.${viewport}` as TKey)}
                </ToggleChip>
              ))}
            </div>
          </fieldset>
          <div>
            <label htmlFor="max-pages" className={labelCls}>
              {t("scan.maxPages")}
            </label>
            <select
              id="max-pages"
              className={`${inputCls} mt-3`}
              value={maxPages}
              onChange={(e) => setMaxPages(Number(e.target.value))}
            >
              {[1, 2, 3, 5, 10].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 border-t border-border pt-6">
          <button type="submit" disabled={busy} className={`${btnPrimary} px-6 py-3`}>
            {busy ? t("scan.submitting") : t("scan.submit")}
          </button>
          <p className="text-[13px] font-medium text-muted" aria-live="polite">
            {user && user.credits_remaining <= 0
              ? t("scan.cost.none")
              : t("scan.cost.real").replace(
                  "{n}",
                  fmtNum(user?.credits_remaining ?? 0),
                )}
          </p>
        </div>
      </form>
    </PageShell>
  );
}

export default function NewScanPage() {
  return (
    <RequireAuth>
      <NewScanInner />
    </RequireAuth>
  );
}
