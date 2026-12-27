"""Report localization: every customer-facing string of the PDF
report in English and Arabic, plus finding-title translation.

Design rules (2026-12-26 Arabic report round):

- The report *chrome* (headings, verdict, coverage, score
  explanations, section labels) is fully localized. An Arabic
  report must read as an Arabic document, not an English document
  with an Arabic headline.
- Finding titles are generated from templates in the engine
  (``app/engine/personas.py``, ``dom.py``, ``security_checks.py``,
  ``runtime_checks.py``, ``orchestrator.py``). Known templates are
  translated by pattern below, keeping the interpolated label /
  number / path verbatim. An unknown title (e.g. a vision
  suggestion) falls back to its original text inside Arabic
  framing — never machine-guessed.
- Evidence, repro steps, citations and fix snippets are the
  recorded technical record. They stay verbatim (usually English)
  and the Arabic section label says so plainly, because a
  mistranslated repro step would be a false claim.
- English strings here are the report's original wording; the
  redesign changed layout, not the honesty claims.
"""

from __future__ import annotations

import re
from typing import Any

SUPPORTED_LANGS = ("en", "ar")


def normalize_lang(value: Any) -> str:
    """'ar', 'ar-EG', 'AR' -> 'ar'; anything else -> 'en'."""
    return "ar" if str(value or "").lower().startswith("ar") else "en"


