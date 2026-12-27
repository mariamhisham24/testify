"""Authenticated scan login with the owner's saved test account.

Only ever called for a domain the owner verified, with credentials
decrypted in memory by the service layer. The flow:

1. Find the login page — the owner's saved login URL first, else a
   login/sign-in link on the root page, else common login paths.
2. Fill username/email + password and submit (the one form submit
   Safe Live otherwise forbids, on the owner's own verified site,
   with their own throwaway account).
3. Require honest multi-signal proof: a session-cookie/storage
   change, the login form gone, and a signed-in view that survives
   a fresh context while the same URL without the session is
   login-gated or visibly different (visible logout, an account
   control that only appears signed in, or authenticated-only
   content). A logout hidden inside a menu must not fail a real
   login; a wrong password must still fail.
4. Return the Playwright storage_state so every persona context —
   and every Verified 2/2 replay context — audits as the test
   account. The state lives only in memory for this scan.

Failure is honest, not fatal: the scan continues unauthenticated
and coverage reports ``login_failed`` (limited), because public
pages still deserve their audit and a wrong test password must not
burn the whole scan. Credentials never appear in logs, findings,
repro steps, or the returned result.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from app.engine.runner import BrowserLaunchError, PlaywrightNotInstalledError, sanitize_url
from app.engine.schemas import DESKTOP, Viewport

logger = logging.getLogger(__name__)

_LOGIN_PATHS = (
    "/login", "/signin", "/sign-in", "/auth/login",
    "/account/login", "/user/login",
)
_LOGIN_LINK_RE = re.compile(
    r"log\s?in|sign\s?in|تسجيل الدخول|دخول", re.IGNORECASE)
_LOGOUT_RE = re.compile(
    r"log\s?out|sign\s?out|تسجيل الخروج|خروج", re.IGNORECASE)
_LOGIN_BUTTON_RE = re.compile(
    r"^\s*(log\s?in|sign\s?in|submit|continue|دخول|تسجيل الدخول)\s*$",
    re.IGNORECASE)
_USERNAME_HINT_RE = re.compile(
    r"user|email|mail|phone|mobile|login|identifier|البريد|المستخدم|الهاتف",
    re.IGNORECASE)
_ACCOUNT_RE = re.compile(
    r"\b(my\s+)?(account|profile|dashboard|settings|orders|"
    r"my\s+page)\b|حسابي|الملف الشخصي|طلباتي|الإعدادات|لوحة التحكم",
    re.IGNORECASE)
_ACCOUNT_HREF_RE = re.compile(
    r"/(account|profile|dashboard|settings|my-account|orders)(/|$|\?)",
    re.IGNORECASE)
_LOGOUT_HREF_RE = re.compile(r"/(logout|log-out|signout|sign-out)(/|$|\?)",
                             re.IGNORECASE)
_LOGIN_HREF_RE = re.compile(
    r"/(login|log-in|signin|sign-in|auth/login)(/|$|\?)", re.IGNORECASE)
_LOGIN_ERROR_RE = re.compile(
    r"invalid (email|username|password|credentials)|incorrect password|"
    r"wrong password|login failed|بيانات غير صحيحة|كلمة المرور غير صحيحة",
    re.IGNORECASE)


@dataclass(frozen=True)
class TestAccountCredentials:
    """In-memory only. repr/str never carry the secret."""

    username: str = field(repr=False)
    password: str = field(repr=False)
    login_url: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LoginResult:
    ok: bool
    storage_state: dict[str, Any] | None = field(default=None, repr=False)
    landing_url: str | None = None  # sanitized
    reason: str | None = None  # login_form_not_found | login_rejected | login_error


async def _visible_password_field(page: Any) -> Any | None:
    fields = page.locator("input[type='password']")
    count = await fields.count()
    for i in range(count):
        candidate = fields.nth(i)
        try:
            if await candidate.is_visible():
                return candidate
        except Exception:
            continue
    return None


async def _username_field(page: Any) -> Any | None:
    """Best visible username/email field on the login form."""
    selectors = (
        "input[autocomplete='username']",
        "input[autocomplete='email']",
        "input[type='email']",
        "input[name*='user' i]",
        "input[name*='email' i]",
        "input[id*='user' i]",
        "input[id*='email' i]",
        "input[type='text']",
        "input[type='tel']",
        "input:not([type])",
    )
    for selector in selectors:
        fields = page.locator(selector)
        count = await fields.count()
        for i in range(count):
            candidate = fields.nth(i)
            try:
                if not await candidate.is_visible():
                    continue
                if selector in ("input[type='text']", "input:not([type])"):
                    hint = " ".join(
                        str(await candidate.get_attribute(attr) or "")
                        for attr in ("name", "id", "placeholder",
                                     "aria-label", "autocomplete")
                    )
                    if hint.strip() and not _USERNAME_HINT_RE.search(hint):
                        continue
                return candidate
            except Exception:
                continue
    return None


async def _submit_login(page: Any, password_field: Any) -> None:
    buttons = page.locator(
        "button[type='submit'], input[type='submit'], button, "
        "[role='button']"
    )
    count = await buttons.count()
    fallback = None
    for i in range(count):
        candidate = buttons.nth(i)
        try:
            if not await candidate.is_visible():
                continue
            label = ""
            try:
                label = (await candidate.inner_text(timeout=500)).strip()
            except Exception:
                label = str(
                    await candidate.get_attribute("value") or "").strip()
            if _LOGIN_BUTTON_RE.match(label):
                await candidate.click(timeout=5000)
                return
            if fallback is None and await candidate.get_attribute(
                    "type") == "submit":
                fallback = candidate
        except Exception:
            continue
    if fallback is not None:
        await fallback.click(timeout=5000)
        return
    await password_field.press("Enter")


_CHALLENGE = re.compile(
    r"\b(?:otp|captcha|2fa|mfa|two[- ](?:factor|step)|verification code|"
    r"one[- ]time (?:password|code)|verify your (?:identity|email)|"
    r"confirm your identity|verify you are human)\b|رمز التحقق|التحقق بخطوتين",
    re.IGNORECASE,
)


def _same_origin(url: str, root: str) -> bool:
    try:
        a, b = urlsplit(url), urlsplit(root)
        def origin(parts):
            return (parts.scheme, parts.hostname,
                    parts.port or (443 if parts.scheme == "https" else 80))
        return bool(a.hostname and not a.username and not a.password
                    and origin(a) == origin(b))
    except ValueError:
        return False


_CONTROLS_JS = """() => {
  const els = document.querySelectorAll(
    'a,button,[role="button"],[role="menuitem"]');
  const out = [];
  for (const el of els) {
    if (out.length >= 200) break;
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 ||
        style.visibility === 'hidden' || style.display === 'none') {
      continue;
    }
    out.push({
      text: (el.innerText || '').trim().slice(0, 120),
      aria: (el.getAttribute('aria-label') || '').slice(0, 120),
      title: (el.getAttribute('title') || '').slice(0, 120),
      href: (el.getAttribute('href') || '').slice(0, 300),
    });
  }
  return out;
}"""


def _meaningful_words(body: str) -> frozenset[str]:
    words = re.findall(r"[^\W\d_]{3,}", (body or "").lower(),
                       flags=re.UNICODE)
    return frozenset(words[:2000])


async def _page_signals(page: Any, root: str) -> dict[str, Any]:
    """Signed-in signals from one page view (no secrets, in-memory).

    Controls are read with their aria-label/title/href, so an
    account icon whose logout sits inside a hidden menu still
    counts as an account control. Body words are kept only as a
    set for the authenticated-vs-anonymous comparison.
    """
    signals: dict[str, Any] = {
        "same_origin": _same_origin(page.url, root),
        "path": urlsplit(page.url).path or "/",
        "password_form": False,
        "challenge": False,
        "login_error": False,
        "logout_control": False,
        "account_control": False,
        "login_link": False,
        "words": frozenset(),
    }
    if not signals["same_origin"]:
        return signals
    signals["password_form"] = (
        await _visible_password_field(page) is not None)
    try:
        body = await page.inner_text("body", timeout=2000)
    except Exception:
        body = ""
    signals["words"] = _meaningful_words(body)
    signals["challenge"] = bool(
        _CHALLENGE.search(signals["path"] + " " + body))
    signals["login_error"] = bool(_LOGIN_ERROR_RE.search(body))
    try:
        if await page.locator(
            'input[autocomplete="one-time-code"]:visible, '
            'iframe[src*="captcha" i]:visible'
        ).count():
            signals["challenge"] = True
    except Exception:
        pass
    controls: list[dict[str, Any]] = []
    try:
        raw = await page.evaluate(_CONTROLS_JS)
        if isinstance(raw, list):
            controls = [c for c in raw if isinstance(c, dict)]
    except Exception:
        controls = []
    if not controls:
        # Fallback: visible logout text only (older behaviour).
        try:
            signals["logout_control"] = await page.locator(
                'a:visible,button:visible,[role="button"]:visible,'
                '[role="menuitem"]:visible'
            ).filter(has_text=_LOGOUT_RE).count() > 0
        except Exception:
            pass
        return signals
    for control in controls:
        label = " ".join(
            str(control.get(k) or "")
            for k in ("text", "aria", "title"))
        href = str(control.get("href") or "")
        if _LOGOUT_RE.search(label) or _LOGOUT_HREF_RE.search(href):
            signals["logout_control"] = True
        if _ACCOUNT_RE.search(label) or _ACCOUNT_HREF_RE.search(href):
            signals["account_control"] = True
        if _LOGIN_LINK_RE.search(label) or _LOGIN_HREF_RE.search(href):
            signals["login_link"] = True
    return signals


async def _signed_in_view(page: Any, root: str) -> bool:
    """One view looks signed in (logout OR account control, login
    form gone, no challenge). Differential proof against an
    anonymous view is _proof_verdict's job."""
    signals = await _page_signals(page, root)
    return bool(
        signals["same_origin"]
        and not signals["password_form"]
        and not signals["challenge"]
        and not signals["login_error"]
        and (signals["logout_control"] or signals["account_control"])
    )


