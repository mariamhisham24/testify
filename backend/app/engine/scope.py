"""Action evidence from the initial pass only. Never infer execution from bug counts."""

# English, Arabic, eligible persona names
CHECKS = {
    "ux": ("Page layout and runtime errors", "تصميم الصفحة وأخطاء التشغيل", ()),
    "security": ("Passive security review", "مراجعة أمنية دون تدخل", ()),
    "rtl": ("Layout direction", "اتجاه عرض الصفحة", ("RTL_BREAKER",)),
    "nav": ("Browser history or reload", "التنقل في السجل أو إعادة التحميل", ("IMPATIENT_NAV",)),
    "offline": ("Simulated disconnection", "محاكاة انقطاع الاتصال", ("FLAKY_NETWORK",)),
    "click": ("Button response probe", "تجربة استجابة الأزرار", ("DOUBLE_CLICKER",)),
    "input": ("Unusual field values", "إدخال قيم غير معتادة", ("INPUT_FUZZER",)),
    "submit": ("Form submission attempt", "محاولة إرسال نموذج", ("INPUT_FUZZER", "DOUBLE_CLICKER")),
    "double": ("Double-click on submit", "النقر مرتين على زر الإرسال", ("DOUBLE_CLICKER",)),
    "checkout": ("Checkout button click", "النقر على زر إتمام الطلب", ("DOUBLE_CLICKER",)),
    "login": ("Test account sign-in", "الدخول بحساب اختبار", ()),
    "load": ("Load test", "اختبار الضغط", ()),
}
REASONS = {
    "ran": ("Ran at least once", "نُفّذ مرة على الأقل"),
    "safe": ("Skipped by Safe Live to avoid changes or load", "استبعده الوضع الآمن لتجنب تغيير البيانات أو زيادة الحمل"),
    "off": ("Optional load test was off", "اختبار الضغط الاختياري غير مُفعّل"),
    "disabled": ("Required persona was not selected", "لم تُحدَّد شخصية الاختبار المطلوبة"),
    "blocked": ("Page access was blocked", "تعذّر الوصول إلى الصفحة"),
    "gate": ("An entry screen limited interaction", "شاشة الدخول حدّت من التفاعل"),
    "limit": ("Time or request limit reached", "انتهى الوقت أو عدد الطلبات المتاح"),
    "unknown": ("No execution recorded on the pages reached", "لم يُسجَّل تنفيذ على الصفحات التي وصلنا إليها"),
    "missing": ("No eligible control recorded on pages tested", "لم يُسجَّل عنصر مناسب في الصفحات المختبرة"),
    "failed": ("Could not confirm completion after an error", "تعذر تأكيد الاكتمال بسبب خطأ"),
    "stopped": ("Started and stopped early. See load results", "بدأ وتوقف مبكرًا. راجع نتائج الضغط"),
    "guest": ("No test account configured for this run", "لم يُخصّص حساب اختبار لهذا الفحص"),
    "unavailable": ("Test account unavailable", "حساب الاختبار غير متاح"),
    "login_failed": ("Sign-in did not succeed", "لم ينجح تسجيل الدخول"),
}


def mode_checks(actions, selected, *, safe, blocked, capped, limited, authenticated,
                unavailable, load_status):
    checks = {}
    for key, (_, _, personas) in CHECKS.items():
        if key in actions:
            status = "ran"
        elif key == "login":
            status = ("unavailable" if unavailable else "guest" if authenticated is None
                      else "ran" if authenticated else "login_failed")
        elif key == "load":
            status = load_status
        elif safe and key in ("submit", "double", "checkout"):
            status = "safe"
        elif personas and selected.isdisjoint(personas):
            status = "disabled"
        elif key + "_failed" in actions:
            status = "failed"
        elif blocked:
            status = "blocked"
        elif personas and capped:
            status = "gate"
        elif limited:
            status = "limit"
        elif key in ("input", "submit", "double", "checkout") and "checked_" + key in actions:
            status = "missing"
        else:
            status = "unknown"
        checks[key] = status
    return checks


def scope_rows(coverage):
    codes = coverage.get("mode_checks") if isinstance(coverage, dict) else None
    if not isinstance(codes, dict):
        return []
    rows = []
    for key, (en, ar, _) in CHECKS.items():
        code = codes.get(key)
        if not isinstance(code, str) or code not in REASONS:
            continue
        reason_en, reason_ar = REASONS[code]
        rows.append({"key": key, "status": code, "label": {"en": en, "ar": ar},
                     "reason": {"en": reason_en, "ar": reason_ar}})
    return rows