_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "scan_report": "SCAN REPORT",
        "cover_claim_a": "Every finding below was reproduced",
        "cover_claim_b": (
            "in fresh browser contexts before it was reported."),
        "target": "Target",
        "mode": "Mode",
        "status": "Status",
        "generated": "Generated",
        "scan": "Scan",
        "health": "HEALTH",
        "clarity": "CLARITY",
        "coverage": "COVERAGE",
        "verified_issues": "VERIFIED ISSUES",
        "pages": "pages",
        "groups": "groups",
        "instances": "instances",
        "score_scope": (
            "Health reflects functional checks on audited pages "
            "only. Clarity covers UX/accessibility issue groups on "
            "the same pages."),
        "coverage_blocked_title": "Coverage: BLOCKED — scores withheld",
        "coverage_limited_title": "Coverage: LIMITED — read scores with care",
        "coverage_counts": (
            "{audited} of {attempted} pages could be checked; "
            "{elements} interactive elements seen"),
        "coverage_queued": (
            "({queued} linked pages were still queued when the "
            "page limit stopped discovery)"),
        "coverage_blocked_body": (
            "The site blocked our test browser, so no score is "
            "shown — a blocked page is not a perfect page."),
        "coverage_limited_body": "Scores reflect only what we could see.",
        "coverage_full": (
            "Coverage: full — {audited} of {attempted} pages "
            "checked, {elements} interactive elements seen."),
        "why_scores": "Why these scores",
        "why_scores_sub": "Every deducted point, accounted for.",
        "deduction_line": (
            "{score} −{deduction} from {category} ({count} verified "
            "findings, diminishing returns{cap})"),
        "deduction_cap": ", cap {cap}",
        "deduction_plain": "{score} −{deduction} from {category}",
        "scores_withheld": (
            "Scores withheld: coverage was blocked ({reason}), so "
            "no Health/Clarity grade is claimed."),
        "load_measured_note": (
            "Load resilience measured in the load section below; "
            "not folded into the Health deduction above."),
        "load_unmeasured_note": (
            "Load resilience unmeasured (no load test ran); no "
            "deduction taken, and none claimed."),
        "load_breaking_line": (
            "Load breaking point: {vus} concurrent users (tested "
            "to {max_vus} VU)"),
        "fix_first": "Fix these first",
        "fix_first_sub": (
            "The highest-impact verified problems, in order. "
            "Details and proof for each are in the findings below."),
        "summary": "Scan summary",
        "verified_groups_label": "Verified issue groups",
        "verified_groups_value": (
            "{groups} groups, {instances} instances — "
            "{functional_groups} functional bug groups "
            "({functional_instances} instances), {ux_groups} "
            "UX/accessibility issue groups ({ux_instances} "
            "instances)"),
        "by_severity": "By severity",
        "by_component": "By component",
        "pages_audited": "Pages audited",
        "candidates_label": "Candidates / discarded by 2/2",
        "candidates_value": (
            "{candidates} candidate groups{instances}, "
            "{discarded} discarded as unverified (never shown as "
            "bugs)"),
        "candidates_instances": " ({count} instances)",
        "load_test": "Load test",
        "load_breaking": "breaking point {vus} concurrent users",
        "load_p95": "p95 {ms} ms",
        "load_error_rate": "error rate {rate}",
        "load_ran": "ran, see verdict",
        "load_verdict": "Load verdict",
        "load_step": "{vus} VU",
        "load_step_value": (
            "{requests} requests · errors {rate} · p95 {p95} ms"),
        "load_step_aborted": " · aborted to protect target",
        "verified_meaning_title": "What “Verified 2/2” means.",
        "verified_meaning": (
            "A candidate issue only enters this report if Testify "
            "replayed its reproduction steps twice in fresh, "
            "isolated browser contexts and the same failure "
            "occurred both times. Repeated instances of one issue "
            "(e.g. the same low-contrast colours on many "
            "elements/pages) are grouped: the representative "
            "instance is the one replayed 2/2, and the group lists "
            "its instances. Candidates that did not reproduce were "
            "discarded, not reported. Scores are computed from "
            "verified issue groups only."),
        "personas_heading": "What each persona did",
        "personas_sub": (
            "A persona with no findings says why — no forms to "
            "exercise, a gate/login wall, the page limit — instead "
            "of staying silent."),
        "col_persona": "Persona",
        "col_pages": "Pages",
        "col_verified_groups": "Verified groups",
        "col_outcome": "Outcome",
        "persona_outcome": "{count} verified issue groups",
        "no_findings": "No findings",
        "requirements_heading": "Your requirements, checked",
        "requirements_sub": (
            "{passed} passed, {failed} failed, {not_tested} not "
            "tested, of {total} acceptance criteria extracted from "
            "your documents. Pass means the mapped check actually "
            "ran and no verified finding matched; not tested is "
            "stated, never dressed as a pass."),
        "col_id": "ID",
        "col_requirement": "Requirement",
        "col_status": "Status",
        "col_evidence": "Evidence",
        "findings_heading": (
            "Verified issue groups ({groups} groups, "
            "{instances} instances)"),
        "findings_blocked": (
            "No findings are reported because the site blocked our "
            "test browser before any page could be audited. This "
            "is not a clean bill of health."),
        "findings_none": (
            "No verified findings. Every candidate either passed "
            "or failed to reproduce 2/2 and was discarded."),
        "component": "Component",
        "category": "Category",
        "viewport": "Viewport",
        "page": "Page",
        "selector": "Selector",
        "proof_heading": (
            "Proof of concept — reproduced 2/2 in fresh browser "
            "contexts"),
        "evidence_heading": "Evidence",
        "standard_label": "Standard / reference",
        "citation_source_label": "Citation source",
        "citation_standard": (
            "retrieved from the Testify knowledge base (platform "
            "standard/fix pattern)"),
        "citation_your_doc": "retrieved from your uploaded documents",
        "citation_template": (
            "deterministic template library (not retrieved)"),
        "fix_heading": "Suggested fix (guidance — adapt to your stack)",
        "screenshot_heading": "Screenshot",
        "screenshot_caption": (
            "Annotated; box = recorded element position, banner = "
            "position not recorded."),
        "screenshot_omitted": (
            "Screenshot omitted for this lower-severity finding to "
            "keep the report light; the proof steps and evidence "
            "above are the record, and the full frame is in the "
            "scan page / JSON export."),
        "suggestions_heading": "Unverified AI suggestions — NOT Verified 2/2",
        "suggestions_sub": (
            "The items below come from a vision model looking at "
            "screenshots. They were not replay-verified, do not "
            "affect the scores, and may be wrong. Treat them as "
            "design review notes, not bugs."),
        "details_heading": "Details",
        "details_sub": (
            "How the scores were reached, what was checked, and "
            "where to get the exports."),
        "appendix_heading": "Appendix — exports and reproduction",
        "appendix_body": (
            "From the scan page you can download: this PDF; JSON "
            "export; SARIF for GitHub code scanning; a CI summary "
            "with pass/fail thresholds; GitHub-issue markdown for "
            "every finding; and a Playwright reproduction script "
            "per finding that replays its proof of concept. "
            "Requirement coverage and triage records are included "
            "in the JSON export."),
        "generated_by": (
            "Generated by Testify. Findings verified 2/2 in fresh "
            "browser contexts; load figures describe the tested "
            "profile only. Fix snippets are guidance patterns, not "
            "drop-in patches."),
        "footer": "Testify — findings verified 2/2",
        "footer_page": "Page {page}",
        "none": "none",
        "unknown": "(unknown)",
        # Plain-language verdict (cover headline).
        "verdict_blocked": (
            "We could not check your site — it blocked our test "
            "browser. This is not a clean bill of health."),
        "verdict_clean": (
            "No verified problems found on the pages we could "
            "check. That is our strongest result."),
        "verdict_critical": (
            "{critical} critical problems need fixing first — "
            "each one is proven below with steps to reproduce it."),
        "verdict_critical_one": (
            "1 critical problem needs fixing first — it is proven "
            "below with steps to reproduce it."),
        "verdict_high": (
            "{high} serious problems found and proven below. "
            "Start with “Fix these first”."),
        "verdict_high_one": (
            "1 serious problem found and proven below. Start with "
            "“Fix these first”."),
        "verdict_some": (
            "{total} verified issue groups found. None critical; "
            "fix in the order shown."),
        "verdict_some_one": (
            "1 verified issue group found. None critical; fix in "
            "the order shown."),
    },
    "ar": {
        "scan_report": "تقرير الفحص",
        "cover_claim_a": "كل مشكلة في هذا التقرير أُعيد إنتاجها",
        "cover_claim_b": "في متصفحات جديدة معزولة قبل الإبلاغ عنها.",
        "target": "الموقع المفحوص",
        "mode": "وضع الفحص",
        "status": "الحالة",
        "generated": "تاريخ الإنشاء",
        "scan": "رقم الفحص",
        "health": "الصحة",
        "clarity": "الوضوح",
        "coverage": "التغطية",
        "verified_issues": "المشاكل الموثقة",
        "pages": "صفحة",
        "groups": "مجموعة",
        "instances": "حالة",
        "score_scope": (
            "تعكس درجة الصحة الفحوص الوظيفية على الصفحات المدققة "
            "فقط، وتغطي درجة الوضوح مجموعات مشاكل تجربة الاستخدام "
            "وإمكانية الوصول على الصفحات نفسها."),
        "coverage_blocked_title": "التغطية: محظورة — الدرجات محجوبة",
        "coverage_limited_title": "التغطية: محدودة — اقرأ الدرجات بحذر",
        "coverage_counts": (
            "أمكن فحص {audited} من {attempted} صفحة، وشوهد "
            "{elements} عنصر تفاعلي"),
        "coverage_queued": (
            "({queued} صفحة مرتبطة كانت ما تزال في الانتظار عندما "
            "أوقف حدّ الصفحات الاكتشاف)"),
        "coverage_blocked_body": (
            "حظر الموقع متصفح الاختبار الخاص بنا، لذلك لا تُعرض "
            "أي درجة — الصفحة المحظورة ليست صفحة سليمة."),
        "coverage_limited_body": "الدرجات تعكس فقط ما أمكننا رؤيته.",
        "coverage_full": (
            "التغطية: كاملة — فُحصت {audited} من {attempted} "
            "صفحة، وشوهد {elements} عنصر تفاعلي."),
        "why_scores": "لماذا هذه الدرجات؟",
        "why_scores_sub": "كل نقطة مخصومة موضحة ومحسوبة.",
        "deduction_line": (
            "{score}: خصم {deduction} بسبب {category} ({count} "
            "مشكلة موثقة، بعائد متناقص{cap})"),
        "deduction_cap": "، والحد الأقصى للخصم {cap}",
        "deduction_plain": "{score}: خصم {deduction} بسبب {category}",
        "scores_withheld": (
            "الدرجات محجوبة: كانت التغطية محظورة ({reason})، "
            "لذلك لا ندّعي أي درجة للصحة أو الوضوح."),
        "load_measured_note": (
            "قِيست مقاومة الحمل في قسم اختبار الحمل بالأسفل، ولم "
            "تُدمج في خصم الصحة أعلاه."),
        "load_unmeasured_note": (
            "مقاومة الحمل غير مقيسة (لم يُجرَ اختبار حمل)؛ لم "
            "يُخصم شيء، ولا ندّعي شيئًا."),
        "load_breaking_line": (
            "نقطة انهيار الحمل: {vus} مستخدم متزامن (اختُبر حتى "
            "{max_vus} مستخدم افتراضي)"),
        "fix_first": "أصلح هذه أولًا",
        "fix_first_sub": (
            "المشاكل الموثقة الأعلى أثرًا، بالترتيب. التفاصيل "
            "والأدلة لكل واحدة في قسم المشاكل بالأسفل."),
        "summary": "ملخص الفحص",
        "verified_groups_label": "مجموعات المشاكل الموثقة",
        "verified_groups_value": (
            "{groups} مجموعة، {instances} حالة — "
            "{functional_groups} مجموعة أخطاء وظيفية "
            "({functional_instances} حالة)، و{ux_groups} مجموعة "
            "مشاكل تجربة استخدام/إمكانية وصول ({ux_instances} حالة)"),
        "by_severity": "حسب الخطورة",
        "by_component": "حسب المكوّن",
        "pages_audited": "الصفحات المدققة",
        "candidates_label": "المرشحات / المستبعدة",
        "candidates_value": (
            "{candidates} مجموعة مرشحة{instances}، واستُبعدت "
            "{discarded} لأنها لم تثبت (لا تُعرض أبدًا كأخطاء)"),
        "candidates_instances": " ({count} حالة)",
        "load_test": "اختبار الحمل",
        "load_breaking": "نقطة الانهيار {vus} مستخدم متزامن",
        "load_p95": "زمن الاستجابة p95: {ms} مللي ثانية",
        "load_error_rate": "معدل الأخطاء {rate}",
        "load_ran": "أُجري، انظر الحكم بالأسفل",
        "load_verdict": "حكم الحمل",
        "load_step": "{vus} مستخدم افتراضي",
        "load_step_value": (
            "{requests} طلب · أخطاء {rate} · p95 {p95} مللي ثانية"),
        "load_step_aborted": " · أُوقف لحماية الموقع",
        "verified_meaning_title": "ماذا يعني «موثق 2/2»؟",
        "verified_meaning": (
            "لا تدخل أي مشكلة مرشحة هذا التقرير إلا إذا أعاد "
            "Testify تنفيذ خطوات إعادة إنتاجها مرتين في متصفحات "
            "جديدة معزولة وحدث الفشل نفسه في المرتين. الحالات "
            "المتكررة للمشكلة الواحدة (مثل ألوان التباين المنخفض "
            "نفسها على عناصر وصفحات كثيرة) تُجمَّع معًا: الحالة "
            "الممثلة هي التي أُعيد إنتاجها 2/2، والمجموعة تسرد "
            "حالاتها. المرشحات التي لم تثبت استُبعدت ولم يُبلَّغ "
            "عنها. تُحسب الدرجات من مجموعات المشاكل الموثقة فقط."),
        "personas_heading": "ماذا فعل كل مكوّن فحص؟",
        "personas_sub": (
            "المكوّن الذي لم يجد مشاكل يوضح السبب — لا نماذج "
            "لتجربتها، أو بوابة/جدار تسجيل دخول، أو حدّ الصفحات — "
            "بدلًا من الصمت."),
        "col_persona": "المكوّن",
        "col_pages": "الصفحات",
        "col_verified_groups": "المجموعات الموثقة",
        "col_outcome": "النتيجة",
        "persona_outcome": "{count} مجموعة مشاكل موثقة",
        "no_findings": "لا مشاكل",
        "requirements_heading": "متطلباتك، بعد فحصها",
        "requirements_sub": (
            "نجح {passed}، وفشل {failed}، ولم يُختبر {not_tested}، "
            "من أصل {total} معيار قبول مستخرج من مستنداتك. النجاح "
            "يعني أن الفحص المرتبط بالمعيار عمل فعليًا ولم تطابقه "
            "مشكلة موثقة؛ و«لم يُختبر» يُذكر كما هو ولا يُلبَس "
            "ثوب النجاح أبدًا."),
        "col_id": "الرقم",
        "col_requirement": "المتطلب",
        "col_status": "الحالة",
        "col_evidence": "الدليل",
        "findings_heading": (
            "مجموعات المشاكل الموثقة ({groups} مجموعة، "
            "{instances} حالة)"),
        "findings_blocked": (
            "لا تُعرض مشاكل لأن الموقع حظر متصفح الاختبار الخاص "
            "بنا قبل تدقيق أي صفحة. هذه ليست شهادة سلامة للموقع."),
        "findings_none": (
            "لا مشاكل موثقة. كل مرشحة إما نجحت أو فشلت في إعادة "
            "الإنتاج 2/2 فاستُبعدت."),
        "component": "المكوّن",
        "category": "التصنيف",
        "viewport": "عرض الشاشة",
        "page": "الصفحة",
        "selector": "المحدِّد",
        "proof_heading": (
            "إثبات المشكلة — أُعيد إنتاجها 2/2 في متصفحات جديدة "
            "(الخطوات مسجلة بالإنجليزية كما نُفذت)"),
        "evidence_heading": "الدليل (مسجل بالإنجليزية كما رُصد)",
        "standard_label": "المعيار / المرجع",
        "citation_source_label": "مصدر الاستشهاد",
        "citation_standard": (
            "مسترجع من قاعدة معرفة Testify (معيار/نمط إصلاح "
            "المنصة)"),
        "citation_your_doc": "مسترجع من مستنداتك المرفوعة",
        "citation_template": "مكتبة قوالب حتمية (غير مسترجع)",
        "fix_heading": "الإصلاح المقترح (إرشاد — كيّفه مع تقنياتك)",
        "screenshot_heading": "لقطة الشاشة",
        "screenshot_caption": (
            "موضحة بعلامات؛ الإطار = موضع العنصر المسجل، "
            "والشريط = الموضع غير مسجل."),
        "screenshot_omitted": (
            "حُذفت لقطة الشاشة لهذه المشكلة الأقل خطورة لإبقاء "
            "التقرير خفيفًا؛ خطوات الإثبات والدليل أعلاه هما "
            "السجل، والإطار الكامل في صفحة الفحص / تصدير JSON."),
        "suggestions_heading": "اقتراحات ذكاء اصطناعي غير موثقة — ليست 2/2",
        "suggestions_sub": (
            "العناصر التالية من نموذج رؤية نظر إلى لقطات الشاشة. "
            "لم يُتحقق منها بإعادة الإنتاج، ولا تؤثر في الدرجات، "
            "وقد تكون خاطئة. عاملها كملاحظات مراجعة تصميم، لا "
            "كأخطاء."),
        "details_heading": "التفاصيل",
        "details_sub": (
            "كيف حُسبت الدرجات، وما الذي فُحص، وأين تجد ملفات "
            "التصدير."),
        "appendix_heading": "ملحق — التصدير وإعادة الإنتاج",
        "appendix_body": (
            "من صفحة الفحص يمكنك تنزيل: هذا التقرير PDF؛ وتصدير "
            "JSON؛ وSARIF لفحص كود GitHub؛ وملخص CI بعتبات نجاح/"
            "فشل؛ وMarkdown لقضايا GitHub لكل مشكلة؛ وسكربت "
            "Playwright لإعادة إنتاج كل مشكلة يعيد تنفيذ إثباتها. "
            "تغطية المتطلبات وسجلات الفرز مضمنة في تصدير JSON."),
        "generated_by": (
            "أُنشئ بواسطة Testify. المشاكل موثقة 2/2 في متصفحات "
            "جديدة معزولة؛ وأرقام الحمل تصف مستوى الاختبار فقط. "
            "مقتطفات الإصلاح أنماط إرشادية، لا رقع جاهزة للصق."),
        "footer": "Testify — المشاكل موثقة 2/2",
        "footer_page": "صفحة {page}",
        "none": "لا شيء",
        "unknown": "(غير معروف)",
        "verdict_blocked": (
            "لم نتمكن من فحص موقعك — فقد حظر متصفح الاختبار "
            "الخاص بنا. هذه ليست شهادة سلامة للموقع."),
        "verdict_clean": (
            "لم نجد مشاكل موثقة في الصفحات التي تمكنا من فحصها. "
            "هذه أقوى نتيجة لدينا."),
        "verdict_critical": (
            "{critical} مشكلة حرجة تحتاج إلى الإصلاح أولًا — وكل "
            "واحدة مثبتة بالأسفل بخطوات إعادة إنتاجها."),
        "verdict_high": (
            "وجدنا {high} مشكلة خطيرة ومثبتة بالأسفل. ابدأ بقسم "
            "«أصلح هذه أولًا»."),
        "verdict_some": (
            "وجدنا {total} مجموعة مشاكل موثقة. لا توجد مشاكل "
            "حرجة؛ أصلحها بالترتيب الموضح."),
        "verdict_critical_one": (
            "مشكلة حرجة واحدة تحتاج إلى الإصلاح أولًا — وهي مثبتة "
            "بالأسفل بخطوات إعادة إنتاجها."),
        "verdict_high_one": (
            "وجدنا مشكلة خطيرة واحدة ومثبتة بالأسفل. ابدأ بقسم "
            "«أصلح هذه أولًا»."),
        "verdict_some_one": (
            "وجدنا مجموعة مشاكل موثقة واحدة. لا توجد مشاكل حرجة؛ "
            "أصلحها بالترتيب الموضح."),
    },
}