def _session_changed(before: dict[str, Any] | None,
                     after: dict[str, Any] | None) -> bool:
    """A cookie or web-storage entry was created/changed by login.

    Values are compared in memory only — never logged or stored.
    """
    def cookies(state: dict[str, Any] | None) -> set[tuple]:
        return {
            (c.get("name"), c.get("domain"), c.get("path"),
             c.get("value"))
            for c in (state or {}).get("cookies") or []
            if isinstance(c, dict)
        }

    def storage(state: dict[str, Any] | None) -> set[tuple]:
        items: set[tuple] = set()
        for origin in (state or {}).get("origins") or []:
            if not isinstance(origin, dict):
                continue
            for item in origin.get("localStorage") or []:
                if isinstance(item, dict):
                    items.add((origin.get("origin"), item.get("name"),
                               item.get("value")))
        return items

    return (cookies(after) - cookies(before)) != set() or \
        (storage(after) - storage(before)) != set()


def _login_gated(signals: dict[str, Any], status: int | None) -> bool:
    return bool(
        status in (401, 403)
        or signals.get("password_form")
        or signals.get("login_link")
        or _LOGIN_HREF_RE.search(str(signals.get("path") or ""))
    )


def _proof_verdict(
    authed: dict[str, Any],
    anon: dict[str, Any],
    *,
    session_changed: bool,
    authed_status: int | None = 200,
    anon_status: int | None = 200,
) -> bool:
    """Honest login proof from the authed/anon differential.

    Accepts when the session changed, the login form is gone, and
    at least one signed-in signal is present with the session and
    absent (or login-gated) without it. Rejects a still-visible
    login form, a challenge/OTP, a credential error, and a public
    page that looks the same with and without the session — so a
    wrong password still reports login_failed.
    """
    if not session_changed:
        return False
    if not authed.get("same_origin"):
        return False
    if authed_status is None or authed_status >= 400:
        return False
    if (authed.get("password_form") or authed.get("challenge")
            or authed.get("login_error")):
        return False
    anon_gated = _login_gated(anon, anon_status)
    # Anonymous visitors are forbidden here; with the session the
    # same URL serves content and no login form. That differential
    # is proof on its own (hidden-menu dashboards included).
    if anon_status in (401, 403):
        return True
    strong_control = (
        (authed.get("logout_control") and not anon.get("logout_control"))
        or (authed.get("account_control")
            and not anon.get("account_control"))
    )
    auth_only_words = (
        set(authed.get("words") or ()) - set(anon.get("words") or ()))
    if strong_control and (anon_gated or len(auth_only_words) >= 3):
        return True
    # Authenticated-only content: the anonymous view is gated by a
    # login form/link/redirect, the signed-in view is not on a
    # login path, shows no login link, and carries content the
    # anonymous view does not. Covers icon-only account menus
    # with no accessible label at all.
    if (
        anon_gated
        and not authed.get("login_link")
        and not _LOGIN_HREF_RE.search(str(authed.get("path") or ""))
        and len(auth_only_words) >= 4
    ):
        return True
    return False


