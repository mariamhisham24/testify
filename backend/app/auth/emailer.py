"""Account email: confirmation + password reset, Brevo first.

Sender selection is environment-only (see app.config):

- ``auto`` / ``brevo`` (default) — Brevo transactional email API
  when BREVO_API_KEY and a verified EMAIL_FROM sender are set.
  With no key/sender configured it falls back to the captured
  outbox below, so local proof works before Brevo is set up and
  nothing is claimed delivered.
- ``outbox``  — capture each message as a JSON file under
  EMAIL_OUTBOX_DIR. Local development / test proof only.
- ``console`` — print recipient + subject only (never the link).
- ``smtp``    — generic SMTP relay from SMTP_* env settings.

The Brevo API key travels only in the ``api-key`` request header.
Links, tokens and keys are never logged. Message copy is short,
plain, and bilingual (English first, Arabic second) in one email.
"""

import html as html_module
import json
import re
import smtplib
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx

from app.config import settings

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"


def sender_identity() -> tuple[str, str]:
    """(sender email, display name) from EMAIL_FROM / EMAIL_FROM_NAME.

    Accepts a plain address (the documented form) and tolerates a
    legacy ``Name <address>`` value.
    """
    raw = (settings.EMAIL_FROM or "").strip()
    match = re.match(r"^(.*?)<([^<>\s]+@[^<>\s]+)>$", raw)
    if match:
        parsed_name, email = match.group(1).strip().strip('"'), match.group(2)
        configured_name = (settings.EMAIL_FROM_NAME or "").strip()
        name = configured_name if configured_name and configured_name != "Testify" else (parsed_name or configured_name or "Testify")
        return email, name
    return raw, (settings.EMAIL_FROM_NAME or "Testify").strip() or "Testify"


def _formatted_sender() -> str:
    email, name = sender_identity()
    return f"{name} <{email}>" if email else name


def brevo_configured() -> bool:
    email, _name = sender_identity()
    return bool((settings.BREVO_API_KEY or "").strip() and "@" in email)


def active_email_backend() -> str:
    """Backend that will actually be used for the next message."""
    requested = settings.EMAIL_BACKEND.strip().lower()
    if requested in {"auto", "brevo"}:
        return "brevo" if brevo_configured() else "outbox"
    return requested


def _frontend_base() -> str:
    return settings.FRONTEND_URL.rstrip("/")


def confirmation_link(raw_token: str) -> str:
    # Quote even though token_urlsafe output needs no encoding: the
    # link must round-trip whatever charset a future token uses.
    return f"{_frontend_base()}/confirm-email?token={quote(raw_token, safe='')}"


def reset_link(raw_token: str) -> str:
    return f"{_frontend_base()}/reset-password?token={quote(raw_token, safe='')}"


def _html_email(link: str, en_intro: str, en_button: str, en_note: str,
                ar_intro: str, ar_button: str, ar_note: str) -> str:
    """HTML part with a real anchor. Plain-text-only mail relies on
    the receiving client linkifying the raw URL, and that truncated
    the confirmation link at '?' in Gmail (2026-12-25: the click
    reached /confirm-email with an empty query, so no token ever
    reached the API). An explicit href is not linkified, rewritten
    or truncated that way."""
    href = html_module.escape(link, quote=True)
    return (
        "<div style=\"font-family:Arial,sans-serif;font-size:15px;"
        "line-height:1.6;color:#111\">"
        f"<p>{html_module.escape(en_intro)}</p>"
        f"<p><a href=\"{href}\" style=\"display:inline-block;"
        "padding:10px 18px;background:#111;color:#fff;"
        "text-decoration:none;border-radius:8px\">"
        f"{html_module.escape(en_button)}</a></p>"
        f"<p>{html_module.escape(en_note)}</p>"
        f"<p style=\"font-size:13px;color:#555\">Or open this link: "
        f"<a href=\"{href}\">{href}</a></p>"
        "<hr style=\"border:none;border-top:1px solid #ddd\">"
        f"<p dir=\"rtl\" style=\"text-align:right\">"
        f"{html_module.escape(ar_intro)}</p>"
        f"<p dir=\"rtl\" style=\"text-align:right\">"
        f"<a href=\"{href}\" style=\"display:inline-block;"
        "padding:10px 18px;background:#111;color:#fff;"
        "text-decoration:none;border-radius:8px\">"
        f"{html_module.escape(ar_button)}</a></p>"
        f"<p dir=\"rtl\" style=\"text-align:right\">"
        f"{html_module.escape(ar_note)}</p>"
        "</div>"
    )


def build_confirmation_email_html(raw_token: str) -> str:
    hours = settings.CONFIRM_TOKEN_TTL_HOURS
    return _html_email(
        confirmation_link(raw_token),
        "Welcome to Testify. Confirm your email to activate your "
        "account and start your 4 free scans:",
        "Confirm my email",
        f"This link works once and expires in {hours} hours. "
        "If you did not create this account, ignore this email.",
        "أهلًا بيك في Testify. أكّد بريدك الإلكتروني عشان تفعّل "
        "حسابك وتبدأ فحوصاتك المجانية الأربعة:",
        "أكّد بريدي الإلكتروني",
        f"الرابط ده بيشتغل مرة واحدة وينتهي خلال {hours} ساعة. "
        "لو ما عملتش الحساب ده، تجاهل الرسالة دي.",
    )