_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def ar_digits(text: Any) -> str:
    """Arabic-Indic digits for Arabic report chrome (2026-12-27
    decision: one number system in Arabic mode). The technical
    metric name p95 and URLs stay Latin; evidence/code quoted
    verbatim never passes through here."""
    out = str(text if text is not None else "")
    protected: list[str] = []

    def _keep(match: re.Match) -> str:
        protected.append(match.group(0))
        return "\ue000" + chr(0xE100 + len(protected) - 1) + "\ue001"

    out = re.sub(r"https?://\S+|p95", _keep, out)
    out = out.translate(_AR_DIGITS)
    out = re.sub(r"([٠-٩])\.([٠-٩])", r"\1٫\2", out)
    out = re.sub(r"([٠-٩])%", r"\1٪", out)
    for index, original in enumerate(protected):
        out = out.replace(
            "\ue000" + chr(0xE100 + index) + "\ue001", original)
    return out

class ReportStrings:
    """String table for one report language; English is the
    fallback for any key a translation has not caught up with."""

    def __init__(self, lang: str):
        self.lang = normalize_lang(lang)
        self._table = _STRINGS[self.lang]
        self._fallback = _STRINGS["en"]

    @property
    def is_arabic(self) -> bool:
        return self.lang == "ar"

    def t(self, key: str, **kwargs: Any) -> str:
        template = self._table.get(key) or self._fallback[key]
        rendered = template.format(**kwargs) if kwargs else template
        return ar_digits(rendered) if self.is_arabic else rendered