async def _confirm_session(
    runner: Any, viewport: Viewport, root: str,
    url: str, state: dict[str, Any],
    *, session_changed: bool = True,
) -> bool:
    """Compare two isolated contexts. Never submit the password twice."""
    original = runner.storage_state
    views: dict[str, tuple[dict[str, Any], int | None]] = {}
    try:
        for name, snapshot in (("authed", state), ("anon", None)):
            runner.storage_state = snapshot
            handle = await runner.new_page(viewport, private=True)
            try:
                response = await handle.goto(url)
                await handle.page.wait_for_timeout(600)
                status = response.status if response is not None else None
                views[name] = (
                    await _page_signals(handle.page, root), status)
            finally:
                await handle.close()
    finally:
        runner.storage_state = original
    authed, authed_status = views["authed"]
    anon, anon_status = views["anon"]
    return _proof_verdict(
        authed, anon, session_changed=session_changed,
        authed_status=authed_status, anon_status=anon_status)


async def _login_candidates(
    runner: Any, root_url: str, credentials: TestAccountCredentials,
    viewport: Viewport,
) -> list[str]:
    if credentials.login_url:
        return [credentials.login_url]
    candidates: list[str] = []
    # A login link on the root page beats guessing paths.
    try:
        handle = await runner.new_page(viewport, private=True)
        try:
            await handle.goto(root_url)
            await handle.page.wait_for_timeout(400)
            links = handle.page.locator("a[href]")
            count = min(await links.count(), 200)
            root_host = (urlsplit(root_url).hostname or "").lower()
            for i in range(count):
                link = links.nth(i)
                try:
                    href = await link.get_attribute("href")
                    text = (await link.inner_text(timeout=300)).strip()
                except Exception:
                    continue
                if not href:
                    continue
                absolute = urljoin(root_url, href)
                if (urlsplit(absolute).hostname or "").lower() != root_host:
                    continue
                if _LOGIN_LINK_RE.search(text) or _LOGIN_LINK_RE.search(
                        urlsplit(absolute).path):
                    if absolute not in candidates:
                        candidates.append(absolute)
                    break
        finally:
            await handle.close()
    except (BrowserLaunchError, PlaywrightNotInstalledError):
        raise
    except Exception:
        logger.info("login link discovery failed; trying common paths")
    for path in _LOGIN_PATHS:
        url = urljoin(root_url, path)
        if url not in candidates:
            candidates.append(url)
    return candidates[:4]


