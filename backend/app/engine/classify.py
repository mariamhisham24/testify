"""Action classification for interactive controls (buttons, links, forms).

This is the sharpest safety edge in the engine: a persona may only click
what this module classifies, and the classification is mapped onto a
``ScanAction`` that ``ModePolicy.assert_action_allowed`` then gates.
The bias is hard toward *not* clicking:

- Payment language (EN/AR) maps to ``COMPLETE_REAL_PAYMENT``, which the
  policy forbids in every mode. Testify proves a checkout can be
  double-submitted; it never spends anyone's money.
- Delete / cancel-subscription / revoke language is destructive.
- Anything we cannot positively recognise — icon-only buttons, empty
  accessible names, ``href="#"`` / ``javascript:`` links, vague labels
  like "Click Here" — is ``AMBIGUOUS`` and maps to
  ``DESTRUCTIVE_ACTION``, i.e. default-deny. In Safe Live it is never
  clicked; in Full Chaos (verified domain / local demo only) the policy
  may allow it, because the owner opted into aggressive testing.

Classification is pure and deterministic (no LLM): same DOM in, same
decision out, unit-testable, and auditable after the fact.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from app.engine.guardrails import ScanAction


class ActionClass(str, Enum):
    PAYMENT = "payment"
    CHECKOUT = "checkout"
    DESTRUCTIVE = "destructive"
    SUBMIT = "submit"
    NAVIGATION = "navigation"
    SAFE = "safe"
    AMBIGUOUS = "ambiguous"
    # Entry-gate choice (country/language/cookie/continue) selected by
    # app.engine.gates inside a detected gate. Distinct from SUBMIT so
    # Safe Live may pass a gate whose confirm button happens to be a
    # form submit, while personas using classify_control still never
    # click "Continue"/"Egypt" as generic controls. Only
    # classify_gate_control may produce this class.
    GATE = "gate"


_SCAN_ACTION = {
    ActionClass.PAYMENT: ScanAction.COMPLETE_REAL_PAYMENT,
    ActionClass.CHECKOUT: ScanAction.CHECKOUT_CLICK,
    ActionClass.DESTRUCTIVE: ScanAction.DESTRUCTIVE_ACTION,
    ActionClass.SUBMIT: ScanAction.SUBMIT_FORM,
    ActionClass.GATE: ScanAction.CLICK_CTA,
    ActionClass.NAVIGATION: ScanAction.CLICK_NAVIGATION,
    ActionClass.SAFE: ScanAction.CLICK_CTA,
    # Default-deny: unknown controls are treated as destructive so the
    # mode policy, not optimism, decides whether they may be touched.
    ActionClass.AMBIGUOUS: ScanAction.DESTRUCTIVE_ACTION,
}


@dataclass(frozen=True)
class Classification:
    action_class: ActionClass
    reasons: tuple[str, ...] = ()

    @property
    def scan_action(self) -> ScanAction:
        return _SCAN_ACTION[self.action_class]

    @property
    def is_destructive_like(self) -> bool:
        return self.action_class in (
            ActionClass.PAYMENT,
            ActionClass.DESTRUCTIVE,
            ActionClass.AMBIGUOUS,
        )


# ---------------------------------------------------------------------------
# Text normalisation (EN + AR)
# ---------------------------------------------------------------------------

_ARABIC_FOLD = str.maketrans(
    {
        "إ": "ا",
        "أ": "ا",
        "آ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ؤ": "و",
        "ئ": "ي",
        "ـ": "",  # tatweel
    }
)
_DIACRITICS = re.compile(r"[ً-ٰٟ]")


def normalize_text(value: str | None) -> str:
    """Lower-case, fold Arabic letter variants, drop punctuation/emoji."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", value).translate(_ARABIC_FOLD)
    text = _DIACRITICS.sub("", text).lower()
    text = re.sub(r"[^\w؀-ۿ]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


# Keyword sets are matched against the normalised label as whole phrases.
# Arabic entries are written pre-folded (ة->ه, إ->ا, ى->ي).
_PAYMENT = (
    "pay now", "pay", "payment", "complete payment", "confirm payment",
    "pay with", "card payment", "ادفع", "ادفع الان", "الدفع", "دفع",
    "اتمام الدفع", "تاكيد الدفع", "ادفع بالبطاقه",
)
_CHECKOUT = (
    "checkout", "check out", "proceed to checkout", "place order",
    "place your order", "complete order", "confirm order", "buy now",
    "order now", "اتمام الشراء", "اكمال الشراء", "تاكيد الطلب",
    "اطلب الان", "اشتري الان", "انهاء الطلب", "متابعه الشراء",
)
_DESTRUCTIVE = (
    "delete", "remove", "destroy", "cancel subscription",
    "cancel order", "cancel account", "close account", "revoke",
    "deactivate", "unsubscribe", "erase", "wipe", "terminate",
    "حذف", "احذف", "ازاله", "الغاء الاشتراك", "الغاء الطلب",
    "الغاء الحساب", "مسح", "امسح", "تعطيل الحساب",
)
_SUBMIT = (
    "submit", "send", "save", "confirm", "apply",
    "register", "sign up", "create account", "log in",
    "login", "sign in", "subscribe", "book now", "reserve",
    "ارسال", "ارسل", "حفظ", "احفظ", "تاكيد", "تطبيق", "طبق",
    "تسجيل", "انشاء حساب", "تسجيل الدخول", "اشترك", "احجز",
)
# Benign, idempotent "apply" actions: applying a coupon/promo/filter
# reprices or re-lists what is already on screen; it does not place an
# order or mutate account state. Classified SAFE so the dead-control
# probe may click them in Safe Live — unless they submit a POST form,
# in which case they stay SUBMIT (see classify_control).
_BENIGN_APPLY = (
    "apply coupon", "apply promo", "apply code", "apply discount",
    "apply voucher", "apply filter", "apply filters",
    "use coupon", "redeem coupon",
    "تطبيق الكوبون", "استخدم الكوبون", "تطبيق كود الخصم",
    "تطبيق الخصم", "تطبيق الفلاتر", "تطبيق التصفية",
)
# Idempotent / read-only interactions. Search is a GET in every sane
# implementation and the flaky-network persona needs it; language and
# disclosure toggles mutate only local UI state.
_SAFE = (
    "search", "بحث", "ابحث", "add to cart", "اضف الي السله",
    "اضافه الي السله", "show more", "load more", "view more",
    "view details", "details", "learn more", "read more", "expand",
    "collapse", "open menu", "close menu", "close", "dismiss",
    "عرض المزيد", "التفاصيل", "اغلاق", "العربيه", "english",
    "العربية", "filter", "sort", "تصفيه", "ترتيب", "next", "previous",
    "back", "التالي", "السابق", "رجوع",
)
_VAGUE = frozenset(
    {"click here", "here", "go", "ok", "اضغط هنا", "انقر هنا", "هنا"}
)

_HREF_SIGNALS = (
    (ActionClass.PAYMENT, ("/pay", "/payment", "payment", "billing/pay")),
    (ActionClass.CHECKOUT, ("/checkout", "checkout", "/order/confirm")),
    (ActionClass.DESTRUCTIVE, ("/delete", "/remove", "/cancel", "/revoke")),
)


def _contains_phrase(label: str, phrases: tuple[str, ...]) -> str | None:
    padded = f" {label} "
    for phrase in phrases:
        if f" {normalize_text(phrase)} " in padded:
            return phrase
    return None


def classify_control(
    *,
    text: str | None = None,
    aria_label: str | None = None,
    title: str | None = None,
    href: str | None = None,
    type_attr: str | None = None,
    tag: str | None = None,
    role: str | None = None,
    form_action: str | None = None,
    form_method: str | None = None,
) -> Classification:
    """Classify one interactive element. Default-deny on ambiguity.

    Precedence is safety-first: payment > destructive > checkout >
    submit > safe > navigation > ambiguous. A "Delete" link to a real
    URL is destructive, not navigation; a "Pay" submit button is
    payment, not submit.
    """
    label = normalize_text(aria_label or text or title)
    reasons: list[str] = []

    for action_class, phrases in (
        (ActionClass.PAYMENT, _PAYMENT),
        (ActionClass.DESTRUCTIVE, _DESTRUCTIVE),
        (ActionClass.CHECKOUT, _CHECKOUT),
    ):
        hit = _contains_phrase(label, phrases)
        if hit:
            return Classification(action_class, (f"label matches {hit!r}",))

    # URL path signals (href / form action) outrank a benign label:
    # "Continue" posting to /checkout/confirm is a checkout action.
    for url in (href, form_action):
        if not url:
            continue
        path = urlsplit(url).path.lower()
        for action_class, needles in _HREF_SIGNALS:
            if any(needle in path for needle in needles):
                return Classification(
                    action_class, (f"url path {path!r} signals {action_class.value}",)
                )

    type_norm = (type_attr or "").strip().lower()
    method_norm = (form_method or "").strip().lower()

    # Benign apply (coupon/promo/filter) is a read/reprice action, not
    # a submission — but only outside a POST form. Payment/destructive/
    # checkout language above already outranked it.
    hit = _contains_phrase(label, _BENIGN_APPLY)
    if hit and method_norm != "post":
        return Classification(
            ActionClass.SAFE, (f"benign apply label matches {hit!r}",))

    hit = _contains_phrase(label, _SUBMIT)
    if hit:
        return Classification(ActionClass.SUBMIT, (f"label matches {hit!r}",))

    # Explicitly idempotent labels (Search, language toggle, disclosure)
    # stay safe even as a GET form's submit button. A POST form is a
    # state mutation whatever the label says, so it stays submit.
    hit = _contains_phrase(label, _SAFE)
    if hit and method_norm != "post":
        return Classification(ActionClass.SAFE, (f"label matches {hit!r}",))

    if type_norm == "submit" or (tag == "button" and type_norm in ("", "submit")
                                  and form_action is not None):
        return Classification(ActionClass.SUBMIT, ("submit-type control in a form",))
    if method_norm == "post" and form_action is not None \
            and type_norm in ("submit", ""):
        return Classification(ActionClass.SUBMIT, ("control submits a POST form",))

    if hit:
        return Classification(ActionClass.SAFE, (f"label matches {hit!r}",))

    # Real navigation: an anchor (or link role) to an http(s)/relative URL
    # with a meaningful label and no danger signals above.
    if href:
        href_norm = href.strip().lower()
        if href_norm.startswith(("javascript:", "data:", "vbscript:")):
            return Classification(
                ActionClass.AMBIGUOUS, ("script href; effect unknowable",)
            )
        if href_norm in ("#", "#!", ""):
            return Classification(
                ActionClass.AMBIGUOUS, ("placeholder href; effect unknowable",)
            )
        if label and label not in _VAGUE:
            return Classification(ActionClass.NAVIGATION, ("labelled link to a URL",))
        if href_norm.startswith(("/", "http://", "https://")) and label:
            return Classification(ActionClass.NAVIGATION, ("link to a URL",))
        return Classification(
            ActionClass.AMBIGUOUS, ("unlabelled or vaguely labelled link",)
        )

    if label in _VAGUE:
        return Classification(
            ActionClass.AMBIGUOUS, (f"vague label {label!r}; destination unknown",)
        )
    if not label:
        return Classification(
            ActionClass.AMBIGUOUS, ("no accessible name; effect unknowable",)
        )
    reasons.append(f"unrecognised label {label!r}; default-deny")
    return Classification(ActionClass.AMBIGUOUS, tuple(reasons))


def classify_form(
    *,
    action: str | None = None,
    method: str | None = None,
    submit_text: str | None = None,
) -> Classification:
    """Classify submitting a whole form (used by the input fuzzer)."""
    base = classify_control(
        text=submit_text, form_action=action, form_method=method,
        type_attr="submit", tag="button",
    )
    if base.action_class in (
        ActionClass.PAYMENT, ActionClass.CHECKOUT, ActionClass.DESTRUCTIVE,
    ):
        return base
    if (method or "get").strip().lower() == "post":
        return Classification(ActionClass.SUBMIT, ("POST form submission",))
    if base.action_class is ActionClass.SAFE:
        return base
    # A GET form with an unrecognised submit label is still a submission
    # of user-typed data; treat as submit, not navigation.
    return Classification(ActionClass.SUBMIT, ("form submission",))


# ---------------------------------------------------------------------------
# Entry-gate classification (country / language / cookie / continue)
# ---------------------------------------------------------------------------
# A gate confirm is often literally a submit button ("Continue" posting
# the chosen country), so classify_control rightly calls it SUBMIT and
# Safe Live would refuse it — the scanner then flips between the gate
# page and itself forever. classify_gate_control is the narrow
# exception: it is only consulted by app.engine.gates for a control it
# selected *inside a detected entry gate*, and it still refuses
# payment / checkout / destructive / login / register / subscribe
# language and dangerous URLs. Everything it approves is GATE
# (-> CLICK_CTA, allowed in Safe Live); personas never see this class
# because they classify with classify_control.

_GATE_CONFIRM = (
    "continue", "confirm", "enter", "enter site", "enter the site",
    "enter store", "enter shop", "proceed", "go to site",
    "start shopping", "shop now", "done", "ok", "got it",
    "متابعة", "تأكيد", "دخول", "ادخل", "ادخل الموقع", "استمرار",
    "موافق", "تم", "حسناً", "ابدأ التسوق", "تسوق الآن", "فهمت",
)
_GATE_ACCEPT = (
    "accept", "accept all", "accept cookies", "allow all",
    "allow cookies", "i agree", "agree", "قبول", "قبول الكل",
    "قبول ملفات تعريف الارتباط", "أوافق", "موافق", "السماح",
    "السماح بالكل", "got it", "فهمت",
)
# Labels a gate click must never carry, whatever the gate kind.
_GATE_REFUSED = (
    "log in", "login", "sign in", "sign up", "register",
    "create account", "subscribe", "book now", "reserve", "send",
    "submit", "save", "apply", "password", "forgot password",
    "تسجيل الدخول", "دخول الحساب", "إنشاء حساب", "تسجيل", "اشترك",
    "احجز", "ارسال", "أرسل", "حفظ", "كلمة المرور", "نسيت كلمة المرور",
    "email", "phone", "البريد", "الهاتف",
)
_GATE_REFUSED_PATH = re.compile(
    r"/(?:log-?in|sign-?in|sign-?up|register|checkout|payment|pay|"
    r"delete|remove|cancel|account)(?:/|$)",
    re.IGNORECASE,
)


def gate_label_role(label: str | None) -> str | None:
    """``"accept"`` / ``"confirm"`` if the label is gate vocabulary.

    Exact-or-contained phrase match on the normalised label, so
    "Continue" and "Continue to the store" qualify but a random
    sentence merely mentioning continuing in passing is still only
    ever consulted inside a detected gate. Refused language
    ("Continue to checkout", "Enter your email") wins over the
    confirm vocabulary.
    """
    norm = normalize_text(label)
    if not norm:
        return None
    if _contains_phrase(norm, _GATE_REFUSED):
        return None
    if _contains_phrase(norm, _PAYMENT + _CHECKOUT + _DESTRUCTIVE):
        return None
    if _contains_phrase(norm, _GATE_ACCEPT):
        return "accept"
    if _contains_phrase(norm, _GATE_CONFIRM):
        return "confirm"
    return None


def classify_gate_control(
    *,
    text: str | None = None,
    aria_label: str | None = None,
    title: str | None = None,
    href: str | None = None,
    type_attr: str | None = None,
    tag: str | None = None,
    role: str | None = None,
    form_action: str | None = None,
    form_method: str | None = None,
    gate_kind: str = "",
    known_option: bool = False,
) -> Classification:
    """Classify a control already selected inside an entry gate.

    ``known_option`` is set by gates.py when the label matched its
    country/language vocabulary; that is what lets a placeholder-href
    country link (``<a href="#" onclick=...>مصر</a>``) or a
    submit-type country button be GATE instead of AMBIGUOUS/SUBMIT.
    Dangerous language/URLs refuse in every case.
    """
    label = normalize_text(aria_label or text or title)
    base = classify_control(
        text=text, aria_label=aria_label, title=title, href=href,
        type_attr=type_attr, tag=tag, role=role,
        form_action=form_action, form_method=form_method,
    )
    if base.action_class in (
        ActionClass.PAYMENT, ActionClass.CHECKOUT, ActionClass.DESTRUCTIVE,
    ):
        return base
    for url in (href, form_action):
        if not url:
            continue
        if url.strip().lower().startswith(("javascript:", "data:", "vbscript:")):
            return Classification(
                ActionClass.AMBIGUOUS,
                ("gate refusal: script href; effect unknowable",))
        if _GATE_REFUSED_PATH.search(urlsplit(url).path):
            return Classification(
                ActionClass.SUBMIT,
                (f"gate refusal: url path {urlsplit(url).path!r} is not a gate",))
    if label and _contains_phrase(label, _GATE_REFUSED):
        return Classification(
            ActionClass.SUBMIT,
            (f"gate refusal: label {label!r} is login/register/submit language",))
    if not label and not known_option:
        return Classification(
            ActionClass.AMBIGUOUS, ("gate refusal: no accessible name",))
    if gate_label_role(label) is not None or known_option:
        return Classification(
            ActionClass.GATE,
            (f"entry-gate {gate_kind or 'choice'} control {label!r}",))
    if gate_kind in ("country", "language", "cookie", "continue") and label:
        # An option label gates.py selected by position (first enabled
        # option) that is neither dangerous nor submit language: the
        # gate context is the positive recognition.
        if base.action_class is ActionClass.SUBMIT and not known_option:
            return Classification(
                ActionClass.SUBMIT,
                (f"gate refusal: unrecognised submit control {label!r}",))
        return Classification(
            ActionClass.GATE,
            (f"entry-gate {gate_kind} option {label!r}",))
    return base