def strings_for(lang: Any) -> ReportStrings:
    return ReportStrings(normalize_lang(lang))


# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

_SEVERITY = {
    "en": {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM",
           "low": "LOW", "info": "INFO"},
    "ar": {"critical": "حرجة", "high": "خطيرة", "medium": "متوسطة",
           "low": "منخفضة", "info": "معلومة"},
}
_CATEGORY = {
    "en": {"functional": "Functional", "ux": "UX",
           "accessibility": "Accessibility", "rtl": "Arabic RTL",
           "network": "Network", "performance": "Performance",
           "security": "Security", "load": "Load"},
    "ar": {"functional": "وظيفية", "ux": "تجربة استخدام",
           "accessibility": "إمكانية وصول", "rtl": "اتجاه عربي",
           "network": "شبكة", "performance": "أداء",
           "security": "أمان", "load": "حمل"},
}
_PERSONA = {
    "en": {"double_clicker": "Double Clicker",
           "rtl_breaker": "RTL Breaker",
           "flaky_network": "Flaky Network",
           "input_fuzzer": "Input Fuzzer",
           "impatient_nav": "Impatient Nav",
           "ux_auditor": "UX Auditor",
           "security_auditor": "Security Auditor"},
    "ar": {"double_clicker": "النقر المزدوج",
           "rtl_breaker": "كاسر الاتجاه العربي",
           "flaky_network": "الشبكة المتقطعة",
           "input_fuzzer": "إدخال القيم الحدّية",
           "impatient_nav": "التنقل المتعجل",
           "ux_auditor": "مدقق تجربة الاستخدام",
           "security_auditor": "مدقق الأمان"},
}
_COVERAGE_LEVEL = {
    "en": {"full": "FULL", "limited": "LIMITED", "blocked": "BLOCKED",
           "unknown": "UNKNOWN"},
    "ar": {"full": "كاملة", "limited": "محدودة", "blocked": "محظورة",
           "unknown": "غير معروفة"},
}
_IMPACT_GROUP = {
    "en": {"Money and orders": "Money and orders",
           "Security": "Security",
           "Customers getting stuck": "Customers getting stuck",
           "Clarity and access": "Clarity and access"},
    "ar": {"Money and orders": "المال والطلبات",
           "Security": "الأمان",
           "Customers getting stuck": "عملاء عالقون",
           "Clarity and access": "الوضوح وإمكانية الوصول"},
}
_MODE = {
    "en": {"safe_live": "Safe Live", "full_chaos": "Full Chaos"},
    "ar": {"safe_live": "Safe Live (خفيف)",
           "full_chaos": "Full Chaos (ضغط)"},
}
_STATUS = {
    "en": {"completed": "Completed",
           "partial_timeout": "Completed partially (timed out)",
           "running": "Running", "failed": "Failed",
           "queued": "Queued"},
    "ar": {"completed": "اكتمل", "partial_timeout": "اكتمل جزئيًا (انتهت المهلة)",
           "running": "قيد التشغيل", "failed": "فشل", "queued": "في الانتظار"},
}
_REQ_STATUS = {
    "en": {"pass": "PASS", "fail": "FAIL", "not_tested": "NOT TESTED"},
    "ar": {"pass": "ناجح", "fail": "فاشل", "not_tested": "لم يُختبر"},
}
_SCORE_NAME = {
    "en": {"health": "Health", "clarity": "Clarity"},
    "ar": {"health": "الصحة", "clarity": "الوضوح"},
}


