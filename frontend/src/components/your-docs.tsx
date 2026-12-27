"use client";

/**
 * "Your docs" — upload your own requirements (paste or .txt/.md)
 * so scan findings cite them next to the built-in standards.
 * File is read client-side into the textarea (visible + editable);
 * nothing uploads until the button is pressed.
 */

import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { ApiError, ragApi, type RagUploadResult } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { btnGhost, btnPrimary, cardCls, inputCls, labelCls } from "./ui";

const MAX_CHARS = 200_000;
/** UTF-8 is at most 4 bytes/char, so anything bigger is surely
 *  over the char cap — reject before reading it into memory. */
const MAX_BYTES = MAX_CHARS * 4;

function indexedCount(res: RagUploadResult | null): number | null {
  if (!res || typeof res !== "object") return null;
  for (const key of [
    "chunks_indexed",
    "sections_indexed",
    "sections",
    "chunks",
    "indexed",
    "count",
  ] as const) {
    const v = res[key];
    if (typeof v === "number" && Number.isFinite(v)) return v;
  }
  return null;
}

export function YourDocsSection({ onPending }: { onPending?: (value: boolean) => void } = {}) {
  const { t, fmtNum } = useI18n();
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    onPending?.(busy || Boolean(content.trim()));
  }, [busy, content, onPending]);

  function resetMessages() {
    setError(null);
    setSuccess(null);
  }

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // re-choosing the same file must re-fire
    if (!file) return;
    resetMessages();
    if (!/\.(txt|md)$/i.test(file.name)) {
      setError(t("docs.err.type"));
      return;
    }
    if (file.size > MAX_BYTES) {
      setError(t("docs.err.tooBig"));
      return;
    }
    let text: string;
    try {
      setBusy(true);
      text = await file.text();
    } catch {
      setError(t("docs.err.read"));
      return;
    } finally {
      setBusy(false);
    }
    if (!text.trim()) {
      setError(t("docs.err.empty"));
      return;
    }
    if (text.length > MAX_CHARS) {
      setError(t("docs.err.tooBig"));
      return;
    }
    setContent(text);
    setFileName(file.name);
    if (!title.trim()) {
      setTitle(file.name.replace(/\.(txt|md)$/i, ""));
    }
  }

  async function onUpload() {
    resetMessages();
    const text = content.trim();
    if (!text) {
      setError(t("docs.err.empty"));
      return;
    }
    if (content.length > MAX_CHARS) {
      setError(t("docs.err.tooBig"));
      return;
    }
    // No title typed? Use the first line — one less dead end.
    const finalTitle =
      title.trim() ||
      text.split("\n").find((line) => line.trim())?.trim().slice(0, 80) ||
      t("docs.title");
    setTitle(finalTitle);
    setBusy(true);
    try {
      const res = await ragApi.uploadDoc({
        title: finalTitle,
        source: fileName ?? "paste",
        content: text,
      });
      const n = indexedCount(res);
      setSuccess(
        n !== null
          ? t("docs.success").replace("{n}", fmtNum(n))
          : t("docs.successGeneric"),
      );
      setContent("");
      setFileName(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={onPending ? "mt-4 border-t border-border pt-4" : `${cardCls} p-6`}
      onKeyDown={(event) => {
        if (onPending && event.key === "Enter" && event.target instanceof HTMLInputElement && event.target.type === "text") {
          event.preventDefault();
        }
      }}>
      <h2 className="text-base font-semibold text-fg">{t("docs.title")}</h2>
      <p className="mt-1.5 text-sm leading-relaxed text-muted">{t("docs.sub")}</p>

      <div className="mt-5 space-y-4">
        <div>
          <label htmlFor="docs-title" className={labelCls}>
            {t("docs.titleLabel")}
          </label>
          <input
            id="docs-title"
            type="text"
            value={title}
            disabled={busy}
            placeholder={t("docs.titlePlaceholder")}
            onChange={(e) => {
              setTitle(e.target.value);
              resetMessages();
            }}
            className={`${inputCls} mt-1.5`}
          />
        </div>

        <div>
          <label htmlFor="docs-text" className={labelCls}>
            {t("docs.textLabel")}
          </label>
          <textarea
            id="docs-text"
            value={content}
            disabled={busy}
            rows={6}
            dir="auto"
            placeholder={t("docs.textPlaceholder")}
            onChange={(e) => {
              setContent(e.target.value);
              setFileName(null); // hand-edited: source is a paste now
              resetMessages();
            }}
            className={`${inputCls} mt-1.5 resize-y leading-relaxed`}
          />
          {content.length > 0 && (
            <p
              className={`tnum mt-1.5 text-[12.5px] ${
                content.length > MAX_CHARS ? "font-semibold text-fail" : "text-faint"
              }`}
            >
              {fmtNum(content.length)} / {fmtNum(MAX_CHARS)}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <input
            ref={fileRef}
            type="file"
            accept=".txt,.md,text/plain,text/markdown"
            className="hidden"
            aria-label={t("docs.file")}
            onChange={onFile}
          />
          <button
            type="button"
            disabled={busy}
            className={btnGhost}
            onClick={() => fileRef.current?.click()}
          >
            {t("docs.file")}
          </button>
          {fileName && (
            <span className="min-w-0 break-all font-mono text-[12.5px] text-muted" dir="ltr">
              {fileName}
            </span>
          )}
          <button
            type="button"
            disabled={busy}
            className={`${btnPrimary} ms-auto`}
            onClick={onUpload}
          >
            {busy ? t("docs.uploading") : t("docs.upload")}
          </button>
        </div>

        {error && (
          <p
            role="alert"
            className="rounded-lg border border-fail/40 bg-fail/10 px-4 py-3 text-sm leading-relaxed text-fg"
          >
            {error}
          </p>
        )}
        {success && (
          <p
            role="status"
            className="rounded-lg border border-pass/40 bg-pass/10 px-4 py-3 text-sm font-medium leading-relaxed text-fg"
          >
            {success}
          </p>
        )}
      </div>
    </section>
  );
}