def build_reset_email_html(raw_token: str) -> str:
    minutes = settings.RESET_TOKEN_TTL_MINUTES
    return _html_email(
        reset_link(raw_token),
        "We received a request to reset your Testify password. "
        "Choose a new password here:",
        "Reset my password",
        f"This link works once and expires in {minutes} minutes. "
        "If you did not ask for this, ignore this email — your "
        "password stays the same.",
        "وصلنا طلب لإعادة تعيين كلمة مرور حسابك في Testify. "
        "اختار كلمة مرور جديدة من هنا:",
        "إعادة تعيين كلمة المرور",
        f"الرابط ده بيشتغل مرة واحدة وينتهي خلال {minutes} دقيقة. "
        "لو ما طلبتش ده، تجاهل الرسالة وكلمة مرورك هتفضل زي ما هي.",
    )


def build_confirmation_email(raw_token: str) -> tuple[str, str]:
    hours = settings.CONFIRM_TOKEN_TTL_HOURS
    subject = "Confirm your Testify account / أكّد حسابك في Testify"
    body = (
        "Welcome to Testify.\n"
        "Confirm your email to activate your account and start your "
        "4 free scans:\n"
        f"{confirmation_link(raw_token)}\n"
        f"This link works once and expires in {hours} hours. "
        "If you did not create this account, ignore this email.\n"
        "\n"
        "أهلًا بيك في Testify.\n"
        "أكّد بريدك الإلكتروني عشان تفعّل حسابك وتبدأ فحوصاتك "
        "المجانية الأربعة:\n"
        f"{confirmation_link(raw_token)}\n"
        f"الرابط ده بيشتغل مرة واحدة وينتهي خلال {hours} ساعة. "
        "لو ما عملتش الحساب ده، تجاهل الرسالة دي.\n"
    )
    return subject, body


def build_reset_email(raw_token: str) -> tuple[str, str]:
    minutes = settings.RESET_TOKEN_TTL_MINUTES
    subject = "Reset your Testify password / إعادة تعيين كلمة مرور Testify"
    body = (
        "We received a request to reset your Testify password.\n"
        "Choose a new password here:\n"
        f"{reset_link(raw_token)}\n"
        f"This link works once and expires in {minutes} minutes. "
        "If you did not ask for this, ignore this email — your "
        "password stays the same.\n"
        "\n"
        "وصلنا طلب لإعادة تعيين كلمة مرور حسابك في Testify.\n"
        "اختار كلمة مرور جديدة من هنا:\n"
        f"{reset_link(raw_token)}\n"
        f"الرابط ده بيشتغل مرة واحدة وينتهي خلال {minutes} دقيقة. "
        "لو ما طلبتش ده، تجاهل الرسالة وكلمة مرورك هتفضل زي ما هي.\n"
    )
    return subject, body


def _send_outbox(to: str, subject: str, body: str,
                 html_body: str | None = None) -> str:
    outbox = Path(settings.EMAIL_OUTBOX_DIR)
    outbox.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    path = outbox / f"{stamp}-{uuid4().hex[:12]}.json"
    path.write_text(
        json.dumps(
            {
                "to": to,
                "from": _formatted_sender(),
                "subject": subject,
                "body": body,
                "html_body": html_body,
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "backend": "outbox",
                "delivered": False,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return "outbox"


def _send_brevo(to: str, subject: str, body: str,
                html_body: str | None = None) -> str:
    email, name = sender_identity()
    payload = {
        "sender": {"email": email, "name": name},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": body,
    }
    if html_body:
        # Real anchor href: plain-text linkification in the receiving
        # client truncated the confirm link at '?' (see _html_email).
        payload["htmlContent"] = html_body
    response = httpx.post(
        BREVO_SEND_URL,
        headers={
            "accept": "application/json",
            "api-key": settings.BREVO_API_KEY.strip(),
            "content-type": "application/json",
        },
        json=payload,
        timeout=20,
    )
    if response.status_code >= 400:
        # Status only: never echo headers, key, link or recipient
        # into logs through an exception message.
        raise RuntimeError(f"Brevo send failed with HTTP {response.status_code}")
    return "brevo"


def send_email(to: str, subject: str, body: str,
               html_body: str | None = None) -> str:
    """Send one plain-text email via the selected backend.

    Returns the backend actually used ("brevo", "outbox", "smtp" or
    "console"). Raises on provider failure; callers in the auth
    router swallow failures so responses never reveal whether an
    account exists.
    """
    requested = settings.EMAIL_BACKEND.strip().lower()
    backend = active_email_backend()
    if backend == "outbox":
        if requested in {"auto", "brevo"}:
            print(
                "[email] Brevo not configured; captured to outbox, not delivered",
                file=sys.stderr,
            )
        return _send_outbox(to, subject, body, html_body)
    if backend == "brevo":
        return _send_brevo(to, subject, body, html_body)
    if backend == "console":
        print(f"[email:console] to={to} subject={subject!r}", file=sys.stderr)
        return "console"
    if backend == "smtp":
        message = EmailMessage()
        message["From"] = _formatted_sender()
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        if html_body:
            message.add_alternative(html_body, subtype="html")
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as smtp:
            if settings.SMTP_USE_TLS:
                smtp.starttls()
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            smtp.send_message(message)
        return "smtp"
    raise RuntimeError(f"Unknown EMAIL_BACKEND: {backend!r}")
