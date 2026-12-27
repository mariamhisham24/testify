"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { TestifyLogo } from "@/components/TestifyLogo";
import { btnPrimary, cardCls } from "@/components/ui";
import { authApi } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

function ConfirmEmailInner() {
  const { t } = useI18n();
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [state, setState] = useState<"working" | "success" | "failed">(
    token ? "working" : "failed",
  );
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    authApi
      .confirmEmail(token)
      .then(() => setState("success"))
      .catch(() => setState("failed"));
  }, [token]);

  return (
    <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-4 py-12 sm:px-6">
      <div className={`${cardCls} p-6 sm:p-8`}>
        <div className="mb-6 flex justify-center">
          <TestifyLogo height={72} priority />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-fg">
          {t("auth.confirm.title")}
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted" aria-live="polite">
          {state === "working"
            ? t("auth.confirm.working")
            : state === "success"
              ? t("auth.confirm.success")
              : t("auth.confirm.failed")}
        </p>
        {state !== "working" && (
          <Link href="/login" className={`${btnPrimary} mt-7 w-full py-3`}>
            {t("auth.backToLogin")}
          </Link>
        )}
      </div>
    </main>
  );
}

export default function ConfirmEmailPage() {
  return (
    <Suspense>
      <ConfirmEmailInner />
    </Suspense>
  );
}