async def perform_login(
    runner: Any,
    root_url: str,
    credentials: TestAccountCredentials,
    *,
    viewport: Viewport = DESKTOP,
) -> LoginResult:
    """Log in with the test account; return session state or a reason."""
    if urlsplit(root_url).scheme != "https" and not runner.root_target.is_local_demo:
        return LoginResult(ok=False, reason="login_rejected")
    try:
        candidates = await _login_candidates(
            runner, root_url, credentials, viewport)
    except (BrowserLaunchError, PlaywrightNotInstalledError):
        raise
    except Exception:
        return LoginResult(ok=False, reason="login_error")
    saw_form = False
    for candidate in candidates:
        if not _same_origin(candidate, root_url):
            continue
        handle = None
        try:
            handle = await runner.new_page(viewport, private=True)
            page = handle.page
            await handle.goto(candidate)
            await page.wait_for_timeout(500)
            if not _same_origin(page.url, root_url):
                continue
            password_field = await _visible_password_field(page)
            if password_field is None:
                continue
            saw_form = True
            username_field = await _username_field(page)
            if username_field is None:
                continue
            before_state = await page.context.storage_state()
            if not _same_origin(page.url, root_url):
                return LoginResult(ok=False, reason="login_rejected")
            await username_field.fill(credentials.username)
            if not _same_origin(page.url, root_url):
                return LoginResult(ok=False, reason="login_rejected")
            await password_field.fill(credentials.password)
            if not _same_origin(page.url, root_url):
                return LoginResult(ok=False, reason="login_rejected")
            await _submit_login(page, password_field)
            try:
                await page.wait_for_load_state(
                    "domcontentloaded", timeout=8000)
            except Exception:
                pass
            await page.wait_for_timeout(1200)
            login_url = str(getattr(page, "url", "") or candidate)
            state = await page.context.storage_state()
            session_changed = _session_changed(before_state, state)
            signals = await _page_signals(page, root_url)
            # Preliminary gate only: session changed and we are no
            # longer staring at a login form / challenge / error.
            # The differential proof in _confirm_session decides —
            # a hidden logout menu no longer fails a real login,
            # and a wrong password (form or error still shown, or
            # no authed/anon difference) still fails honestly.
            if (session_changed
                    and signals["same_origin"]
                    and not signals["password_form"]
                    and not signals["challenge"]
                    and not signals["login_error"]
                    and await _confirm_session(
                        runner, viewport, root_url,
                        sanitize_url(login_url), state,
                        session_changed=session_changed)):
                logger.info(
                    "test-account login succeeded for %s",
                    sanitize_url(root_url),
                )
                return LoginResult(
                    ok=True,
                    storage_state=state,
                    landing_url=sanitize_url(login_url),
                )
            logger.info(
                "test-account login rejected at %s",
                sanitize_url(candidate),
            )
            return LoginResult(ok=False, reason="login_rejected")
        except (BrowserLaunchError, PlaywrightNotInstalledError):
            raise
        except Exception as exc:
            logger.info(
                "test-account login attempt failed (%s)",
                type(exc).__name__,
            )
            if saw_form:
                return LoginResult(ok=False, reason="login_error")
            continue
        finally:
            if handle is not None:
                try:
                    await handle.close()
                except Exception:
                    pass
    return LoginResult(
        ok=False,
        reason="login_rejected" if saw_form else "login_form_not_found",
    )
