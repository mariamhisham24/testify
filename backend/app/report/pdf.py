"""Professional PDF report (ReportLab Platypus, deterministic).

Design (2026-12-26 redesign, replacing the first
layout): an editorial print report in the product's own palette —
paper ``#FAFAF8``, ink ``#16181D``, lime ``#B9F637`` as a fill
accent, ``#3F6212`` for lime-as-text (frontend globals.css) — with
the original logo, a plain-language verdict as the headline,
score cards readable at a glance, a ranked fix-first list, and
findings grouped by user impact with proof-of-concept evidence.
No gradients, no glass, no bubbly cards: rules, whitespace and
type hierarchy do the work.

The same design system renders right-to-left for Arabic
(``report["lang"] == "ar"``): mirrored tables and bars,
right-aligned type, fully localized chrome and finding titles
(see ``app/report/i18n.py``). Evidence/repro steps stay verbatim
and are labelled as recorded in English.

Fonts are discovered locally (Liberation Sans / Noto Sans /
DejaVu, then Windows Arial) with Helvetica fallback; nothing is
fetched at runtime. Arabic runs are shaped (arabic-reshaper +
python-bidi) when those packages are present, with a pure-Python
fallback shaper so Arabic never silently renders reversed or
disconnected. Arabic-dominant strings get full bidi reordering so
embedded Latin labels/numbers land in the right segment order.
Shaped text uses Arabic presentation forms, so Arabic runs are
wrapped in a font whose cmap actually covers them (checked, not
assumed from the name).
"""

from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import Any

from app.engine.coverage import reason_plain
from app.report import i18n
from app.report.annotate import SEVERITY_COLORS, annotate_finding

# Product palette (frontend globals.css, light theme).
PAPER = "#FAFAF8"
SURFACE = "#FFFFFF"
RAISED = "#F2F3EF"
INK = "#16181D"
MUTED = "#4B5563"
FAINT = "#646C7A"
BORDER = "#E2E5DC"
BORDER_STRONG = "#C6CCBD"
LIME = "#B9F637"
LIME_TEXT = "#3F6212"
LIME_INK = "#1A2405"
PASS = "#15803D"
WARN = "#B45309"
FAIL = "#DC2626"

# Back-compat aliases (older imports/tests referenced these).
NAVY = (10 / 255, 11 / 255, 14 / 255)
SURFACE_RGB = (18 / 255, 20 / 255, 26 / 255)

_FONT_SEARCH = (
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
     "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    (r"C:\Windows\Fonts\arial.ttf",
     r"C:\Windows\Fonts\arialbd.ttf",
     r"C:\Windows\Fonts\consola.ttf"),
)
_ARABIC_RE = re.compile(
    r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]+"
    r"(?:\s+[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]+)*")