def _lookup(table: dict[str, dict[str, str]], lang: str,
            value: Any) -> str:
    key = str(value or "")
    return table[normalize_lang(lang)].get(key, key)


def severity_label(lang: str, severity: Any) -> str:
    return _lookup(_SEVERITY, lang, str(severity or "").lower())


def category_label(lang: str, category: Any) -> str:
    return _lookup(_CATEGORY, lang, str(category or "").lower())


def persona_label(lang: str, persona: Any) -> str:
    return _lookup(_PERSONA, lang, persona)


def coverage_level_label(lang: str, level: Any) -> str:
    return _lookup(_COVERAGE_LEVEL, lang, str(level or "unknown").lower())


def impact_group_label(lang: str, group: str) -> str:
    return _lookup(_IMPACT_GROUP, lang, group)


def mode_label(lang: str, mode: Any) -> str:
    return _lookup(_MODE, lang, mode)


def status_label(lang: str, status: Any) -> str:
    return _lookup(_STATUS, lang, status)


def requirement_status_label(lang: str, status: Any) -> str:
    return _lookup(_REQ_STATUS, lang, str(status or "").lower())


def score_name_label(lang: str, name: str) -> str:
    return _lookup(_SCORE_NAME, lang, name)


# ---------------------------------------------------------------------------
# Coverage reason phrases (mirror app/engine/coverage.py codes)
# ---------------------------------------------------------------------------

_REASON_AR = {
    "captcha_or_bot_check": "عرض على متصفح الاختبار فحص بوت / كابتشا",
    "sign_in_redirect": "حوّل متصفح الاختبار إلى صفحة تسجيل دخول",
    "near_empty_page": "جاءت الصفحة شبه فارغة",
    "credentials_unavailable": "تعذّرت قراءة حساب الاختبار المحفوظ. أعد حفظه لفحص الصفحات الخاصة",
    "request_budget": "بلغ الفحص الحد الأقصى للطلبات قبل اكتمال الاختبارات",
    "login_failed": "تعذّر تأكيد تسجيل الدخول، فاقتصر الفحص على الصفحات العامة",
    "root_page_unreachable": "تعذر تحميل الصفحة",
    "some_pages_unreachable": "تعذر تحميل بعض الصفحات",
    "few_interactive_elements": (
        "عناصر تفاعلية قليلة جدًا كانت ظاهرة للفحص"),
    "consent_wall": (
        "عرض على متصفح الاختبار جدار موافقة/كوكيز لم يستطع تجاوزه"),
    "redirect_interstitial": (
        "توقف عند صفحة تحويل بدلًا من الموقع نفسه"),
    "redirected_to_another_site": (
        "حوّل العنوان متصفح الاختبار إلى موقع مختلف عن المدخل"),
    "load_failed": "تعذر تحميل بعض الصفحات",
    "entry_gate": (
        "فتح ببوابة دخول (اختيار دولة/لغة/كوكيز) لم يستطع متصفح "
        "الاختبار تجاوزها، فلم تُفحص الصفحات الحقيقية خلفها"),
    "discovery_capped": (
        "توقف الفحص عند حدّ الصفحات مع بقاء صفحات مرتبطة في "
        "الانتظار، فلم يُفحص بقية الموقع"),
}


def reason_plain_ar(reason: str | None) -> str:
    if not reason:
        return "حظر متصفح الاختبار الخاص بنا"
    if reason.startswith("http_"):
        return f"ردّ على متصفح الاختبار بـ HTTP {reason[5:]}"
    return _REASON_AR.get(reason, "حظر متصفح الاختبار الخاص بنا")


# ---------------------------------------------------------------------------
# Persona zero-result reasons (templates in app/engine/aggregate.py)
# ---------------------------------------------------------------------------

