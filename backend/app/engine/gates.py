"""Entry gates: country/language selector, cookie banner, continue page.

Real stores often open behind a gate — "اختر الدولة: مصر / السعودية",
"Select your country", a cookie-consent banner, or a bare
Continue/Enter page. A scanner that cannot pass it audits the gate
itself, flips between the same two pages, and reports on a site it
never saw (observed on real gated sites).

This module is the pure half: detection + deterministic choice over a
DOM snapshot, no browser, no LLM. The executor that clicks the plan
lives in ``app.engine.runner.pass_entry_gate`` and replays the same
choice in every fresh context (discovery, each persona, verifier
replay), because contexts share no cookies by design.

Choice policy (deterministic, same every replay):
Egypt/مصر first, then Arabic/العربية, then the first enabled option
in document order; then a confirm/continue button if one is present.

Safety: a plan never clicks login/checkout/payment/destructive
controls — every selected control must classify as
``ActionClass.GATE`` via ``classify.classify_gate_control``, which
refuses that language/URLs. A captcha/bot-check page or a page with a
password field is never treated as a gate at all. A rich page that
merely has a footer country switcher is not a gate either: country/
language detection needs a selector prompt, or an option cluster on a
thin page.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from app.engine.classify import (
    ActionClass,
    classify_gate_control,
    gate_label_role,
    normalize_text,
)
from app.engine.dom import InteractiveElement, PageSnapshot

GATE_KINDS = ("country", "language", "cookie", "continue")

# ---------------------------------------------------------------------------
# Vocabulary (matched on normalize_text output: Arabic variants folded)
# ---------------------------------------------------------------------------

# (canonical display, aliases, rank) — rank 0 Egypt, 1 Arabic, 2 rest.
# Document order breaks ties inside a rank, so the choice is stable.
_COUNTRY_OPTIONS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Egypt", ("egypt", "مصر", "eg"), 0),
    ("Saudi Arabia", ("saudi arabia", "saudi", "السعودية",
                      "المملكة العربية السعودية", "sa"), 2),
    ("United Arab Emirates", ("united arab emirates", "uae", "الإمارات",
                              "الامارات العربية المتحدة", "ae"), 2),
    ("Kuwait", ("kuwait", "الكويت", "kw"), 2),
    ("Qatar", ("qatar", "قطر", "qa"), 2),
    ("Bahrain", ("bahrain", "البحرين", "bh"), 2),
    ("Oman", ("oman", "عمان", "سلطنة عمان", "om"), 2),
    ("Jordan", ("jordan", "الأردن", "jo"), 2),
    ("Lebanon", ("lebanon", "لبنان", "lb"), 2),
    ("Iraq", ("iraq", "العراق", "iq"), 2),
    ("Morocco", ("morocco", "المغرب", "ma"), 2),
    ("Algeria", ("algeria", "الجزائر", "dz"), 2),
    ("Tunisia", ("tunisia", "تونس", "tn"), 2),
    ("Libya", ("libya", "ليبيا", "ly"), 2),
    ("Sudan", ("sudan", "السودان", "sd"), 2),
    ("Syria", ("syria", "سوريا", "sy"), 2),
    ("Yemen", ("yemen", "اليمن", "ye"), 2),
    ("Palestine", ("palestine", "فلسطين", "ps"), 2),
    ("Turkey", ("turkey", "türkiye", "تركيا", "tr"), 2),
    ("United Kingdom", ("united kingdom", "uk", "بريطانيا", "gb"), 2),
    ("United States", ("united states", "usa", "أمريكا", "us"), 2),
    ("Germany", ("germany", "deutschland", "ألمانيا", "de"), 2),
    ("France", ("france", "فرنسا", "fr"), 2),
    ("India", ("india", "الهند", "in"), 2),
    ("Pakistan", ("pakistan", "باكستان", "pk"), 2),
)
_LANGUAGE_OPTIONS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Arabic", ("arabic", "العربية", "عربي", "ar"), 1),
    ("English", ("english", "الإنجليزية", "انجليزي", "en"), 2),
    ("French", ("french", "français", "الفرنسية", "fr"), 2),
    ("German", ("german", "deutsch", "الألمانية"), 2),
    ("Spanish", ("spanish", "español", "الإسبانية"), 2),
    ("Turkish", ("turkish", "türkçe", "التركية"), 2),
    ("Urdu", ("urdu", "الأردية"), 2),
)
_ALL_OPTIONS = _COUNTRY_OPTIONS + _LANGUAGE_OPTIONS

_COUNTRY_PROMPTS = (
    "select your country", "choose your country", "select country",
    "choose country", "select your region", "choose your region",
    "select region", "choose region", "which country",
    "country or region", "country region", "shop in your country",
    "اختر الدولة", "اختر دولتك", "اختر البلد", "اختر بلدك",
    "حدد الدولة", "حدد البلد", "اختر المنطقة", "يرجى اختيار الدولة",
    "يرجي اختيار الدولة", "اختيار الدولة", "اختيار البلد",
    "الدولة المنطقة", "من أي بلد",
)
_LANGUAGE_PROMPTS = (
    "select your language", "choose your language", "select language",
    "choose language", "اختر اللغة", "اختر لغتك", "حدد اللغة",
    "يرجى اختيار اللغة", "اختيار اللغة",
)
_COOKIE_PHRASES = (
    "cookies", "cookie", "ملفات تعريف الارتباط", "الكوكيز", "كوكيز",
)
# Banner phrasing, as opposed to a footer "Cookie policy" mention:
# a bare "Accept"/"OK" button is only a cookie accept in this context
# (or beside reject/manage controls, or on a thin page) — never merely
# because the word cookies appears somewhere on a rich page.
_COOKIE_BANNER_PHRASES = (
    "we use cookies", "use cookies to", "uses cookies",
    "this site uses cookies", "we value your privacy",
    "نستخدم ملفات تعريف الارتباط", "يستخدم هذا الموقع ملفات تعريف الارتباط",
    "باستخدامك للموقع", "نستخدم الكوكيز",
)
_COOKIE_REJECT_OR_MANAGE = (
    "reject", "reject all", "manage preferences", "cookie settings",
    "customize", "رفض", "إدارة التفضيلات", "اعدادات الكوكيز",
    "إعدادات ملفات تعريف الارتباط",
)
_CONTINUE_PROMPTS = (
    "click continue", "press continue", "continue to enter",
    "enter the site", "enter our site", "click to enter",
    "اضغط متابعة", "اضغط للمتابعة", "متابعة للدخول",
    "للدخول إلى الموقع", "للدخول الي الموقع", "اضغط دخول",
)
# Never interact: bot checks and credential pages are not gates.
_NEVER_GATE_PHRASES = (
    "verify you are human", "are you a robot", "not a robot",
    "captcha", "recaptcha", "hcaptcha", "لست روبوت", "كابتشا",
    "تحقق من أنك", "أثبت أنك لست",
)
_CHECKOUT_PAGE_PHRASES = (
    "checkout", "place order", "order summary", "payment",
    "إتمام الشراء", "ملخص الطلب", "الدفع",
)
_SELECT_LABEL_COUNTRY = ("country", "region", "الدولة", "البلد", "المنطقة")
_SELECT_LABEL_LANGUAGE = ("language", "اللغة")

_EGYPT_CANDIDATES = ("Egypt", "مصر")
_ARABIC_CANDIDATES = ("Arabic", "العربية")


def _contains(norm_text: str, phrases: tuple[str, ...]) -> bool:
    padded = f" {norm_text} "
    return any(f" {normalize_text(p)} " in padded for p in phrases)


def _label(el: InteractiveElement) -> str:
    return (el.name or el.text or "").strip()


def _option_match(el: InteractiveElement) -> tuple[str, int] | None:
    """(canonical, rank) if this element is a known country/language
    option, by label or by locale-looking href."""
    norm = normalize_text(_label(el))
    if norm and len(norm) <= 48:
        for canonical, aliases, rank in _ALL_OPTIONS:
            for alias in aliases:
                alias_norm = normalize_text(alias)
                if norm == alias_norm:
                    return canonical, rank
                # "Egypt (EGP)", "مصر - العربية", "Shop in Egypt":
                # alias as a whole phrase in a short label. Two-letter
                # codes only count as the whole label (above), never
                # as a substring of a sentence.
                if len(alias_norm) > 2 and f" {alias_norm} " in f" {norm} ":
                    return canonical, rank
    href = (el.href or "").strip()
    if href and not href.lower().startswith(("javascript:", "#")):
        try:
            parts = urlsplit(href)
        except ValueError:
            return None
        query = {k.lower(): v.lower() for k, v in parse_qsl(parts.query)}
        codes = set()
        for key in ("country", "lang", "language", "locale"):
            if key in query:
                codes.update(query[key].replace("_", "-").split("-"))
        for canonical, aliases, rank in _ALL_OPTIONS:
            code_aliases = {a for a in aliases if len(a) == 2}
            if codes & code_aliases and norm and len(norm) <= 48:
                return canonical, rank
    return None


def _is_clickable_option(el: InteractiveElement) -> bool:
    if el.disabled or not el.selector:
        return False
    if el.visible:
        return True
    # Custom radio/checkbox cards hide the real input behind a styled
    # label; the input is still the deterministic click target
    # (executor falls back to a forced click). Other invisible
    # elements are not gate options.
    return el.tag == "input" and (el.type or "").lower() in ("radio", "checkbox")


def _gate_safe(el: InteractiveElement, *, kind: str,
               known_option: bool = False) -> bool:
    return classify_gate_control(
        text=el.text, aria_label=el.name, href=el.href or None,
        type_attr=el.type or None, tag=el.tag, role=el.role or None,
        form_action=el.form_action or None,
        form_method=el.form_method or None,
        gate_kind=kind, known_option=known_option,
    ).action_class is ActionClass.GATE


# ---------------------------------------------------------------------------
# Plan / outcome
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GatePlan:
    """One deterministic gate pass: click option, then confirm.

    ``passable=False`` means a gate was detected but no safe control
    could pass it (only login/checkout options, a cookie banner with
    no accept/close, ...). That is a coverage fact, not a click plan:
    selectors are None and nothing may be clicked for it.
    """

    kind: str  # country | language | cookie | continue
    option_label: str | None = None
    option_selector: str | None = None
    option_tag: str = ""
    # For <select> options the snapshot cannot list choices, so the
    # executor tries these labels in order, then first enabled.
    option_candidates: tuple[str, ...] = ()
    confirm_label: str | None = None
    confirm_selector: str | None = None
    repro_step: str = ""
    passable: bool = True
    reason: str = ""
    signals: tuple[str, ...] = ()

    def repro_step_for(self, chosen_label: str) -> str:
        if self.kind == "country":
            return f"Chose country: {chosen_label}"
        if self.kind == "language":
            return f"Chose language: {chosen_label}"
        if self.kind == "cookie":
            return "Accepted cookies"
        return f"Passed entry gate: {chosen_label}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "option_label": self.option_label,
            "option_selector": self.option_selector,
            "confirm_label": self.confirm_label,
            "confirm_selector": self.confirm_selector,
            "repro_step": self.repro_step,
            "passable": self.passable,
            "reason": self.reason,
            "signals": list(self.signals),
        }


@dataclass
class GateOutcome:
    """Result of attempting to pass every gate on one loaded page."""

    detected: bool = False
    passed: bool = False
    plans: tuple[GatePlan, ...] = ()
    repro_steps: tuple[str, ...] = ()
    # "" when passed/undetected; "entry_gate" when detected unpassed.
    reason: str = ""
    actions: tuple[dict[str, Any], ...] = ()
    final_snapshot: PageSnapshot | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected": self.detected,
            "passed": self.passed,
            "reason": self.reason or None,
            "repro_steps": list(self.repro_steps),
            "plans": [p.to_dict() for p in self.plans],
            "actions": list(self.actions),
        }


# ---------------------------------------------------------------------------
# Detection + choice
# ---------------------------------------------------------------------------

def _find_confirm(
    elements: list[InteractiveElement], *, kind: str,
    exclude_selector: str | None,
) -> InteractiveElement | None:
    for el in elements:
        if el.selector == exclude_selector or not _is_clickable_option(el):
            continue
        if el.tag in ("input", "select", "textarea"):
            continue
        role = gate_label_role(_label(el))
        # A cookie "Accept all cookies" beside a country modal is a
        # second gate, not this gate's confirm — clicking it here
        # would pass both but lose the cookie repro step. Bare
        # موافق/أوافق is the Arabic country-confirm idiom, though.
        if role == "accept" and normalize_text(_label(el)) not in (
                "موافق", "اوافق"):
            continue
        if role in ("confirm", "accept") and _gate_safe(el, kind=kind):
            return el
    return None


def _country_language_plan(
    snapshot: PageSnapshot, elements: list[InteractiveElement],
    body_norm: str,
) -> GatePlan | None:
    country_prompt = _contains(body_norm, _COUNTRY_PROMPTS)
    language_prompt = _contains(body_norm, _LANGUAGE_PROMPTS)
    # Prompt may live only in a select's accessible label.
    selects = [el for el in elements
               if el.tag == "select" and _is_clickable_option(el)]
    country_select = next(
        (el for el in selects
         if _contains(normalize_text(_label(el)), _SELECT_LABEL_COUNTRY)),
        None)
    language_select = next(
        (el for el in selects
         if _contains(normalize_text(_label(el)), _SELECT_LABEL_LANGUAGE)),
        None)
    if country_select is not None:
        country_prompt = True
    if language_select is not None:
        language_prompt = True

    options: list[tuple[int, int, InteractiveElement, str]] = []
    for index, el in enumerate(elements):
        if el.tag == "select" or not _is_clickable_option(el):
            continue
        if gate_label_role(_label(el)) is not None:
            continue  # confirm/accept buttons are not options
        match = _option_match(el)
        if match is None:
            continue
        canonical, rank = match
        if not _gate_safe(el, kind="country", known_option=True):
            continue
        options.append((rank, index, el, canonical))

    visible_count = sum(1 for el in elements if el.visible)
    # Cluster-only detection (no prompt) needs a genuinely thin page:
    # a rich product grid with a footer Egypt/Saudi switcher has many
    # elements even when its text sample is short.
    thin = visible_count <= 40 and len(snapshot.body_text_sample.strip()) < 1500
    cluster = len({canonical for _r, _i, _el, canonical in options}) >= 2
    if not (country_prompt or language_prompt) and not (cluster and thin):
        return None  # e.g. footer country switcher on a rich page

    kind = "country" if country_prompt or not language_prompt else "language"
    signals = tuple(
        s for s, present in (
            ("country_prompt", country_prompt),
            ("language_prompt", language_prompt),
            ("option_cluster", cluster),
            ("thin_page", thin),
        ) if present)

    select = country_select if kind == "country" else language_select
    if select is None and (country_prompt or language_prompt):
        # Unlabelled select under a selector prompt is the selector.
        select = selects[0] if selects else None
    if not options and select is not None and _gate_safe(
            select, kind=kind, known_option=True):
        candidates = (
            _EGYPT_CANDIDATES + _ARABIC_CANDIDATES if kind == "country"
            else _ARABIC_CANDIDATES + _EGYPT_CANDIDATES)
        confirm = _find_confirm(elements, kind=kind,
                                exclude_selector=select.selector)
        plan = GatePlan(
            kind=kind,
            option_label=candidates[0],
            option_selector=select.selector,
            option_tag="select",
            option_candidates=candidates,
            confirm_label=_label(confirm) if confirm else None,
            confirm_selector=confirm.selector if confirm else None,
            signals=signals + ("select_dropdown",),
        )
        return GatePlan(**{**plan.__dict__,
                           "repro_step": plan.repro_step_for(candidates[0])})

    if not options:
        # Prompt with no safe option (only login/checkout links, or
        # options we cannot recognise): detected, honestly unpassable.
        if country_prompt or language_prompt:
            return GatePlan(
                kind=kind, passable=False, signals=signals,
                reason="entry gate prompt with no safe country/language option",
            )
        return None

    def _rank(item: tuple[int, int, InteractiveElement, str]) -> int:
        if kind == "language":
            return {1: 0, 0: 1}.get(item[0], 2)
        return item[0]

    options.sort(key=lambda item: (_rank(item), item[1]))
    _rank, _index, chosen, _canonical = options[0]
    label = _label(chosen)
    confirm = _find_confirm(elements, kind=kind,
                            exclude_selector=chosen.selector)
    plan = GatePlan(
        kind=kind,
        option_label=label,
        option_selector=chosen.selector,
        option_tag=chosen.tag,
        confirm_label=_label(confirm) if confirm else None,
        confirm_selector=confirm.selector if confirm else None,
        signals=signals,
    )
    return GatePlan(**{**plan.__dict__,
                       "repro_step": plan.repro_step_for(label)})


def _cookie_plan(
    snapshot: PageSnapshot, elements: list[InteractiveElement],
    body_norm: str,
) -> GatePlan | None:
    labels_norm = " ".join(normalize_text(_label(el)) for el in elements)
    cookie_context = _contains(body_norm, _COOKIE_PHRASES) or _contains(
        labels_norm, _COOKIE_PHRASES)
    banner_context = _contains(body_norm, _COOKIE_BANNER_PHRASES)
    thin_page = len([el for el in elements if el.visible]) <= 40
    accept: InteractiveElement | None = None
    close: InteractiveElement | None = None
    reject_or_manage = False
    # First pass: reject/manage siblings legitimise a bare Accept.
    for el in elements:
        if _contains(normalize_text(_label(el)), _COOKIE_REJECT_OR_MANAGE):
            reject_or_manage = True
    for el in elements:
        if not _is_clickable_option(el) or el.tag in ("input", "select"):
            continue
        label = _label(el)
        norm = normalize_text(label)
        role = gate_label_role(label)
        if (role == "accept" or norm == "ok") \
                and _gate_safe(el, kind="cookie", known_option=norm == "ok"):
            # "Accept cookies" is its own context. A bare
            # Accept/قبول/OK needs banner phrasing, a reject/manage
            # sibling, or a thin page — not a footer cookie mention
            # next to an unrelated Accept button on a rich page.
            if _contains(norm, _COOKIE_PHRASES) or banner_context \
                    or reject_or_manage or (cookie_context and thin_page):
                if accept is None:
                    accept = el
        if norm in ("close", "dismiss", "إغلاق", "اغلاق") \
                and _gate_safe(el, kind="cookie", known_option=True):
            if close is None:
                close = el
    if accept is not None:
        return GatePlan(
            kind="cookie",
            option_label=_label(accept),
            option_selector=accept.selector,
            option_tag=accept.tag,
            repro_step="Accepted cookies",
            signals=("cookie_accept",),
        )
    if cookie_context and close is not None and reject_or_manage:
        return GatePlan(
            kind="cookie",
            option_label=_label(close),
            option_selector=close.selector,
            option_tag=close.tag,
            repro_step="Dismissed cookie banner",
            signals=("cookie_close",),
        )
    if cookie_context and (reject_or_manage or thin_page):
        # A banner we cannot accept/dismiss. A mere "Cookie policy"
        # footer link on a rich page (no reject/manage, not thin)
        # never reaches here.
        return GatePlan(
            kind="cookie", passable=False, signals=("cookie_banner",),
            reason="cookie banner with no accept/close control",
        )
    return None


def _continue_plan(
    snapshot: PageSnapshot, elements: list[InteractiveElement],
    body_norm: str,
) -> GatePlan | None:
    if _contains(body_norm, _CHECKOUT_PAGE_PHRASES):
        return None
    prompt = _contains(body_norm, _CONTINUE_PROMPTS)
    visible = [el for el in elements if el.visible]
    thin = len(visible) <= 10 and len(snapshot.body_text_sample.strip()) < 800
    if not (prompt or thin):
        return None
    if snapshot.fields:
        return None  # a form page (login/search/checkout) is not a gate
    for el in elements:
        if not _is_clickable_option(el) or el.tag in ("input", "select"):
            continue
        if gate_label_role(_label(el)) == "confirm" \
                and _gate_safe(el, kind="continue"):
            label = _label(el)
            return GatePlan(
                kind="continue",
                option_label=label,
                option_selector=el.selector,
                option_tag=el.tag,
                repro_step=f"Passed entry gate: {label}",
                signals=tuple(s for s, present in (
                    ("continue_prompt", prompt), ("thin_page", thin))
                    if present),
            )
    if prompt:
        return GatePlan(
            kind="continue", passable=False, signals=("continue_prompt",),
            reason="continue/enter prompt with no safe continue control",
        )
    return None


def detect_gate(snapshot: PageSnapshot) -> GatePlan | None:
    """The entry gate on this snapshot, or None if there is none.

    Order: country/language (blocking selector) before cookie before
    continue. The executor loops, so a country modal followed by a
    cookie banner is passed as two plans in sequence.
    """
    body_norm = normalize_text(
        f"{snapshot.title}\n{snapshot.body_text_sample}")
    if _contains(body_norm, _NEVER_GATE_PHRASES):
        return None
    if any((f.type or "").lower() == "password" for f in snapshot.fields):
        return None  # credential page: never click around it as a gate
    elements = list(snapshot.elements)
    return (
        _country_language_plan(snapshot, elements, body_norm)
        or _cookie_plan(snapshot, elements, body_norm)
        or _continue_plan(snapshot, elements, body_norm)
    )


# ---------------------------------------------------------------------------
# Page fingerprint dedupe + persona cap (pure)
# ---------------------------------------------------------------------------

def snapshot_fingerprint(snapshot: PageSnapshot) -> str:
    """Content fingerprint ignoring the URL.

    The gate-flip failure mode is the same gate/store page served
    under /eg, /sa and / URLs: URL dedupe sees three pages, the audit
    sees one. Fingerprint = title + body text + visible element
    labels/selectors, normalised, so identical content dedupes while
    a genuinely different page does not.
    """
    parts = [
        normalize_text(snapshot.title),
        normalize_text(snapshot.body_text_sample)[:2000],
    ]
    parts.extend(
        f"{el.tag}:{normalize_text(_label(el))}"
        for el in snapshot.elements if el.visible)
    digest = hashlib.sha256("\n".join(parts).encode("utf-8", "ignore"))
    return digest.hexdigest()[:24]


def persona_work_capped(*, distinct_audited_pages: int,
                        gate_unpassed: bool) -> bool:
    """Cap adversarial personas when an unpassed gate left us with
    fewer than 2 distinct pages: they would only re-flip the gate
    page and burn budget. The static audit still runs."""
    return bool(gate_unpassed and distinct_audited_pages < 2)


def prepend_gate_steps(findings: list[Any], steps: tuple[str, ...]) -> list[Any]:
    """Findings behind a gate carry the gate pass as repro step 0.

    Idempotent: a finding that already starts with these steps (the
    persona wrapper and the orchestrator both call this) is returned
    unchanged.
    """
    if not steps:
        return findings
    out: list[Any] = []
    for finding in findings:
        existing = list(getattr(finding, "repro_steps", []) or [])
        if existing[:len(steps)] == list(steps):
            out.append(finding)
            continue
        merged = [*steps, *[s for s in existing if s not in steps]][:50]
        if hasattr(finding, "model_copy"):
            out.append(finding.model_copy(update={"repro_steps": merged}))
        else:
            finding.repro_steps = merged
            out.append(finding)
    return out