_LATIN_RE = re.compile(r"[A-Za-z]")
# Fonts that actually carry Arabic presentation forms (checked
# against the cmap at registration, not assumed from the name).
_ARABIC_FONT_CANDIDATES = (
    ("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
     "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
     "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoKufiArabic-Regular.ttf",
     "/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf"),
    (r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\tahomabd.ttf"),
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
)
_fonts_registered: dict[str, str | None] | None = None


def _covers(path: str, codepoints: tuple[int, ...]) -> bool:
    try:
        from reportlab.pdfbase.ttfonts import TTFont

        face = TTFont("TestifyFontProbe", path).face
        glyphs = getattr(face, "charToGlyph", {}) or {}
        return all(cp in glyphs for cp in codepoints)
    except Exception:
        return False


def _covers_arabic_presentation_forms(path: str) -> bool:
    """True iff the TTF cmap has shaped-Arabic glyphs (e.g. U+FE8D
    final alef). Consolas has none; DejaVu/Arial/Tahoma do — check,
    never assume from the font name."""
    return _covers(path, (0xFE8D, 0x0627))


def _register_fonts() -> dict[str, str | None]:
    """Register a Unicode TTF family if found; else Helvetica.

    Returns {regular, bold, mono, arabic, arabic_bold} font names
    usable in styles; ``arabic`` is None when no local font covers
    shaped Arabic (runs then render in the body font, as before).
    """
    global _fonts_registered
    if _fonts_registered is not None:
        return _fonts_registered
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    env_font = os.environ.get("TESTIFY_REPORT_FONT")
    candidates = []
    if env_font:
        candidates.append((env_font, env_font, env_font))
    candidates.extend(_FONT_SEARCH)
    for regular, bold, mono in candidates:
        if Path(regular).exists():
            try:
                pdfmetrics.registerFont(TTFont("TestifySans", regular))
                pdfmetrics.registerFont(
                    TTFont("TestifySans-Bold",
                           bold if Path(bold).exists() else regular))
                pdfmetrics.registerFont(
                    TTFont("TestifyMono",
                           mono if Path(mono).exists() else regular))
                pdfmetrics.registerFontFamily(
                    "TestifySans", normal="TestifySans",
                    bold="TestifySans-Bold", italic="TestifySans",
                    boldItalic="TestifySans-Bold")
                arabic = arabic_bold = None
                if _covers_arabic_presentation_forms(regular):
                    arabic = "TestifySans"
                    arabic_bold = "TestifySans-Bold"
                else:
                    for cand, cand_bold in _ARABIC_FONT_CANDIDATES:
                        if Path(cand).exists() and \
                                _covers_arabic_presentation_forms(cand):
                            pdfmetrics.registerFont(
                                TTFont("TestifyArabic", cand))
                            arabic = "TestifyArabic"
                            if Path(cand_bold).exists() and \
                                    _covers_arabic_presentation_forms(
                                        cand_bold):
                                pdfmetrics.registerFont(
                                    TTFont("TestifyArabic-Bold",
                                           cand_bold))
                                arabic_bold = "TestifyArabic-Bold"
                            else:
                                arabic_bold = arabic
                            break
                _fonts_registered = {
                    "regular": "TestifySans",
                    "bold": "TestifySans-Bold",
                    "mono": "TestifyMono",
                    "arabic": arabic,
                    "arabic_bold": arabic_bold,
                }
                return _fonts_registered
            except Exception:
                continue
    _fonts_registered = {
        "regular": "Helvetica", "bold": "Helvetica-Bold",
        "mono": "Courier", "arabic": None, "arabic_bold": None,
    }
    return _fonts_registered
# Presentation forms (isolated, final, initial, medial) for the
# core Arabic letters; two-form entries are right-joining only
# (they never connect to the following letter). Used only by the
# fallback shaper when arabic-reshaper/python-bidi are absent.
_ARABIC_FORMS: dict[str, tuple[int, ...]] = {
    "\u0621": (0xFE80,),
    "\u0622": (0xFE81, 0xFE82), "\u0623": (0xFE83, 0xFE84),
    "\u0624": (0xFE85, 0xFE86), "\u0625": (0xFE87, 0xFE88),
    "\u0626": (0xFE89, 0xFE8A, 0xFE8B, 0xFE8C),
    "\u0627": (0xFE8D, 0xFE8E),
    "\u0628": (0xFE8F, 0xFE90, 0xFE91, 0xFE92),
    "\u0629": (0xFE93, 0xFE94),
    "\u062A": (0xFE95, 0xFE96, 0xFE97, 0xFE98),
    "\u062B": (0xFE99, 0xFE9A, 0xFE9B, 0xFE9C),
    "\u062C": (0xFE9D, 0xFE9E, 0xFE9F, 0xFEA0),
    "\u062D": (0xFEA1, 0xFEA2, 0xFEA3, 0xFEA4),
    "\u062E": (0xFEA5, 0xFEA6, 0xFEA7, 0xFEA8),
    "\u062F": (0xFEA9, 0xFEAA), "\u0630": (0xFEAB, 0xFEAC),
    "\u0631": (0xFEAD, 0xFEAE), "\u0632": (0xFEAF, 0xFEB0),
    "\u0633": (0xFEB1, 0xFEB2, 0xFEB3, 0xFEB4),
    "\u0634": (0xFEB5, 0xFEB6, 0xFEB7, 0xFEB8),
    "\u0635": (0xFEB9, 0xFEBA, 0xFEBB, 0xFEBC),
    "\u0636": (0xFEBD, 0xFEBE, 0xFEBF, 0xFEC0),
    "\u0637": (0xFEC1, 0xFEC2, 0xFEC3, 0xFEC4),
    "\u0638": (0xFEC5, 0xFEC6, 0xFEC7, 0xFEC8),
    "\u0639": (0xFEC9, 0xFECA, 0xFECB, 0xFECC),
    "\u063A": (0xFECD, 0xFECE, 0xFECF, 0xFED0),
    "\u0641": (0xFED1, 0xFED2, 0xFED3, 0xFED4),
    "\u0642": (0xFED5, 0xFED6, 0xFED7, 0xFED8),
    "\u0643": (0xFED9, 0xFEDA, 0xFEDB, 0xFEDC),
    "\u0644": (0xFEDD, 0xFEDE, 0xFEDF, 0xFEE0),
    "\u0645": (0xFEE1, 0xFEE2, 0xFEE3, 0xFEE4),
    "\u0646": (0xFEE5, 0xFEE6, 0xFEE7, 0xFEE8),
    "\u0647": (0xFEE9, 0xFEEA, 0xFEEB, 0xFEEC),
    "\u0648": (0xFEED, 0xFEEE),
    "\u0649": (0xFEEF, 0xFEF0),
    "\u064A": (0xFEF1, 0xFEF2, 0xFEF3, 0xFEF4),
    "\u0671": (0xFB50, 0xFB51),
}
_LAM_ALEF = {
    "\u0622": (0xFEF5, 0xFEF6), "\u0623": (0xFEF7, 0xFEF8),
    "\u0625": (0xFEF9, 0xFEFA), "\u0627": (0xFEFB, 0xFEFC),
}
_HARAKAT = frozenset(chr(c) for c in range(0x064B, 0x0653))


def _shape_run_fallback(run: str) -> str:
    """Shape one Arabic run (letters + spaces) without libraries.

    Selects presentation forms by joining context, folds lam-alef,
    drops harakat (matching arabic-reshaper's default), then
    reverses the run into visual order. Unknown characters pass
    through unchanged.
    """
    chars = [c for c in run if c not in _HARAKAT]
    out: list[str] = []
    i = 0
    while i < len(chars):
        ch = chars[i]
        forms = _ARABIC_FORMS.get(ch)
        if forms is None:
            out.append(ch)
            i += 1
            continue
        prev = chars[i - 1] if i > 0 else ""
        prev_forms = _ARABIC_FORMS.get(prev)
        joins_prev = bool(
            prev_forms and len(prev_forms) == 4 and len(forms) >= 2)
        # Lam-alef ligature: lam + alef variant is one glyph.
        if ch == "\u0644" and i + 1 < len(chars) \
                and chars[i + 1] in _LAM_ALEF:
            isolated, final = _LAM_ALEF[chars[i + 1]]
            out.append(chr(final if joins_prev else isolated))
            i += 2
            continue
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        nxt_forms = _ARABIC_FORMS.get(nxt)
        joins_next = bool(
            len(forms) == 4 and nxt_forms and len(nxt_forms) >= 2)
        if joins_prev and joins_next:
            out.append(chr(forms[3]))
        elif joins_prev:
            out.append(chr(forms[1]))
        elif joins_next:
            out.append(chr(forms[2]))
        else:
            out.append(chr(forms[0]))
        i += 1
    return "".join(reversed(out))


def _arabic_dominant(text: str) -> bool:
    """True when Arabic letters outnumber Latin ones: the string
    is an Arabic sentence (possibly with embedded Latin labels /
    numbers) and needs full bidi segment reordering, not just
    per-run shaping. An English sentence quoting one Arabic label
    keeps its LTR segment order."""
    arabic = sum(len(m.group(0).replace(" ", ""))
                 for m in _ARABIC_RE.finditer(text))
    return arabic > 0 and arabic >= len(_LATIN_RE.findall(text))


def _shape_rtl_fallback(text: str) -> str:
    """Full-string bidi approximation without libraries: split
    into Arabic / non-Arabic segments, shape the Arabic ones,
    reverse segment order. Embedded Latin labels and numbers keep
    their internal order and land where RTL reading expects them.
    """
    segments: list[tuple[bool, str]] = []
    pos = 0
    for match in _ARABIC_RE.finditer(text):
        if match.start() > pos:
            segments.append((False, text[pos:match.start()]))
        segments.append((True, match.group(0)))
        pos = match.end()
    if pos < len(text):
        segments.append((False, text[pos:]))
    out = []
    for is_arabic, segment in reversed(segments):
        out.append(_shape_run_fallback(segment) if is_arabic
                   else segment)
    return "".join(out)


def shape_arabic(text: str) -> str:
    """Shape Arabic for correct joining/RTL order in the PDF.

    Uses arabic-reshaper + python-bidi when installed, else the
    pure-Python fallback above — never a silent no-op, which is
    what rendered Arabic titles reversed/disconnected.
    Arabic-dominant strings are reordered as a whole (base
    direction RTL) so an embedded Latin label sits in the right
    place in the sentence; Latin-dominant strings shape only
    their Arabic runs in place.
    """
    if not text or not _ARABIC_RE.search(text):
        return text
    rtl = _arabic_dominant(text)
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
    except Exception:
        if rtl:
            return _shape_rtl_fallback(text)
        return _ARABIC_RE.sub(
            lambda m: _shape_run_fallback(m.group(0)), text)
    if rtl:
        return get_display(
            arabic_reshaper.reshape(text), base_dir="R")
    return _ARABIC_RE.sub(
        lambda m: get_display(arabic_reshaper.reshape(m.group(0))),
        text)


def _wrap_arabic_runs(escaped: str, *, bold: bool = False) -> str:
    """Wrap Arabic runs in the Arabic-capable font, if one was
    registered. Input must already be shaped + HTML-escaped."""
    try:
        fonts = _register_fonts()
        arabic_font = fonts.get("arabic_bold" if bold else "arabic") \
            or fonts.get("arabic")
    except Exception:
        arabic_font = None
    if not arabic_font or not _ARABIC_RE.search(escaped):
        return escaped
    return _ARABIC_RE.sub(
        lambda m: f'<font face="{arabic_font}">{m.group(0)}</font>',
        escaped)


def _p(text: Any, *, bold: bool = False) -> str:
    """Escape + shape text for a ReportLab Paragraph, with Arabic
    runs in a font that has the shaped glyphs (titles, evidence
    and body all flow through here)."""
    return _wrap_arabic_runs(
        html.escape(shape_arabic(str(text if text is not None else ""))),
        bold=bold)


def _p_pre(text: Any) -> str:
    """Same shaping/escaping/font wrap for fix snippets.

    Snippets contain literal markup ("<button>…</button>") that
    must show as code, not be parsed as ReportLab XML — escaping
    first is what keeps an Arabic label inside a snippet intact.
    """
    return _p(text)


def _wrap_rtl_lines(text: str, *, font_name: str, font_size: float,
                    max_width: float,
                    body_font: str | None = None) -> list[str]:
    """Break an Arabic-dominant string into lines in *logical*
    order, measuring the shaped candidate line.

    ReportLab wraps left-to-right: feeding it one visual-order
    shaped string wraps the sentence backwards (last clause on
    line 1). Breaking logical text first, then shaping each line
    separately, keeps line order and segment order correct.
    """
    from reportlab.pdfbase import pdfmetrics

    def measure(candidate: str) -> float:
        # Arabic runs render in the Arabic font, Latin/digits/
        # punctuation in the body font; measuring the whole line
        # in either font alone underestimates the other half.
        shaped = shape_arabic(candidate)
        total = 0.0
        pos = 0
        for match in _ARABIC_RE.finditer(shaped):
            if match.start() > pos:
                total += pdfmetrics.stringWidth(
                    shaped[pos:match.start()],
                    body_font or font_name, font_size)
            total += pdfmetrics.stringWidth(
                match.group(0), font_name, font_size)
            pos = match.end()
        if pos < len(shaped):
            total += pdfmetrics.stringWidth(
                shaped[pos:], body_font or font_name, font_size)
        return total

    words = str(text).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if measure(candidate) <= max_width * 0.95:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _contained_screenshot(
    raw_path: str | None, storage_root: Path | None
) -> Path | None:
    """Resolve a stored screenshot path with traversal containment.

    Screenshot paths are server-generated, but a poisoned Bug row must
    never turn report generation into an arbitrary-file read: when a
    storage root is given, the resolved file must live under it.
    """
    if not raw_path:
        return None
    candidate = Path(str(raw_path))
    if storage_root is not None:
        root = Path(storage_root).resolve()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve()
        except Exception:
            return None
        if root != resolved and root not in resolved.parents:
            return None
        candidate = resolved
    return candidate if candidate.is_file() else None


def _score_color(score: Any):
    from reportlab.lib.colors import HexColor

    if score is None or not isinstance(score, (int, float)):
        return HexColor(FAINT)
    if score >= 80:
        return HexColor(PASS)
    if score >= 50:
        return HexColor(WARN)
    return HexColor(FAIL)


_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3,
                  "info": 4}