_PERSONA_REASON_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^No submit controls or dead-control candidates "
                r"found on the audited pages$"),
     "لم توجد عناصر إرسال أو مرشحات لعناصر معطلة في الصفحات المدققة"),
    (re.compile(r"^Exercised (\d+) submit control\(s\) and probed "
                r"(\d+) control\(s\); no duplicate submission or "
                r"dead control observed$"),
     "جُرّب {0} عنصر إرسال وفُحص {1} عنصر؛ لم يُلاحظ إرسال مكرر "
     "ولا عنصر معطل"),
    (re.compile(r"^No forms or submit controls on the audited pages$"),
     "لا نماذج ولا عناصر إرسال في الصفحات المدققة"),
    (re.compile(r"^No forms found on the audited pages$"),
     "لم توجد نماذج في الصفحات المدققة"),
    (re.compile(r"^No search control found; network-failure reload "
                r"produced no stuck or unhandled state$"),
     "لم يوجد عنصر بحث؛ وإعادة التحميل مع فشل الشبكة لم تنتج حالة "
     "عالقة أو غير معالَجة"),
    (re.compile(r"^Search exercised under network failure; UI "
                r"recovered or showed an error state$"),
     "جُرّب البحث مع فشل الشبكة؛ الواجهة تعافت أو عرضت حالة خطأ"),
    (re.compile(r"^RTL/language checks ran; no overflow or "
                r"direction failure reproduced$"),
     "عملت فحوص الاتجاه العربي/اللغة؛ لم يثبت تجاوز أو فشل اتجاه"),
    (re.compile(r"^Rapid navigation exercised; no corrupted or "
                r"blank state reproduced$"),
     "جُرّب التنقل السريع؛ لم تثبت حالة تالفة أو فارغة"),
    (re.compile(r"^Static UX/accessibility audit found no issues$"),
     "التدقيق الثابت لتجربة الاستخدام/إمكانية الوصول لم يجد مشاكل"),
    (re.compile(r"^Ran and found no verified issues$"),
     "عمل ولم يجد مشاكل موثقة"),
    (re.compile(r"^(.*) Coverage was (limited|blocked)"
                r"(?: \(([^)]*)\))?, so pages behind the gate/login "
                r"wall or beyond the page limit were not exercised\.$"),
     None),  # composed below from the translated head
]


def persona_reason_ar(reason: str | None) -> str | None:
    """Translate a known persona outcome reason; None = unknown,
    caller keeps the original text."""
    if not reason:
        return None
    text = str(reason).strip()
    suffix = re.match(
        r"^(.*) Coverage was (limited|blocked)(?: \(([^)]*)\))?, so "
        r"pages behind the gate/login wall or beyond the page limit "
        r"were not exercised\.$", text)
    if suffix:
        head = persona_reason_ar(suffix.group(1))
        if head is None:
            return None
        level = "محدودة" if suffix.group(2) == "limited" else "محظورة"
        code = f" ({suffix.group(3)})" if suffix.group(3) else ""
        return ar_digits(f"{head} كانت التغطية {level}{code}، فلم تُجرَّب "
                "الصفحات خلف البوابة/جدار تسجيل الدخول أو بعد حدّ "
                "الصفحات.")
    for pattern, template in _PERSONA_REASON_PATTERNS:
        if template is None:
            continue
        match = pattern.match(text)
        if match:
            return ar_digits(template.format(*match.groups()))
    return None


# ---------------------------------------------------------------------------
# Load verdict templates (app/engine/loadtest.py verdict_for)
# ---------------------------------------------------------------------------

_LOAD_VERDICT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^Load test produced no completed requests; "
                r"no verdict\.$"),
     "اختبار الحمل لم ينتج طلبات مكتملة؛ لا حكم."),
    (re.compile(r"^Could not sustain even (\d+) concurrent users: "
                r"error rate reached ([\d.]+%) \(threshold "
                r"([\d.]+%)\)\.$"),
     "لم يتحمل حتى {0} مستخدم متزامن: بلغ معدل الأخطاء {1} "
     "(العتبة {2})."),
    (re.compile(r"^Held steady up to (\d+) concurrent users; errors "
                r"crossed ([\d.]+%) at (\d+) concurrent users "
                r"\(([\d.]+%) errors\)\.$"),
     "ثبت حتى {0} مستخدم متزامن؛ وتجاوزت الأخطاء {1} عند {2} "
     "مستخدم متزامن ({3} أخطاء)."),
    (re.compile(r"^Held steady up to (\d+) concurrent users "
                r"\(highest level tested; not proven beyond it\)\.$"),
     "ثبت حتى {0} مستخدم متزامن (أعلى مستوى اختُبر؛ غير مثبت "
     "بعده)."),
]
_LOAD_ABORTED = re.compile(
    r" Test aborted early to protect the target after errors "
    r"passed ([\d.]+%)\.$")


def load_verdict_ar(verdict: str | None) -> str | None:
    if not verdict:
        return None
    text = str(verdict).strip()
    aborted = ""
    match = _LOAD_ABORTED.search(text)
    if match:
        aborted = (f" أُوقف الاختبار مبكرًا لحماية الموقع بعد "
                   f"تجاوز الأخطاء {match.group(1)}.")
        text = text[:match.start()].rstrip()
        if not text.endswith("."):
            text += "."
    for pattern, template in _LOAD_VERDICT_PATTERNS:
        found = pattern.match(text)
        if found:
            return ar_digits(template.format(*found.groups()) + aborted)
    return None


# ---------------------------------------------------------------------------
# Finding-title translation (engine templates -> Arabic)
# ---------------------------------------------------------------------------

def _q(label: str) -> str:
    """Quoted element label, kept verbatim inside Arabic quotes."""
    return f"«{label}»"


# Each entry: (pattern, builder(match) -> arabic title). Patterns
# mirror the f-string templates that generate titles in the engine;
# interpolated labels/numbers/paths pass through unchanged.
_TITLE_PATTERNS: list[tuple[re.Pattern, Any]] = [
    (re.compile(r"^Double-click on '(.+)' created duplicate "
                r"submissions$"),
     lambda m: f"النقر المزدوج على {_q(m.group(1))} أنشأ إرسالات مكررة"),
    (re.compile(r"^Dead control: '(.+)' does nothing when clicked$"),
     lambda m: (f"عنصر تحكم معطّل: {_q(m.group(1))} لا يفعل شيئًا "
                "عند النقر عليه")),
    (re.compile(r"^Possible dead control: '(.+)' has no href, form, "
                r"or disclosure wiring$"),
     lambda m: (f"عنصر تحكم يُحتمل أنه معطّل: {_q(m.group(1))} بلا "
                "رابط أو نموذج أو آلية فتح")),
    (re.compile(r"^Enter key in a form field reloads the page "
                r"\(implicit submission with no handler\)$"),
     lambda m: ("مفتاح Enter في حقل نموذج يعيد تحميل الصفحة "
                "(إرسال ضمني بلا معالج)")),
    (re.compile(r"^UI stuck in loading state after network failure "
                r"\(no error message, no recovery\)$"),
     lambda m: ("الواجهة عالقة في حالة التحميل بعد فشل الشبكة "
                "(بلا رسالة خطأ ولا استرداد)")),
    (re.compile(r"^Unhandled error when network fails during search$"),
     lambda m: "خطأ غير معالَج عند فشل الشبكة أثناء البحث"),
    (re.compile(r"^Unhandled HTTP 500 from the API leaves the UI "
                r"stuck / erroring with no user message$"),
     lambda m: ("خطأ HTTP 500 غير معالَج من واجهة البرمجة يترك "
                "الواجهة عالقة بلا رسالة للمستخدم")),
    (re.compile(r"^Negative quantity accepted and produces a "
                r"negative total$"),
     lambda m: "قُبلت كمية سالبة وأنتجت إجماليًا سالبًا"),
    (re.compile(r"^Numeric field accepts negative values \(no min "
                r"constraint\)$"),
     lambda m: "حقل رقمي يقبل قيمًا سالبة (بلا حد أدنى)"),
    (re.compile(r"^Invalid (email|url) value passes field "
                r"validation$"),
     lambda m: ("قيمة " + ("بريد إلكتروني" if m.group(1) == "email"
                            else "رابط")
                + " غير صالحة تجتاز التحقق من الحقل")),
    (re.compile(r"^Zero quantity accepted and produces a \$0 total$"),
     lambda m: "قُبلت كمية صفرية وأنتجت إجماليًا بقيمة 0 دولار"),
    (re.compile(r"^Page error after fuzzing '(.+)' with (.+) input$"),
     lambda m: (f"خطأ في الصفحة بعد إدخال قيم حدّية في "
                f"{_q(m.group(1))} (نوع الإدخال: {m.group(2)})")),
    (re.compile(r"^Server/page error when submitting fuzzed input$"),
     lambda m: "خطأ في الخادم/الصفحة عند إرسال إدخال حدّي"),
    (re.compile(r"^Search query is reflected as raw HTML \(markup "
                r"injection / XSS hole\)$"),
     lambda m: ("يُعاد عرض استعلام البحث كـ HTML خام (حقن وسوم / "
                "ثغرة XSS)")),
    (re.compile(r"^Corrupted state shown after rapid navigation "
                r"\('(.+)' visible to the user\)$"),
     lambda m: (f"حالة تالفة تظهر بعد التنقل السريع "
                f"({_q(m.group(1))} ظاهرة للمستخدم)")),
    (re.compile(r"^Blank screen after rapid navigation$"),
     lambda m: "شاشة فارغة بعد التنقل السريع"),
    (re.compile(r"^Keyboard focus trap: Tab cannot move past "
                r"'(.+)'$"),
     lambda m: (f"مصيدة تركيز لوحة المفاتيح: مفتاح Tab لا يتجاوز "
                f"{_q(m.group(1))}")),
    (re.compile(r"^Unhandled page errors during rapid "
                r"back/forward/reload$"),
     lambda m: ("أخطاء صفحة غير معالَجة أثناء الرجوع/التقدم/إعادة "
                "التحميل السريع")),
    (re.compile(r"^Horizontal overflow of (\d+)px at (\d+)px "
                r"viewport$"),
     lambda m: (f"تجاوز أفقي بمقدار {m.group(1)}px عند عرض شاشة "
                f"{m.group(2)}px")),
    (re.compile(r'^Arabic content rendered without dir="rtl"$'),
     lambda m: 'محتوى عربي يُعرض دون dir="rtl"'),
    (re.compile(r"^Text contrast ([\d.]+):1 below WCAG ([\d.]+):1 "
                r"minimum$"),
     lambda m: (f"تباين النص {m.group(1)}:1 أقل من الحد الأدنى "
                f"{m.group(2)}:1 وفق WCAG")),
    (re.compile(r"^Vague control label: '(.+)'$"),
     lambda m: f"تسمية عنصر تحكم غامضة: {_q(m.group(1))}"),
    (re.compile(r"^Duplicate CTA '(.+)' appears (\d+) times$"),
     lambda m: (f"زر دعوة مكرر {_q(m.group(1))} يظهر "
                f"{m.group(2)} مرات")),
    (re.compile(r"^Image without alt attribute$"),
     lambda m: "صورة دون نص بديل (alt)"),
    (re.compile(r"^Form field without an accessible label "
                r"\((.+) input\)$"),
     lambda m: f"حقل نموذج دون تسمية ميسّرة (حقل {m.group(1)})"),
    (re.compile(r"^Page has no <h1> heading$"),
     lambda m: "الصفحة بلا عنوان <h1>"),
    (re.compile(r'^Missing <meta name="viewport"> — page will not '
                r"scale to mobile screens$"),
     lambda m: ('غياب وسم <meta name="viewport"> — الصفحة لن تتكيف '
                "مع شاشات الجوال")),
    (re.compile(r"^Duplicate element id '(.+)' used (\d+) times$"),
     lambda m: (f"معرّف عنصر مكرر {_q(m.group(1))} مستخدم "
                f"{m.group(2)} مرات")),
    (re.compile(r"^Heading order skips from h(\d) to h(\d)$"),
     lambda m: (f"ترتيب العناوين يقفز من h{m.group(1)} إلى "
                f"h{m.group(2)}")),
    (re.compile(r"^Text is clipped/truncated with no way to read "
                r"it in full$"),
     lambda m: "نص مقصوص/مختصر دون وسيلة لقراءته كاملًا"),
    (re.compile(r"^(Phone|Date) number inside RTL text without "
                r"bidi isolation \(groups render in reversed "
                r"order\)$"),
     lambda m: ("رقم " + ("هاتف" if m.group(1) == "Phone" else "تاريخ")
                + " داخل نص عربي دون عزل اتجاه (تظهر مجموعاته "
                "بترتيب معكوس)")),
    (re.compile(r"^(\d+) mobile tap target\(s\) smaller than "
                r"(\d+)px$"),
     lambda m: (f"{m.group(1)} هدف لمس على الجوال أصغر من "
                f"{m.group(2)}px")),
    (re.compile(r"^Broken internal link: (\S+) returns HTTP "
                r"(\d{3})$"),
     lambda m: (f"رابط داخلي مكسور: {m.group(1)} يعيد HTTP "
                f"{m.group(2)}")),
    (re.compile(r"^Uncaught JavaScript error on page load$"),
     lambda m: "خطأ JavaScript غير ملتقط عند تحميل الصفحة"),
    (re.compile(r"^Console error on page load$"),
     lambda m: "خطأ في وحدة التحكم عند تحميل الصفحة"),
    (re.compile(r"^(\d+) same-origin asset\(s\) failed to load "
                r"\(4xx/5xx or network failure\)$"),
     lambda m: (f"فشل تحميل {m.group(1)} ملف من نفس النطاق "
                "(4xx/5xx أو فشل شبكة)")),
    (re.compile(r"^Missing security headers: (.+)$"),
     lambda m: f"ترويسات أمان مفقودة: {m.group(1)}"),
    (re.compile(r"^Cookie '(.+)' missing flags \((.+)\)$"),
     lambda m: (f"ملف تعريف الارتباط {_q(m.group(1))} تنقصه خصائص الأمان "
                f"({m.group(2).replace('no ', '')})")),
    (re.compile(r"^Mixed content: (\d+) resource\(s\) loaded over "
                r"plain HTTP on an HTTPS page$"),
     lambda m: (f"محتوى مختلط: {m.group(1)} مورد يُحمَّل عبر HTTP "
                "عادي داخل صفحة HTTPS")),
    (re.compile(r"^Possible exposed secret in public JavaScript "
                r"\((.+)\) at (.+)$"),
     lambda m: (f"سرّ يُحتمل انكشافه في JavaScript عام "
                f"({'تعيين مفتاح واجهة برمجة' if m.group(1) == 'generic API key assignment' else m.group(1)}) في {m.group(2)}")),
]