# Report-weight cap: screenshots are proof, but 21 full frames made
# a 25-page / 3.7MB PDF. The highest-severity findings (grouped
# order) keep annotated screenshots; the rest keep their repro
# steps + evidence and say plainly that the frame was omitted.
MAX_REPORT_SCREENSHOTS = 8
EMBED_MAX_WIDTH = 900
EMBED_JPEG_QUALITY = 62


def _is_arabic(report: dict[str, Any]) -> bool:
    return i18n.normalize_lang(report.get("lang")) == "ar"


def _plain_verdict(report: dict[str, Any]) -> str:
    """One-line verdict a non-technical owner understands."""
    strings = i18n.strings_for(report.get("lang"))
    coverage = report.get("coverage") or {}
    findings = report.get("findings") or []
    critical = sum(1 for f in findings
                   if str(f.get("severity")).lower() == "critical")
    high = sum(1 for f in findings
               if str(f.get("severity")).lower() == "high")
    if coverage.get("level") == "blocked":
        return strings.t("verdict_blocked")
    if not findings:
        return strings.t("verdict_clean")
    if critical == 1:
        return strings.t("verdict_critical_one")
    if critical:
        return strings.t("verdict_critical", critical=critical)
    if high == 1:
        return strings.t("verdict_high_one")
    if high:
        return strings.t("verdict_high", high=high)
    if len(findings) == 1:
        return strings.t("verdict_some_one")
    return strings.t("verdict_some", total=len(findings))


def _dedupe_summary(verdict: str, *, coverage_level: Any) -> str:
    """Drop summary sentences the cover already states elsewhere.

    The stored summary_verdict ends with the Health-scope sentence
    and may carry a coverage warning; the PDF prints both again
    (scope line + coverage banner), which read as duplicated lines
    on page 1. Keep each fact exactly once.
    """
    sentences = re.split(r"(?<=[.!؟])\s+", str(verdict or "").strip())
    kept = []
    for sentence in sentences:
        low = sentence.lower()
        if "health reflects functional checks" in low:
            continue  # printed once as the scope line below
        if coverage_level in ("blocked", "limited") and (
                "couldn't fully check" in low
                or "could not fully check" in low
                or "scores reflect only" in low
                or "scores are withheld" in low
                or "coverage was blocked" in low
                or "coverage was limited" in low):
            continue  # the coverage banner states this once
        if sentence and sentence not in kept:
            kept.append(sentence)
    return " ".join(kept)


def _impact_group(finding: dict[str, Any]) -> str:
    """Group findings by user impact, not by persona."""
    kind = str((finding.get("evidence") or {}).get("kind") or "")
    category = str(finding.get("category") or "").lower()
    persona = str(finding.get("persona") or "")
    if category == "security" or persona == "security_auditor" or \
            kind in ("reflected_markup", "exposed_secret",
                     "missing_security_headers", "cookie_flags",
                     "mixed_content"):
        return "Security"
    if kind in ("duplicate_submission", "negative_quantity",
                "zero_quantity", "dead_control",
                "enter_key_implicit_submit") or \
            persona == "double_clicker":
        return "Money and orders"
    if persona in ("flaky_network", "impatient_nav") or kind in (
            "broken_link", "keyboard_focus_trap"):
        return "Customers getting stuck"
    return "Clarity and access"


_IMPACT_ORDER = ("Money and orders", "Security",
                 "Customers getting stuck", "Clarity and access")


def _logo_path(dark: bool = False) -> Path | None:
    """The original Testify logo. The light variant (black +
    lime on transparent) sits on the paper-white cover; the dark
    variant (white + lime) is for dark surfaces."""
    name = "logo-dark-web.png" if dark else "logo-light-web.png"
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "frontend" / "public" / "logos" / name,
        Path.cwd() / "frontend" / "public" / "logos" / name,
        Path.cwd().parent / "frontend" / "public" / "logos" / name,
    ]
    found = next((c for c in candidates if c.exists()), None)
    if found is None and not dark:
        return _logo_path(dark=True)
    return found