_GROUP_SUFFIX = re.compile(
    r"^(.*) — (\d+) instances on (\d+) page\(s\)$")


def translate_finding_title(title: Any) -> str | None:
    """Arabic title for a known engine template, else None.

    The aggregate group suffix ("— N instances on M pages",
    appended by finalize_group_titles) is translated separately so
    grouped titles still match their base template.
    """
    if not title:
        return None
    text = str(title).strip()
    suffix = ""
    grouped = _GROUP_SUFFIX.match(text)
    if grouped:
        text = grouped.group(1)
        suffix = (f" — {grouped.group(2)} حالة في "
                  f"{grouped.group(3)} صفحة")
    narrow = re.fullmatch(r"Layout breaks at (\d+)px device width: page scrolls sideways by (\d+)px", text)
    if narrow:
        return f"تمرير أفقي بمقدار {narrow[2]} بكسل عند عرض {narrow[1]} بكسل" + suffix
    clipped = re.fullmatch(r"Text cut off at (\d+)% text size on (\d+) element\(s\) \(font scaling\)", text)
    if clipped:
        return f"اقتطاع النص عند تكبيره إلى {clipped[1]}٪ في {clipped[2]} من العناصر" + suffix
    for pattern, builder in _TITLE_PATTERNS:
        match = pattern.match(text)
        if match:
            return builder(match) + suffix
    return None


def localized_title(lang: str, title: Any) -> str:
    """Title in the report language; original text when no known
    template matches (Arabic framing still surrounds it)."""
    if normalize_lang(lang) == "ar":
        translated = translate_finding_title(title)
        if translated:
            return ar_digits(translated)
    return str(title or "")


# ---------------------------------------------------------------------------
# Deterministic triage user-impact lines (app/triage/core.py) and the
# Arabic summary line built from counts (the stored summary_verdict
# is English; an Arabic report recomposes it from the same numbers
# instead of printing English under an Arabic headline).
# ---------------------------------------------------------------------------

_USER_IMPACT_AR = {
    "Customers can be charged or ordered twice.":
        "قد يُخصم من العملاء مرتين أو يتكرر طلبهم.",
    "Negative totals corrupt orders and pricing trust.":
        "الإجماليات السالبة تفسد الطلبات وثقة التسعير.",
    "Free orders and broken fulfilment.":
        "طلبات مجانية وتنفيذ معطّل.",
    "Markup injection can hijack other users' sessions.":
        "حقن الوسوم قد يخطف جلسات مستخدمين آخرين.",
    "Clickjacking and content-sniffing protections are absent.":
        "حمايات اختطاف النقر واستنشاق نوع المحتوى غائبة.",
    "Cookie theft via script and CSRF become easier.":
        "سرقة ملفات الارتباط بالسكربت وهجمات CSRF تصبح أسهل.",
    "Anyone can extract and abuse the key.":
        "أي شخص يستطيع استخراج المفتاح وإساءة استخدامه.",
    "Customers hit a dead end from your own navigation.":
        "العملاء يصلون إلى طريق مسدود من تنقّل موقعك نفسه.",
    "Keyboard users cannot leave the control.":
        "مستخدمو لوحة المفاتيح لا يستطيعون مغادرة العنصر.",
    "Numbers render scrambled for Arabic readers.":
        "الأرقام تظهر مشوشة للقراء العرب.",
    "The UI sticks on loading with no recovery path.":
        "الواجهة تعلق في التحميل بلا طريق للاسترداد.",
    "Depends on the affected journey; severity reflects the "
    "verified behaviour.":
        "يعتمد على رحلة المستخدم المتأثرة؛ الخطورة تعكس السلوك "
        "الموثق.",
}


def user_impact_ar(impact: str | None) -> str | None:
    if not impact:
        return None
    return _USER_IMPACT_AR.get(str(impact).strip())


def summary_line_ar(report: dict[str, Any]) -> str:
    """Arabic equivalent of build_summary_verdict, from counts."""
    counts = report.get("counts") or {}
    findings = report.get("findings") or []
    groups = counts.get("total", len(findings))
    instances = counts.get("instances", groups)
    pages = len(report.get("pages_visited") or [])
    parts = [
        f"{groups} مجموعة مشاكل موثقة ({instances} حالة)"
        + (f" عبر {pages} صفحة" if pages else "")
        + f": {counts.get('functional_groups', 0)} مجموعة أخطاء "
        f"وظيفية ({counts.get('functional_instances', 0)} حالة)، "
        f"و{counts.get('ux_groups', 0)} مجموعة مشاكل تجربة "
        f"استخدام/إمكانية وصول ({counts.get('ux_instances', 0)} "
        "حالة)"
    ]
    discarded = report.get("discarded_count")
    if discarded:
        parts.append(
            f"واستُبعدت {discarded} مجموعة مرشحة بتحقق 2/2")
    health = report.get("health_score")
    clarity = report.get("clarity_score")
    if health is not None and clarity is not None:
        parts.append(f"الصحة {health}/100، الوضوح {clarity}/100")
    return ar_digits("؛ ".join(parts) + ".")