def generate_report_pdf_bytes(
    report: dict[str, Any],
    *,
    storage_root: str | Path | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """On-demand PDF in memory: nothing is cached on disk.

    The report is a pure function of the persisted scan + evidence
    images, so caching it only grows storage (the 2026-12-26
    audit found cached PDFs + annotated PNGs accumulating under
    storage/scans/reports/). Generation runs in a temp dir that
    is deleted before returning; downloads stream these bytes.
    """
    import tempfile

    with tempfile.TemporaryDirectory(prefix="testify-report-") as tmp:
        out = Path(tmp) / "report.pdf"
        info = generate_report_pdf(
            report, out, storage_root=storage_root,
            annotate_dir=Path(tmp) / "annotated")
        return out.read_bytes(), info



def generate_report_pdf(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    storage_root: str | Path | None = None,
    annotate_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build the PDF; return {path, pages, size_bytes, annotated}."""
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable,
        Image as RLImage,
        KeepTogether,
        ListFlowable,
        ListItem,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
        XPreformatted,
    )

    fonts = _register_fonts()
    lang = i18n.normalize_lang(report.get("lang"))
    rtl = lang == "ar"
    S = i18n.strings_for(lang)
    START = TA_RIGHT if rtl else TA_LEFT
    END = TA_LEFT if rtl else TA_RIGHT
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    root = Path(storage_root) if storage_root else None
    ann_dir = Path(annotate_dir) if annotate_dir else out.parent / f"{out.stem}-annotated"
    content_w = 178 * mm

    def style(name: str, **kw) -> ParagraphStyle:
        base = dict(fontName=fonts["regular"], fontSize=10, leading=14.5,
                    textColor=HexColor(INK), alignment=START,
                    spaceAfter=4)
        base.update(kw)
        return ParagraphStyle(name, **base)

    s_kicker = style("kicker", fontName=fonts["bold"], fontSize=8.5,
                     leading=11, textColor=HexColor(LIME_TEXT),
                     alignment=END, spaceAfter=0)
    s_date = style("date", fontSize=8.5, leading=11,
                   textColor=HexColor(FAINT), alignment=END,
                   spaceAfter=0)
    s_verdict = style("verdict", fontName=fonts["bold"], fontSize=23,
                      leading=29, spaceBefore=2, spaceAfter=6)
    s_target = style("target", fontName=fonts["mono"], fontSize=10.5,
                     leading=14, textColor=HexColor(MUTED),
                     alignment=TA_LEFT, spaceAfter=2)
    s_meta = style("meta", fontSize=9, leading=13,
                   textColor=HexColor(MUTED), spaceAfter=0)
    s_claim = style("claim", fontSize=9.5, leading=14,
                    textColor=HexColor(MUTED), spaceAfter=0)
    s_h1 = style("h1", fontName=fonts["bold"], fontSize=16,
                 leading=20, spaceBefore=14, spaceAfter=2,
                 keepWithNext=1)
    s_h1_sub = style("h1sub", fontSize=9.5, leading=13.5,
                     textColor=HexColor(MUTED), spaceAfter=6, keepWithNext=1)
    s_h2 = style("h2", fontName=fonts["bold"], fontSize=12.5,
                 leading=16, spaceBefore=10, spaceAfter=3,
                 keepWithNext=1)
    s_label = style("label", fontName=fonts["bold"], fontSize=8,
                    leading=10.5, textColor=HexColor(FAINT),
                    spaceBefore=8, spaceAfter=3, keepWithNext=1)
    s_body = style("body")
    s_step = style("step", alignment=TA_LEFT)
    s_small = style("small", fontSize=8.5, leading=12,
                    textColor=HexColor(MUTED))
    s_cell = style("cell", fontSize=9.5, leading=13.5, spaceAfter=0)
    s_cell_b = style("cellb", fontName=fonts["bold"], fontSize=9.5,
                     leading=13.5, spaceAfter=0)
    s_cell_small = style("cellsmall", fontSize=8.5, leading=12,
                         textColor=HexColor(MUTED), spaceAfter=0)
    s_colhead = style("colhead", fontName=fonts["bold"], fontSize=8,
                      leading=10.5, textColor=HexColor(FAINT),
                      spaceAfter=0)
    s_code = style("code", fontName=fonts["mono"], fontSize=8,
                   leading=11, textColor=HexColor("#E8EBE2"),
                   alignment=TA_LEFT, spaceAfter=0)
    s_evidence = style("evidence", fontName=fonts["mono"], fontSize=8,
                       leading=11.5, textColor=HexColor("#333A2E"),
                       alignment=TA_LEFT, spaceAfter=2)

    def P(text: Any, paragraph_style, *, bold: bool = False,
          width: float | None = None):
        """Paragraph with correct Arabic line order: Arabic-
        dominant text is broken into logical lines first, then
        each line is shaped (see _wrap_rtl_lines)."""
        text = str(text if text is not None else "")
        if rtl and _arabic_dominant(text):
            arabic_font = fonts.get(
                "arabic_bold" if bold else "arabic") \
                or fonts["regular"]
            html_lines = []
            for chunk in text.split("\n"):
                for line in _wrap_rtl_lines(
                        chunk, font_name=arabic_font,
                        font_size=paragraph_style.fontSize,
                        max_width=width or content_w,
                        body_font=fonts["bold"] if bold
                        else fonts["regular"]):
                    html_lines.append(_p(line, bold=bold))
            return Paragraph("<br/>".join(html_lines),
                             paragraph_style)
        return Paragraph(
            "<br/>".join(_p(chunk, bold=bold)
                         for chunk in text.split("\n")),
            paragraph_style)

    def para_rich(parts, paragraph_style, *,
                  width: float | None = None):
        """Mixed bold/plain segments in logical order. English
        gets <b> markup; Arabic is composed as one logical string
        (segment order must reverse visually, markup segments
        cannot) and bold labels become plain — order beats weight.
        Parts: (text, bold) or (text, bold, color)."""
        if rtl:
            plain = "".join(str(part[0]) for part in parts)
            return P(plain, paragraph_style, width=width)
        markup = []
        for part in parts:
            text, bold = part[0], part[1]
            color = part[2] if len(part) > 2 else None
            piece = _p(text, bold=bold).replace("\n", "<br/>")
            if bold:
                piece = f"<b>{piece}</b>"
            if color:
                piece = f'<font color="{color}">{piece}</font>'
            markup.append(piece)
        return Paragraph("".join(markup), paragraph_style)

    def mirror(rows: list[list[Any]], widths: list[float]):
        """Mirror a table for RTL: first column becomes rightmost."""
        if rtl:
            return [list(reversed(row)) for row in rows], \
                list(reversed(widths))
        return rows, widths

    def rule(color: str = BORDER, thickness: float = 0.7,
             space_before: float = 0, space_after: float = 0):
        return HRFlowable(width="100%", thickness=thickness,
                          color=HexColor(color),
                          spaceBefore=space_before,
                          spaceAfter=space_after)

    def section(title: str, subtitle: str | None = None):
        items = [P(title, s_h1, bold=True)]
        if subtitle:
            items.append(P(subtitle, s_h1_sub))
        items.append(rule(BORDER_STRONG, 1.1, space_after=6))
        return items

    def severity_pill(severity: str):
        rgb = SEVERITY_COLORS.get(severity, SEVERITY_COLORS["medium"])
        color = "#%02X%02X%02X" % rgb
        label = i18n.severity_label(lang, severity)
        pill = Table(
            [[para_rich(
                [("● ", False, color), (label, True)],
                style(f"pill-{severity}", fontName=fonts["bold"],
                      fontSize=8, leading=10,
                      textColor=HexColor(INK), alignment=TA_CENTER,
                      spaceAfter=0),
                width=22 * mm)]],
            colWidths=[24 * mm])
        pill.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.7, HexColor(color)),
            ("BACKGROUND", (0, 0), (-1, -1), HexColor(SURFACE)),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        return pill

    findings = report.get("findings") or []
    counts = report.get("counts") or {}
    load = report.get("load") or None
    coverage = report.get("coverage") or {}
    coverage_level = coverage.get("level")
    total_groups = counts.get("total", len(findings))
    total_instances = counts.get("instances", total_groups)
    generated = str(report.get("generated_at") or "")[:19] \
        .replace("T", " ")

    story: list[Any] = []

    # ---- cover -------------------------------------------------------
    logo = _logo_path()
    if logo is not None:
        try:
            from PIL import Image as PILImage

            with PILImage.open(logo) as img:
                iw, ih = img.size
            logo_h = 15 * mm
            brand: Any = RLImage(str(logo),
                                 width=logo_h * iw / max(ih, 1),
                                 height=logo_h)
        except Exception:
            brand = Paragraph(
                "<b>Testify</b>",
                style("brand", fontName=fonts["bold"], fontSize=20,
                      leading=22, spaceAfter=0))
    else:
        brand = Paragraph(
            "<b>Testify</b>",
            style("brand", fontName=fonts["bold"], fontSize=20,
                  leading=22, spaceAfter=0))
    cover_side = [
        [P(S.t("scan_report"), s_kicker, bold=True)],
        [Paragraph(_p(f"{generated} UTC" if generated else ""),
                   s_date)],
    ]
    side_table = Table(cover_side, colWidths=[60 * mm])
    side_table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("ALIGN", (0, 0), (-1, -1), "RIGHT" if not rtl else "LEFT"),
    ]))
    brand_cell = Table([[brand]], colWidths=[60 * mm])
    brand_cell.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("ALIGN", (0, 0), (-1, -1), "RIGHT" if rtl else "LEFT"),
    ]))
    header_rows, header_widths = mirror(
        [[brand_cell, side_table]], [118 * mm, 60 * mm])
    header = Table(header_rows, colWidths=header_widths)
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(header)
    # Ink rule with a lime segment at the start edge.
    lime_seg = Table([["", ""]],
                     colWidths=[26 * mm, content_w - 26 * mm]
                     if not rtl else
                     [content_w - 26 * mm, 26 * mm],
                     rowHeights=[1.4 * mm])
    lime_seg.setStyle(TableStyle([
        ("BACKGROUND", (0, 0) if not rtl else (1, 0),
         (0, 0) if not rtl else (1, 0), HexColor(LIME)),
        ("BACKGROUND", (1, 0) if not rtl else (0, 0),
         (1, 0) if not rtl else (0, 0), HexColor(INK)),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    story += [Spacer(1, 4 * mm), lime_seg, Spacer(1, 7 * mm)]

    story.append(P(_plain_verdict(report), s_verdict, bold=True))
    story.append(Paragraph(
        _p(report.get("target_url") or S.t("unknown")), s_target))
    meta_parts = [
        (f"{S.t('mode')}: ", True),
        (f"{i18n.mode_label(lang, report.get('mode'))}  ·  ", False),
        (f"{S.t('status')}: ", True),
        (str(i18n.status_label(lang, report.get('status'))), False),
    ]
    if report.get("scan_id"):
        meta_parts += [("  ·  ", False),
                       (f"{S.t('scan')}: ", True),
                       (str(report.get("scan_id")), False)]
    story.append(para_rich(meta_parts, s_meta))
    story.append(Spacer(1, 2.5 * mm))
    story.append(para_rich(
        [(S.t("cover_claim_a") + " ", False), ("2/2", True),
         (" " + S.t("cover_claim_b"), False)], s_claim))
    story.append(Spacer(1, 6 * mm))

    # ---- score cards ---------------------------------------------------
    def score_bar(value: Any, width: float = 34 * mm,
                  placeholder: bool = False):
        """Thin progress track; fill colour follows the score."""
        if not isinstance(value, (int, float)):
            frac = 0.0
        else:
            frac = max(0.0, min(1.0, float(value) / 100.0))
        fill_w = max(0.0, width * frac)
        cells = [fill_w, width - fill_w]
        if rtl:
            cells = list(reversed(cells))
        bar = Table([["", ""]], colWidths=cells,
                    rowHeights=[1.6 * mm])
        fill_col = 1 if rtl else 0
        track_col = 0 if rtl else 1
        bar.setStyle(TableStyle([
            ("BACKGROUND", (fill_col, 0), (fill_col, 0),
             HexColor(SURFACE) if placeholder
             else _score_color(value)),
            ("BACKGROUND", (track_col, 0), (track_col, 0),
             HexColor(SURFACE) if placeholder
             else HexColor(BORDER)),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        return bar

    def score_card(label: str, value: Any, detail: str,
                   *, bar: bool = False, value_color=None):
        shown = "—" if value is None else str(value)
        value_size = 30 if len(shown) <= 3 else 19
        color = value_color or _score_color(
            value if isinstance(value, (int, float)) else None)
        rows = [
            [P(label,
                       style(f"cardlabel-{label}",
                             fontName=fonts["bold"], fontSize=8,
                             leading=10, textColor=HexColor(FAINT),
                             spaceAfter=0),
                       bold=True, width=36 * mm)],
            [Paragraph(
                f'<font color="{color.hexval()}">{_p(shown, bold=True)}</font>',
                style(f"cardvalue-{label}", fontName=fonts["bold"],
                      fontSize=value_size, leading=32,
                      spaceAfter=0))],
        ]
        rows.append([score_bar(value, placeholder=not bar)])
        rows.append([P(detail, s_cell_small, width=36 * mm)])
        card = Table(rows, colWidths=[38.5 * mm])
        card.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.7, HexColor(BORDER)),
            ("BACKGROUND", (0, 0), (-1, -1), HexColor(SURFACE)),
            ("LINEABOVE", (0, 0), (-1, 0), 2.2, HexColor(LIME)),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (0, 0), 8),
            ("BOTTOMPADDING", (0, -1), (-1, -1), 8),
            ("TOPPADDING", (0, 1), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -2), 2),
            ("ALIGN", (0, 0), (-1, -1), "RIGHT" if rtl else "LEFT"),
        ]))
        return card

    coverage_detail = ""
    if coverage.get("pages_audited") is not None:
        coverage_detail = (
            f"{coverage.get('pages_audited')}/"
            f"{coverage.get('pages_attempted')} {S.t('pages')}")
    by_sev = counts.get("by_severity") or {}
    sev_detail = " · ".join(
        f"{v} {i18n.severity_label(lang, k).lower() if not rtl else i18n.severity_label(lang, k)}"
        for k, v in sorted(
            by_sev.items(),
            key=lambda kv: _SEVERITY_RANK.get(kv[0], 9)) if v)
    cards = [
        score_card(S.t("health"), report.get("health_score"),
                   "/ 100", bar=True),
        score_card(S.t("clarity"), report.get("clarity_score"),
                   "/ 100", bar=True),
        score_card(
            S.t("coverage"),
            i18n.coverage_level_label(lang, coverage_level),
            coverage_detail,
            value_color=HexColor(
                FAIL if coverage_level == "blocked" else
                WARN if coverage_level == "limited" else
                PASS if coverage_level == "full" else FAINT)),
        score_card(S.t("verified_issues"), total_groups,
                   sev_detail or f"{total_instances} "
                   f"{S.t('instances')}",
                   value_color=HexColor(INK)),
    ]
    if rtl:
        cards = list(reversed(cards))
    glance = Table([cards], colWidths=[44.5 * mm] * 4)
    glance.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(glance)
    story.append(Spacer(1, 3 * mm))
    if rtl:
        summary_text = i18n.summary_line_ar(report)
    else:
        summary_text = _dedupe_summary(
            report.get("summary_verdict") or "",
            coverage_level=coverage_level)
    if summary_text:
        story.append(P(summary_text, s_small))
    story.append(P(S.t("score_scope"), s_small))

    # ---- coverage honesty banner -------------------------------------
    if coverage_level in ("blocked", "limited"):
        accent = FAIL if coverage_level == "blocked" else WARN
        bg = "#FEF2F2" if coverage_level == "blocked" else "#FFFBEB"
        title = S.t("coverage_blocked_title"
                    if coverage_level == "blocked"
                    else "coverage_limited_title")
        body = S.t(
            "coverage_counts",
            audited=coverage.get("pages_audited"),
            attempted=coverage.get("pages_attempted"),
            elements=coverage.get("elements_seen"))
        if coverage.get("blocked_reason"):
            reason = (i18n.reason_plain_ar(coverage["blocked_reason"])
                      if rtl else
                      reason_plain(coverage["blocked_reason"]))
            body += f"؛ {reason}" if rtl else f"; {reason}"
        if coverage.get("discovery_capped") \
                and coverage.get("queued_pages"):
            body += " " + S.t("coverage_queued",
                              queued=coverage["queued_pages"])
        body += ". " + S.t(
            "coverage_blocked_body" if coverage_level == "blocked"
            else "coverage_limited_body")
        banner_text = Table(
            [[P(title, s_cell_b, bold=True, width=154 * mm)],
             [P(body, s_cell, width=154 * mm)]],
            colWidths=[154 * mm])
        banner_text.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 1),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ]))
        bar_cell = Table([[""]], colWidths=[2.2 * mm])
        bar_cell.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), HexColor(accent)),
            ("TOPPADDING", (0, 0), (-1, -1), 14),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        rows, widths = mirror([[bar_cell, banner_text]],
                              [8 * mm, 170 * mm])
        banner = Table(rows, colWidths=widths)
        banner.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), HexColor(bg)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        story += [Spacer(1, 3 * mm), banner]
    elif coverage_level == "full":
        story.append(Spacer(1, 2 * mm))
        story.append(P(S.t(
            "coverage_full",
            audited=coverage.get("pages_audited"),
            attempted=coverage.get("pages_attempted"),
            elements=coverage.get("elements_seen")), s_small))

    # ---- why these scores ---------------------------------------------
    breakdown = report.get("score_breakdown") or {}
    deduction_rows, breakdown_notes = _deduction_rows(
        breakdown, lang=lang, load_measured=bool(load))
    if deduction_rows or breakdown_notes:
        story += section(S.t("why_scores"), S.t("why_scores_sub"))
        rows = []
        for score_name, category, deduction, count, cap in \
                deduction_rows[:14]:
            label = (
                f"{i18n.score_name_label(lang, score_name)} — "
                f"{i18n.category_label(lang, category)}"
                f" · {count} {'verified group(s)' if not rtl else S.t('groups')}"
                + (f" · cap {cap:g}" if cap and not rtl else
                   f" · الحد الأقصى {cap:g}" if cap else ""))
            rows.append([
                P(label, s_cell, width=148 * mm),
                Paragraph(
                    f"<b>−{deduction:g}</b>",
                    style(f"ded-{score_name}-{category}",
                          fontName=fonts["bold"], fontSize=10,
                          leading=13, textColor=HexColor(FAIL),
                          alignment=END, spaceAfter=0)),
            ])
        if rows:
            rows_m, widths_m = mirror(rows, [150 * mm, 28 * mm])
            table = Table(rows_m, colWidths=widths_m)
            table.setStyle(TableStyle([
                ("LINEBELOW", (0, 0), (-1, -2), 0.5,
                 HexColor(BORDER)),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]))
            story.append(table)
        for note in breakdown_notes:
            story.append(P(note, s_small))

    # ---- fix these first ---------------------------------------------
    if findings:
        triage_by_title = {
            str(r.get("finding_title") or ""): r
            for r in ((report.get("triage") or {}).get("records") or [])
            if isinstance(r, dict)}
        top = sorted(
            findings,
            key=lambda f: _SEVERITY_RANK.get(
                str(f.get("severity") or "medium").lower(), 2))[:5]
        story += section(S.t("fix_first"), S.t("fix_first_sub"))
        rows = []
        for i, finding in enumerate(top, 1):
            record = triage_by_title.get(str(finding.get("title") or ""))
            impact = (record or {}).get("user_impact") or ""
            if rtl and impact:
                impact = i18n.user_impact_ar(impact) or impact
            rank = Table(
                [[Paragraph(
                    f"<b>{i}</b>",
                    style(f"rank{i}", fontName=fonts["bold"],
                          fontSize=14, leading=16,
                          textColor=HexColor(LIME_INK),
                          alignment=TA_CENTER, spaceAfter=0))]],
                colWidths=[11 * mm])
            rank.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), HexColor(LIME)),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]))
            title_text = i18n.localized_title(
                lang, finding.get("title"))
            cell_rows = [[P(title_text, s_cell_b, bold=True,
                            width=134 * mm)]]
            if impact:
                cell_rows.append([P(impact, s_cell_small,
                                    width=134 * mm)])
            cell = Table(cell_rows, colWidths=[134 * mm])
            cell.setStyle(TableStyle([
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]))
            rows.append([
                rank, cell,
                severity_pill(
                    str(finding.get("severity") or "medium").lower()),
            ])
        rows_m, widths_m = mirror(
            rows, [15 * mm, 139 * mm, 24 * mm])
        fix_table = Table(rows_m, colWidths=widths_m)
        fix_table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -2), 0.5, HexColor(BORDER)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(fix_table)

    # ---- scan summary + load -----------------------------------------
    by_persona = counts.get("by_persona") or {}
    summary_rows: list[tuple[str, str]] = [
        (S.t("verified_groups_label"),
         S.t("verified_groups_value", groups=total_groups,
             instances=total_instances,
             functional_groups=counts.get("functional_groups", 0),
             functional_instances=counts.get(
                 "functional_instances", 0),
             ux_groups=counts.get("ux_groups", 0),
             ux_instances=counts.get("ux_instances", 0))),
        (S.t("by_severity"),
         ", ".join(
             f"{i18n.severity_label(lang, k).lower() if not rtl else i18n.severity_label(lang, k)}: {v}"
             for k, v in sorted(
                 by_sev.items(),
                 key=lambda kv: _SEVERITY_RANK.get(kv[0], 9)))
         or S.t("none")),
        (S.t("by_component"),
         ", ".join(
             f"{i18n.persona_label(lang, k)}: {v}"
             for k, v in sorted(by_persona.items()))
         or S.t("none")),
        (S.t("pages_audited"),
         ", ".join(str(u) for u in
                   (report.get("pages_visited") or [])[:6]) or "—"),
    ]
    if report.get("candidates_found") is not None:
        instances_bit = (
            S.t("candidates_instances",
                count=report["candidate_instances"])
            if report.get("candidate_instances") else "")
        summary_rows.append((
            S.t("candidates_label"),
            S.t("candidates_value",
                candidates=report.get("candidates_found"),
                instances=instances_bit,
                discarded=report.get("discarded_count") or 0)))
    if load:
        load_bits = []
        if load.get("breaking_point_vus") is not None:
            load_bits.append(S.t(
                "load_breaking", vus=load["breaking_point_vus"]))
        if load.get("p95_latency_ms") is not None:
            load_bits.append(S.t(
                "load_p95",
                ms=round(float(load["p95_latency_ms"]))))
        if load.get("error_rate") is not None:
            load_bits.append(S.t(
                "load_error_rate",
                rate=f"{float(load['error_rate']):.1%}"))
        summary_rows.append((
            S.t("load_test"),
            "; ".join(load_bits) or S.t("load_ran")))
        if load.get("verdict"):
            verdict_text = load["verdict"]
            if rtl:
                verdict_text = i18n.load_verdict_ar(
                    verdict_text) or verdict_text
            summary_rows.append((S.t("load_verdict"), verdict_text))
        for step in (load.get("steps") or [])[:8]:
            if isinstance(step, dict) and step.get("vus") is not None:
                summary_rows.append((
                    S.t("load_step", vus=step["vus"]),
                    S.t("load_step_value",
                        requests=step.get("requests", 0),
                        rate=f"{float(step.get('error_rate') or 0):.1%}",
                        p95=step.get("p95_ms"))
                    + (S.t("load_step_aborted")
                       if step.get("aborted") else "")))
    story += section(S.t("summary"))
    rows = [[P(label, s_cell_b, bold=True, width=42 * mm),
             P(value, s_cell, width=122 * mm)]
            for label, value in summary_rows]
    rows_m, widths_m = mirror(rows, [48 * mm, 130 * mm])
    summary = Table(rows_m, colWidths=widths_m)
    summary.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -2), 0.5, HexColor(BORDER)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(summary)
    story.append(Spacer(1, 3 * mm))
    story.append(para_rich(
        [(S.t("verified_meaning_title") + " ", True),
         (S.t("verified_meaning"), False)], s_small))

    # ---- per-persona outcomes (zero results explain themselves) -----
    persona_outcomes = report.get("persona_outcomes") or []
    if persona_outcomes:
        persona_section = section(S.t("personas_heading"),
                                  S.t("personas_sub"))
        rows = [[
            P(S.t("col_persona"), s_colhead, bold=True),
            P(S.t("col_pages"), s_colhead, bold=True),
            P(S.t("col_verified_groups"), s_colhead, bold=True),
            P(S.t("col_outcome"), s_colhead, bold=True),
        ]]
        for row in persona_outcomes:
            if not isinstance(row, dict):
                continue
            verified_n = row.get("verified_findings") or 0
            if verified_n:
                outcome_text = S.t("persona_outcome",
                                   count=verified_n)
            else:
                reason = row.get("reason") or S.t("no_findings")
                if rtl:
                    reason = i18n.persona_reason_ar(reason) or reason
                outcome_text = reason
            rows.append([
                P(i18n.persona_label(lang, row.get("persona")),
                  s_cell, width=36 * mm),
                Paragraph(
                    str(row.get("pages_count")
                        if row.get("pages_count") is not None
                        else len(row.get("pages") or [])), s_cell),
                Paragraph(str(verified_n), s_cell),
                P(outcome_text, s_cell, width=84 * mm),
            ])
        rows_m, widths_m = mirror(
            rows, [38 * mm, 18 * mm, 30 * mm, 92 * mm])
        outcomes_table = Table(rows_m, colWidths=widths_m,
                               repeatRows=1)
        outcomes_table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 1.1,
             HexColor(BORDER_STRONG)),
            ("LINEBELOW", (0, 1), (-1, -2), 0.5, HexColor(BORDER)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(KeepTogether(
            persona_section + [outcomes_table]))

    # ---- requirement coverage (user PRD vs executed checks) ----------
    req = report.get("requirement_coverage") or {}
    if req.get("criteria"):
        req_counts = req.get("counts") or {}
        req_section = section(
            S.t("requirements_heading"),
            S.t("requirements_sub",
                passed=req_counts.get("pass", 0),
                failed=req_counts.get("fail", 0),
                not_tested=req_counts.get("not_tested", 0),
                total=req.get("total", 0)))
        rows = [[
            P(S.t("col_id"), s_colhead, bold=True),
            P(S.t("col_requirement"), s_colhead, bold=True),
            P(S.t("col_status"), s_colhead, bold=True),
            P(S.t("col_evidence"), s_colhead, bold=True),
        ]]
        status_colors = {"pass": PASS, "fail": FAIL,
                         "not_tested": WARN}
        for item in req["criteria"]:
            status = str(item.get("status") or "")
            rows.append([
                P(item.get("id"), s_cell),
                P(item.get("text"), s_cell, width=58 * mm),
                Paragraph(
                    f'<font color="{status_colors.get(status, FAINT)}">'
                    f"<b>{_p(i18n.requirement_status_label(lang, status), bold=True)}</b></font>",
                    s_cell),
                P(item.get("evidence"), s_cell_small,
                  width=70 * mm),
            ])
        rows_m, widths_m = mirror(
            rows, [16 * mm, 62 * mm, 26 * mm, 74 * mm])
        req_table = Table(rows_m, colWidths=widths_m, repeatRows=1)
        req_table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 1.1,
             HexColor(BORDER_STRONG)),
            ("LINEBELOW", (0, 1), (-1, -2), 0.5, HexColor(BORDER)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(KeepTogether(req_section + [req_table]))

    # ---- findings -----------------------------------------------------
    story += section(S.t("findings_heading", groups=total_groups,
                         instances=total_instances))
    if not findings:
        story.append(P(
            S.t("findings_blocked" if coverage_level == "blocked"
                else "findings_none"), s_body))

    annotated_count = 0
    screenshots_omitted = 0
    grouped: list[tuple[str, dict[str, Any]]] = []
    for group_name in _IMPACT_ORDER:
        members = [f for f in findings
                   if _impact_group(f) == group_name]
        members.sort(key=lambda f: _SEVERITY_RANK.get(
            str(f.get("severity") or "medium").lower(), 2))
        grouped.extend((group_name, f) for f in members)
    # Screenshots for the highest-severity findings only (see
    # MAX_REPORT_SCREENSHOTS); every finding keeps steps+evidence.
    _by_severity = sorted(
        enumerate(grouped, 1),
        key=lambda pair: _SEVERITY_RANK.get(
            str(pair[1][1].get("severity") or "medium").lower(), 2))
    screenshot_indices = {
        index for index, _pair in _by_severity[:MAX_REPORT_SCREENSHOTS]}
    current_group = None
    for index, (group_name, finding) in enumerate(grouped, 1):
        if group_name != current_group:
            current_group = group_name
            group_count = sum(1 for g, _f in grouped
                              if g == group_name)
            story.append(P(
                f"{i18n.impact_group_label(lang, group_name)} "
                f"({group_count})", s_h2, bold=True))
            story.append(rule(BORDER, 0.7, space_after=2))
        severity = str(finding.get("severity") or "medium").lower()
        rgb = SEVERITY_COLORS.get(severity, SEVERITY_COLORS["medium"])
        sev_hex = "#%02X%02X%02X" % rgb
        title_text = i18n.localized_title(lang, finding.get("title"))
        title_cell = Table(
            [[para_rich(
                [(f"{index}. ", False, FAINT),
                 (title_text, True)],
                style(f"ftitle{index}", fontName=fonts["bold"],
                      fontSize=12.5, leading=16, spaceAfter=0),
                width=145 * mm)]],
            colWidths=[145 * mm])
        title_cell.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        sev_bar = Table([[""]], colWidths=[1.6 * mm])
        sev_bar.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), HexColor(sev_hex)),
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        head_rows, head_widths = mirror(
            [[sev_bar, title_cell, severity_pill(severity)]],
            [4 * mm, 150 * mm, 24 * mm])
        header = Table(head_rows, colWidths=head_widths)
        header.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        block: list[Any] = [Spacer(1, 4 * mm), header]
        persona = finding.get("persona")
        persona_text = i18n.persona_label(lang, persona)
        if rtl and persona_text != str(persona):
            persona_text = f"{persona_text} ({persona})"
        meta_parts = [
            (f"{S.t('component')}: ", True),
            (f"{persona_text}  ·  ", False),
            (f"{S.t('category')}: ", True),
            (f"{i18n.category_label(lang, finding.get('category'))}"
             "  ·  ", False),
            (f"{S.t('viewport')}: ", True),
            (f"{finding.get('viewport')}\n", False),
            (f"{S.t('page')}: ", True),
            (str(finding.get("page_url")
                 or report.get("target_url") or "—"), False),
        ]
        if finding.get("selector"):
            meta_parts += [("\n", False),
                           (f"{S.t('selector')}: ", True),
                           ("\u200e" + str(finding["selector"])
                            + "\u200e", False)]
        block.append(para_rich(meta_parts, s_small))

        steps = finding.get("repro_steps") or []
        if steps:
            block.append(P(S.t("proof_heading"), s_label, bold=True))
            block.append(ListFlowable(
                [ListItem(P(step, s_step,
                            width=content_w - 18 * mm))
                 for step in steps],
                bulletType="1", leftIndent=14,
                bulletFontName=fonts["bold"], bulletFontSize=9,
            ))

        evidence_lines = _evidence_lines(finding.get("evidence") or {})
        if evidence_lines:
            block.append(P(S.t("evidence_heading"), s_label,
                           bold=True))
            evidence_box = Table(
                [[Paragraph("<br/>".join(
                    _p(line) for line in evidence_lines),
                    s_evidence)]],
                colWidths=[content_w])
            evidence_box.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), HexColor(RAISED)),
                ("BOX", (0, 0), (-1, -1), 0.5, HexColor(BORDER)),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            block.append(evidence_box)

        if finding.get("rag_citation"):
            block.append(Spacer(1, 2 * mm))
            block.append(para_rich(
                [(f"{S.t('standard_label')}: ", True),
                 (str(finding["rag_citation"]), False)], s_body))
            source = finding.get("citation_source")
            if source:
                source_text = {
                    "standard": S.t("citation_standard"),
                    "your_doc": S.t("citation_your_doc"),
                    "template": S.t("citation_template"),
                }.get(str(source), str(source))
                block.append(para_rich(
                    [(f"{S.t('citation_source_label')}: ", True),
                     (f"{source} — {source_text}.", False)],
                    s_small))
        if finding.get("fix_snippet"):
            block.append(P(S.t("fix_heading"), s_label, bold=True))
            code_box = Table(
                [[XPreformatted(
                    _p_pre(str(finding["fix_snippet"]).strip()[:1400]),
                    s_code)]],
                colWidths=[content_w])
            code_box.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), HexColor(INK)),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]))
            block.append(code_box)

        image_path = None
        if index in screenshot_indices:
            image_path = _finding_image(
                finding, index=index, storage_root=root,
                annotate_dir=ann_dir)
        elif (finding.get("screenshot_path")
              or finding.get("annotated_screenshot_path")):
            screenshots_omitted += 1
            block.append(Spacer(1, 2 * mm))
            block.append(P(S.t("screenshot_omitted"), s_small))
        if image_path is not None:
            annotated_count += 1
            try:
                from PIL import Image as PILImage

                with PILImage.open(image_path) as img:
                    iw, ih = img.size
                max_w, max_h = 160 * mm, 66 * mm
                scale = min(max_w / iw, max_h / ih)
                block.append(P(S.t("screenshot_heading"), s_label,
                               bold=True))
                shot = RLImage(str(image_path),
                               width=iw * scale, height=ih * scale)
                shot.hAlign = "RIGHT" if rtl else "LEFT"
                frame = Table([[shot]],
                              colWidths=[iw * scale + 2])
                frame.hAlign = "RIGHT" if rtl else "LEFT"
                frame.setStyle(TableStyle([
                    ("BOX", (0, 0), (-1, -1), 0.7,
                     HexColor(BORDER_STRONG)),
                    ("LEFTPADDING", (0, 0), (-1, -1), 1),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 1),
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                    ("ALIGN", (0, 0), (-1, -1),
                     "RIGHT" if rtl else "LEFT"),
                ]))
                block.append(frame)
                block.append(P(S.t("screenshot_caption"), s_small))
            except Exception:
                pass  # a broken image never sinks the report
        # Keep header+meta together; long blocks may split after that.
        story.append(KeepTogether(block[:3]))
        story.extend(block[3:])

    # ---- unverified suggestions (separate, labelled) -----------------
    suggestions = report.get("unverified_suggestions") or []
    if suggestions:
        story.append(PageBreak())
        story += section(S.t("suggestions_heading"),
                         S.t("suggestions_sub"))
        for item in suggestions:
            story.append(para_rich(
                [("• ", False), (str(item.get("title") or ""), True),
                 (f" — {item.get('detail') or ''}", False)], s_body))

    story.append(PageBreak())
    story += section(S.t("appendix_heading"))
    story.append(P(S.t("appendix_body"), s_body))
    story.append(Spacer(1, 8 * mm))
    story.append(P(S.t("generated_by"), s_small))

    def footer(canvas, doc) -> None:
        canvas.saveState()
        # Paper background on every page.
        canvas.setFillColor(HexColor(PAPER))
        canvas.rect(0, 0, A4[0], A4[1], stroke=0, fill=1)
        canvas.setStrokeColor(HexColor(BORDER_STRONG))
        canvas.setLineWidth(0.7)
        canvas.line(16 * mm, 15 * mm, A4[0] - 16 * mm, 15 * mm)
        canvas.setStrokeColor(HexColor(LIME))
        canvas.setLineWidth(1.6)
        if rtl:
            canvas.line(A4[0] - 42 * mm, 15 * mm,
                        A4[0] - 16 * mm, 15 * mm)
        else:
            canvas.line(16 * mm, 15 * mm, 42 * mm, 15 * mm)
        canvas.setFillColor(HexColor(FAINT))
        if rtl:
            # Canvas text is not Paragraph-shaped: draw logical
            # segments right-to-left, each in its own font, so
            # "Testify — المشاكل موثقة 2/2" and "صفحة 1" keep
            # their segment order and the slash.
            from reportlab.pdfbase import pdfmetrics

            arabic_font = fonts.get("arabic") or fonts["regular"]

            def draw_rtl(segments, right_x, y):
                x = right_x
                for text, font_name, size in segments:
                    shaped = shape_arabic(text.strip())
                    canvas.setFont(font_name, size)
                    width = pdfmetrics.stringWidth(
                        shaped, font_name, size)
                    canvas.drawString(x - width, y, shaped)
                    x -= width + 4

            draw_rtl(
                [("Testify — ", fonts["regular"], 8),
                 ("المشاكل موثقة ", arabic_font, 8.5),
                 ("2/2", fonts["regular"], 8)],
                A4[0] - 16 * mm, 11 * mm)
            # Page label sits at the left (end) edge: number
            # left of the Arabic word, as RTL reading expects.
            page_word = shape_arabic(S.t("footer_page", page="")
                                     .replace("{page}", "").strip())
            canvas.setFont(arabic_font, 8.5)
            word_w = pdfmetrics.stringWidth(
                page_word, arabic_font, 8.5)
            canvas.setFont(fonts["regular"], 8)
            num_w = pdfmetrics.stringWidth(
                str(doc.page), fonts["regular"], 8)
            canvas.drawString(16 * mm, 11 * mm, str(doc.page))
            canvas.setFont(arabic_font, 8.5)
            canvas.drawString(16 * mm + num_w + 3, 11 * mm,
                              page_word)
            _ = word_w
        else:
            canvas.setFont(fonts["regular"], 8)
            canvas.drawString(16 * mm, 11 * mm, S.t("footer"))
            canvas.drawRightString(
                A4[0] - 16 * mm, 11 * mm,
                S.t("footer_page", page=doc.page))
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(out), pagesize=A4,
        leftMargin=16 * mm, rightMargin=16 * mm,
        topMargin=14 * mm, bottomMargin=18 * mm,
        title=f"Testify report — {report.get('target_url') or 'scan'}",
        author="Testify",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)

    pages = _page_count(out)
    return {
        "path": str(out),
        "pages": pages,
        "size_bytes": out.stat().st_size if out.exists() else 0,
        "annotated_screenshots": annotated_count,
        "screenshots_omitted": screenshots_omitted,
    }


def _page_count(path: Path) -> int | None:
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(path)).pages)
    except Exception:
        try:
            data = path.read_bytes()
            return max(1, data.count(b"/Type /Page") - data.count(b"/Type /Pages"))
        except Exception:
            return None


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _deduction_rows(
    breakdown: Any, *, lang: str = "en",
    load_measured: bool = False,
) -> tuple[list[tuple[str, str, float, Any, float | None]],
           list[str]]:
    """Structured score deductions + plain notes, localized.

    Flattens scoring.py's breakdown ({health|clarity: {deductions:
    {category: {findings, deduction, cap}}, total_deduction}, load:
    {...}}); partial/older shapes never crash. Returns
    ([(score, category, deduction, count, cap)], [note, ...]).
    """
    strings = i18n.strings_for(lang)
    rows: list[tuple[str, str, float, Any, float | None]] = []
    notes: list[str] = []
    if not isinstance(breakdown, dict):
        return rows, notes
    if breakdown.get("withheld"):
        reason = breakdown.get("withheld_reason") \
            or "site blocked the audit"
        if strings.is_arabic:
            reason = i18n.reason_plain_ar(
                str(breakdown.get("withheld_reason") or "")) \
                if breakdown.get("withheld_reason") else \
                "حظر الموقع التدقيق"
        notes.append(strings.t("scores_withheld", reason=reason))
        return rows, notes
    for score_name in ("health", "clarity"):
        section = breakdown.get(score_name)
        if not isinstance(section, dict):
            continue
        deductions = section.get("deductions")
        if not isinstance(deductions, dict):
            deductions = {
                k: v for k, v in section.items()
                if k not in ("total_deduction", "deductions")
            }
        for category, detail in deductions.items():
            if isinstance(detail, dict):
                deduction = _safe_float(
                    detail.get("deduction", detail.get("total")))
                count = detail.get("findings", detail.get("count", 0))
                if not isinstance(count, (int, float)):
                    count = "?"
                cap = _safe_float(detail.get("cap"))
                if deduction:
                    rows.append((score_name, str(category),
                                 deduction, count, cap))
            elif isinstance(detail, (int, float)) and detail:
                rows.append((score_name, str(category),
                             float(detail), None, None))
    load_detail = breakdown.get("load")
    if isinstance(load_detail, dict):
        if load_detail.get("tested") is False:
            notes.append(strings.t(
                "load_measured_note" if load_measured
                else "load_unmeasured_note"))
        # The load deduction already appears under health.deductions;
        # only add the context line, not a second deduction.
        if load_detail.get("breaking_point_vus") is not None:
            notes.append(strings.t(
                "load_breaking_line",
                vus=load_detail["breaking_point_vus"],
                max_vus=load_detail.get("max_vus_tested")))
    return rows, notes


def _breakdown_lines(breakdown: Any, *,
                     load_measured: bool = False,
                     lang: str = "en") -> list[str]:
    """Human lines for the score breakdown, in the report language
    (English wording unchanged from the original report)."""
    strings = i18n.strings_for(lang)
    rows, notes = _deduction_rows(
        breakdown, lang=lang, load_measured=load_measured)
    lines: list[str] = []
    for score_name, category, deduction, count, cap in rows:
        score = i18n.score_name_label(lang, score_name)
        category_text = i18n.category_label(lang, category)
        if count is None:
            lines.append(strings.t(
                "deduction_plain", score=score,
                deduction=f"{deduction:g}", category=category_text))
        else:
            cap_note = strings.t("deduction_cap", cap=f"{cap:g}") \
                if cap else ""
            lines.append(strings.t(
                "deduction_line", score=score,
                deduction=f"{deduction:g}", category=category_text,
                count=count, cap=cap_note))
    return lines + notes


def _evidence_lines(evidence: dict[str, Any]) -> list[str]:
    lines = []
    instance_count = evidence.get("instance_count")
    if isinstance(instance_count, int) and instance_count > 1:
        pages = evidence.get("pages") or []
        lines.append(
            f"instances: {instance_count} occurrence(s) on "
            f"{evidence.get('page_count') or len(pages) or 1} page(s)"
            + (f" — {', '.join(str(u) for u in pages[:6])}"
               if pages else ""))
        for inst in (evidence.get("instances") or [])[:8]:
            if not isinstance(inst, dict):
                continue
            bits = [str(inst.get("page_url") or "")]
            if inst.get("selector"):
                bits.append(str(inst["selector"]))
            if inst.get("viewport"):
                bits.append(f"({inst['viewport']})")
            if inst.get("text"):
                bits.append(f"\u201c{inst['text']}\u201d")
            lines.append("instance: " + " ".join(b for b in bits if b))
        if evidence.get("instances_truncated"):
            lines.append(
                f"instances: +{evidence['instances_truncated']} more "
                "not listed")
    for key, value in list(evidence.items())[:9]:
        if key in ("bbox", "bboxes", "page_url", "instances", "pages",
                   "instance_count", "page_count",
                   "instances_truncated"):
            continue
        rendered = value if isinstance(value, str) else _compact(value)
        lines.append(f"{key}: {str(rendered)[:280]}")
    return lines


def _compact(value: Any) -> str:
    import json

    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _finding_image(
    finding: dict[str, Any],
    *,
    index: int,
    storage_root: Path | None,
    annotate_dir: Path,
) -> Path | None:
    """Annotated copy if possible; contained original as fallback."""
    source = _contained_screenshot(
        finding.get("annotated_screenshot_path")
        or finding.get("screenshot_path"),
        storage_root,
    )
    if source is None:
        # Annotated path may be stale; try the raw screenshot too.
        source = _contained_screenshot(
            finding.get("screenshot_path"), storage_root)
    if source is None:
        return None
    if finding.get("annotated_screenshot_path") and \
            str(source) == str(finding.get("annotated_screenshot_path")):
        # Pre-annotated frames may be full-size PNGs; embed a
        # capped JPEG copy instead of the original bytes.
        return _embed_copy(source, annotate_dir, index=index) or source
    view = dict(finding)
    view["screenshot_path"] = str(source)
    annotated = annotate_finding(view, annotate_dir, index=index)
    return annotated or _embed_copy(source, annotate_dir,
                                    index=index) or source


def _embed_copy(source: Path, annotate_dir: Path,
                *, index: int) -> Path | None:
    """Capped JPEG copy for embedding (max width / quality)."""
    try:
        from PIL import Image as PILImage

        annotate_dir.mkdir(parents=True, exist_ok=True)
        dest = annotate_dir / f"embed-{index:02d}.jpg"
        with PILImage.open(source) as img:
            image = img.convert("RGB")
        if image.width > EMBED_MAX_WIDTH:
            ratio = EMBED_MAX_WIDTH / image.width
            image = image.resize(
                (EMBED_MAX_WIDTH, max(1, int(image.height * ratio))))
        image.save(dest, format="JPEG",
                   quality=EMBED_JPEG_QUALITY, optimize=True)
        return dest
    except Exception:
        return None
