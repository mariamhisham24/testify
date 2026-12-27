"""DOM snapshot extraction and pure page-analysis helpers.

``extract_snapshot`` runs one ``page.evaluate`` that returns a bounded,
JSON-serialisable picture of the page: interactive elements with
accessible names and bounding boxes, form fields, images, text samples
with computed colours (for contrast math), overflow facts and
dir/lang. Everything after extraction is pure Python over dataclasses,
so the analysis rules (contrast ratio, vague labels EN+AR, duplicate
CTAs, dead-control candidates, overflow) are unit-testable without a
browser and deterministic in production.

Privacy/bounds: body text is sampled (<= 4000 chars) only to detect
Arabic content and corruption markers; findings carry short snippets
and facts, never page dumps. Element lists are capped in the JS.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.engine.classify import normalize_text

MAX_ELEMENTS = 500
MAX_TEXT_SAMPLES = 300
MAX_IMAGES = 200
MAX_FIELDS = 100

_SNAPSHOT_JS = r"""
() => {
  const MAX_EL = 500, MAX_TXT = 300, MAX_IMG = 200, MAX_FLD = 100;
  const esc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : s;
  function selectorFor(el) {
    if (el.id) return '#' + esc(el.id);
    const tid = el.getAttribute('data-testid');
    if (tid) return '[data-testid="' + tid.replace(/"/g, '\\"') + '"]';
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 5) {
      let part = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (parent) {
        const sibs = Array.from(parent.children).filter(c => c.tagName === node.tagName);
        if (sibs.length > 1) part += ':nth-of-type(' + (sibs.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      if (node.id) { parts[0] = '#' + esc(node.id); break; }
      node = parent;
    }
    return parts.join(' > ');
  }
  function accessibleName(el) {
    const aria = el.getAttribute('aria-label');
    if (aria && aria.trim()) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      const t = labelledby.split(/\s+/).map(id => {
        const n = document.getElementById(id);
        return n ? (n.innerText || n.textContent || '') : '';
      }).join(' ').trim();
      if (t) return t;
    }
    if (el.id) {
      const lab = document.querySelector('label[for="' + esc(el.id) + '"]');
      if (lab && lab.innerText.trim()) return lab.innerText.trim();
    }
    const wrap = el.closest('label');
    if (wrap && wrap.innerText.trim()) return wrap.innerText.trim();
    if (el.tagName === 'IMG' && el.alt) return el.alt.trim();
    if (el.tagName === 'INPUT' && ['submit','button','reset'].includes((el.type||'').toLowerCase()) && el.value)
      return el.value.trim();
    const txt = (el.innerText || '').trim().replace(/\s+/g, ' ');
    if (txt) return txt.slice(0, 200);
    return (el.getAttribute('title') || el.getAttribute('placeholder') || '').trim();
  }
  function box(el) {
    const r = el.getBoundingClientRect();
    return {x: r.x, y: r.y, width: r.width, height: r.height,
            right: r.right, bottom: r.bottom};
  }
  function visible(el) {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' &&
           parseFloat(s.opacity || '1') > 0 && r.width > 0 && r.height > 0;
  }
  function effectiveBg(el) {
    let node = el;
    while (node && node.nodeType === 1) {
      const bg = getComputedStyle(node).backgroundColor;
      if (bg && bg !== 'transparent' && !/rgba\(\s*\d+,\s*\d+,\s*\d+,\s*0\s*\)/.test(bg))
        return bg;
      node = node.parentElement;
    }
    return 'rgb(255, 255, 255)';
  }

  const interactiveSel = 'a[href], button, input, select, textarea, summary,' +
    ' [role="button"], [role="link"], [role="tab"], [onclick]';
  const elements = Array.from(document.querySelectorAll(interactiveSel))
    .slice(0, MAX_EL).map(el => {
      const form = el.form || el.closest('form');
      return {
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute('role') || '',
        name: accessibleName(el),
        text: (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 200),
        href: el.getAttribute('href') || '',
        type: (el.getAttribute('type') || (el.tagName === 'BUTTON' ? 'submit' : '')).toLowerCase(),
        selector: selectorFor(el),
        box: box(el),
        visible: visible(el),
        disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
        in_form: !!form,
        form_action: form ? (form.getAttribute('action') || location.pathname) : '',
        form_method: form ? (form.getAttribute('method') || 'get').toLowerCase() : '',
        aria_haspopup: el.getAttribute('aria-haspopup') || '',
        aria_expanded: el.getAttribute('aria-expanded') || '',
        aria_controls: el.getAttribute('aria-controls') || '',
        display: getComputedStyle(el).display || '',
        in_text_block: !!el.closest('p, li, td, th, figcaption, blockquote'),
        region: (() => {
          const r = el.closest('header, footer, nav, main, aside,' +
            ' [role="banner"], [role="contentinfo"],' +
            ' [role="navigation"], [role="main"], [role="complementary"]');
          if (!r) return '';
          const role = (r.getAttribute('role') || '').toLowerCase();
          if (role === 'banner') return 'header';
          if (role === 'contentinfo') return 'footer';
          if (role === 'navigation') return 'nav';
          if (role === 'complementary') return 'aside';
          if (role === 'main') return 'main';
          return r.tagName.toLowerCase();
        })(),
      };
    });

  const fields = Array.from(document.querySelectorAll('input, select, textarea'))
    .slice(0, MAX_FLD).map(el => ({
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute('type') || 'text').toLowerCase(),
      name: el.getAttribute('name') || '',
      label: accessibleName(el),
      placeholder: el.getAttribute('placeholder') || '',
      required: !!el.required || el.getAttribute('aria-required') === 'true',
      selector: selectorFor(el),
      visible: visible(el),
      min: el.getAttribute('min') || '',
      max: el.getAttribute('max') || '',
      pattern: el.getAttribute('pattern') || '',
      in_form: !!(el.form || el.closest('form')),
      box: box(el),
    }));

  const images = Array.from(document.querySelectorAll('img')).slice(0, MAX_IMG)
    .map(el => ({
      selector: selectorFor(el),
      alt: el.hasAttribute('alt') ? el.getAttribute('alt') : null,
      src_path: (() => { try { return new URL(el.src, location.href).pathname; }
                         catch (e) { return ''; } })(),
      visible: visible(el),
      box: box(el),
    }));

  const textSamples = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  let node;
  while ((node = walker.nextNode()) && textSamples.length < MAX_TXT) {
    const direct = Array.from(node.childNodes)
      .filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ').trim();
    if (!direct || direct.length < 2) continue;
    if (!visible(node)) continue;
    const s = getComputedStyle(node);
    textSamples.push({
      selector: selectorFor(node),
      text: direct.slice(0, 120),
      color: s.color,
      background: effectiveBg(node),
      font_size_px: parseFloat(s.fontSize) || 16,
      font_weight: parseInt(s.fontWeight, 10) || 400,
      box: box(node),
    });
  }

  const headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
    .filter(el => visible(el)).slice(0, 60).map(el => ({
      level: parseInt(el.tagName.slice(1), 10),
      selector: selectorFor(el),
      text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 80),
    }));

  const idCounts = {};
  document.querySelectorAll('[id]').forEach(el => {
    if (el.id) idCounts[el.id] = (idCounts[el.id] || 0) + 1;
  });
  const duplicateIds = Object.entries(idCounts)
    .filter(([, n]) => n > 1).slice(0, 20).map(([id, n]) => ({
      id, count: n,
      selectors: Array.from(document.querySelectorAll('#' + esc(id)))
        .slice(0, 5).map(el => selectorFor(el)),
    }));

  const truncated = [];
  document.querySelectorAll('button, a, span, div, p, li, td, th, label, h1, h2, h3, h4')
    .forEach(el => {
      if (truncated.length >= 20 || !visible(el)) return;
      const st = getComputedStyle(el);
      if (!['hidden', 'clip'].includes(st.overflowX) &&
          st.textOverflow !== 'ellipsis') return;
      if (el.scrollWidth <= el.clientWidth + 4 || el.clientWidth < 24) return;
      const txt = (el.innerText || '').trim().replace(/\s+/g, ' ');
      if (txt.length < 12 || el.getAttribute('title')) return;
      // Only the innermost truncated box: a clipped parent whose
      // child is equally clipped is one issue, not two.
      if (Array.from(el.children).some(c =>
          c.scrollWidth > c.clientWidth + 4 &&
          ['hidden', 'clip'].includes(getComputedStyle(c).overflowX))) return;
      truncated.push({
        selector: selectorFor(el), text: txt.slice(0, 100),
        client_width: el.clientWidth, scroll_width: el.scrollWidth,
        box: box(el),
      });
    });

  const bidiCandidates = [];
  const phoneRe = /(\+\d{1,3}[\s-]?)?(\(?\d{2,4}\)?[\s-]){2,}\d{3,4}/;
  const dateRe = /\b\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}\b/;
  const walker2 = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  let bnode;
  while ((bnode = walker2.nextNode()) && bidiCandidates.length < 20) {
    const direct = Array.from(bnode.childNodes)
      .filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ').trim();
    if (!direct || !visible(bnode)) continue;
    const kind = phoneRe.test(direct) ? 'phone'
      : (dateRe.test(direct) ? 'date' : '');
    if (!kind) continue;
    const st = getComputedStyle(bnode);
    bidiCandidates.push({
      selector: selectorFor(bnode), text: direct.slice(0, 100), kind,
      direction: st.direction || '', unicode_bidi: st.unicodeBidi || '',
      // Tag/display matter: browsers compute unicode-bidi: isolate
      // for block boxes by default, which does NOT isolate the
      // number inside the paragraph. Only an inline wrapper around
      // the number itself (bdi / span dir=ltr / isolate) does.
      tag: bnode.tagName.toLowerCase(), display: st.display || '',
      box: box(bnode),
    });
  }

  const doc = document.documentElement;
  return {
    url: location.href,
    title: document.title || '',
    lang: doc.getAttribute('lang') || '',
    dir: (doc.getAttribute('dir') || getComputedStyle(doc).direction || '').toLowerCase(),
    viewport_width: window.innerWidth,
    viewport_height: window.innerHeight,
    scroll_width: Math.max(doc.scrollWidth, document.body ? document.body.scrollWidth : 0),
    client_width: doc.clientWidth,
    body_text_sample: (document.body ? document.body.innerText : '').slice(0, 4000),
    h1_count: document.querySelectorAll('h1').length,
    has_meta_viewport: !!document.querySelector('meta[name="viewport"]'),
    meta_viewport_content: (document.querySelector('meta[name="viewport"]') || {}).content || '',
    elements, fields, images, text_samples: textSamples,
    headings, duplicate_ids: duplicateIds, truncated,
    bidi_candidates: bidiCandidates,
  };
}
"""


@dataclass(frozen=True)
class BoundingBox:
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    right: float = 0.0
    bottom: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BoundingBox":
        data = data or {}
        return cls(**{k: float(data.get(k) or 0) for k in
                      ("x", "y", "width", "height", "right", "bottom")})

    def to_dict(self) -> dict[str, float]:
        return {k: round(getattr(self, k), 1) for k in
                ("x", "y", "width", "height", "right", "bottom")}


@dataclass(frozen=True)
class InteractiveElement:
    tag: str
    selector: str
    name: str = ""
    text: str = ""
    role: str = ""
    href: str = ""
    type: str = ""
    box: BoundingBox = field(default_factory=BoundingBox)
    visible: bool = True
    disabled: bool = False
    in_form: bool = False
    form_action: str = ""
    form_method: str = ""
    aria_haspopup: str = ""
    aria_expanded: str = ""
    aria_controls: str = ""
    display: str = ""
    in_text_block: bool = False
    # Landmark region the control lives in: header | footer | nav |
    # main | aside | "" (unknown / none). Duplicate-CTA precision
    # depends on it: the same label in header nav and footer is
    # normal site chrome, not a competing CTA.
    region: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InteractiveElement":
        return cls(
            tag=str(data.get("tag") or ""),
            selector=str(data.get("selector") or ""),
            name=str(data.get("name") or ""),
            text=str(data.get("text") or ""),
            role=str(data.get("role") or ""),
            href=str(data.get("href") or ""),
            type=str(data.get("type") or ""),
            box=BoundingBox.from_dict(data.get("box")),
            visible=bool(data.get("visible", True)),
            disabled=bool(data.get("disabled", False)),
            in_form=bool(data.get("in_form", False)),
            form_action=str(data.get("form_action") or ""),
            form_method=str(data.get("form_method") or ""),
            aria_haspopup=str(data.get("aria_haspopup") or ""),
            aria_expanded=str(data.get("aria_expanded") or ""),
            aria_controls=str(data.get("aria_controls") or ""),
            display=str(data.get("display") or ""),
            in_text_block=bool(data.get("in_text_block", False)),
            region=str(data.get("region") or "").lower(),
        )


@dataclass(frozen=True)
class FormField:
    tag: str
    selector: str
    type: str = "text"
    name: str = ""
    label: str = ""
    placeholder: str = ""
    required: bool = False
    visible: bool = True
    min: str = ""
    max: str = ""
    pattern: str = ""
    in_form: bool = False
    box: BoundingBox = field(default_factory=BoundingBox)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FormField":
        return cls(
            tag=str(data.get("tag") or ""),
            selector=str(data.get("selector") or ""),
            type=str(data.get("type") or "text"),
            name=str(data.get("name") or ""),
            label=str(data.get("label") or ""),
            placeholder=str(data.get("placeholder") or ""),
            required=bool(data.get("required", False)),
            visible=bool(data.get("visible", True)),
            min=str(data.get("min") or ""),
            max=str(data.get("max") or ""),
            pattern=str(data.get("pattern") or ""),
            in_form=bool(data.get("in_form", False)),
            box=BoundingBox.from_dict(data.get("box")),
        )


@dataclass(frozen=True)
class ImageInfo:
    selector: str
    alt: str | None = None
    src_path: str = ""
    visible: bool = True
    box: BoundingBox = field(default_factory=BoundingBox)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ImageInfo":
        alt = data.get("alt")
        return cls(
            selector=str(data.get("selector") or ""),
            alt=None if alt is None else str(alt),
            src_path=str(data.get("src_path") or ""),
            visible=bool(data.get("visible", True)),
            box=BoundingBox.from_dict(data.get("box")),
        )


@dataclass(frozen=True)
class TextSample:
    selector: str
    text: str
    color: str = ""
    background: str = ""
    font_size_px: float = 16.0
    font_weight: int = 400
    box: BoundingBox = field(default_factory=BoundingBox)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TextSample":
        return cls(
            selector=str(data.get("selector") or ""),
            text=str(data.get("text") or ""),
            color=str(data.get("color") or ""),
            background=str(data.get("background") or ""),
            font_size_px=float(data.get("font_size_px") or 16),
            font_weight=int(data.get("font_weight") or 400),
            box=BoundingBox.from_dict(data.get("box")),
        )


@dataclass(frozen=True)
class HeadingInfo:
    level: int
    selector: str = ""
    text: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HeadingInfo":
        return cls(level=int(data.get("level") or 0),
                   selector=str(data.get("selector") or ""),
                   text=str(data.get("text") or "")[:80])


@dataclass(frozen=True)
class DuplicateId:
    id: str
    count: int = 2
    selectors: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DuplicateId":
        return cls(id=str(data.get("id") or ""),
                   count=int(data.get("count") or 2),
                   selectors=tuple(str(x) for x in (data.get("selectors") or [])[:5]))


@dataclass(frozen=True)
class TruncatedText:
    selector: str
    text: str = ""
    client_width: int = 0
    scroll_width: int = 0
    box: BoundingBox = field(default_factory=BoundingBox)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TruncatedText":
        return cls(selector=str(data.get("selector") or ""),
                   text=str(data.get("text") or "")[:100],
                   client_width=int(data.get("client_width") or 0),
                   scroll_width=int(data.get("scroll_width") or 0),
                   box=BoundingBox.from_dict(data.get("box")))


@dataclass(frozen=True)
class BidiCandidate:
    selector: str
    text: str = ""
    kind: str = ""  # phone | date
    direction: str = ""
    unicode_bidi: str = ""
    tag: str = ""
    display: str = ""
    box: BoundingBox = field(default_factory=BoundingBox)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BidiCandidate":
        return cls(selector=str(data.get("selector") or ""),
                   text=str(data.get("text") or "")[:100],
                   kind=str(data.get("kind") or ""),
                   direction=str(data.get("direction") or "").lower(),
                   unicode_bidi=str(data.get("unicode_bidi") or "").lower(),
                   tag=str(data.get("tag") or "").lower(),
                   display=str(data.get("display") or "").lower(),
                   box=BoundingBox.from_dict(data.get("box")))


_ARABIC_RE = re.compile(r"[؀-ۿ]")


@dataclass(frozen=True)
class PageSnapshot:
    url: str = ""
    title: str = ""
    lang: str = ""
    dir: str = ""
    viewport_width: int = 0
    viewport_height: int = 0
    scroll_width: int = 0
    client_width: int = 0
    body_text_sample: str = ""
    # None = unknown (snapshot taken before these facts existed);
    # checks that need them stay silent rather than guessing.
    h1_count: int | None = None
    has_meta_viewport: bool | None = None
    meta_viewport_content: str = ""
    elements: tuple[InteractiveElement, ...] = ()
    fields: tuple[FormField, ...] = ()
    images: tuple[ImageInfo, ...] = ()
    text_samples: tuple[TextSample, ...] = ()
    headings: tuple[HeadingInfo, ...] = ()
    duplicate_ids: tuple[DuplicateId, ...] = ()
    truncated: tuple[TruncatedText, ...] = ()
    bidi_candidates: tuple[BidiCandidate, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PageSnapshot":
        return cls(
            url=str(data.get("url") or ""),
            title=str(data.get("title") or ""),
            lang=str(data.get("lang") or ""),
            dir=str(data.get("dir") or "").lower(),
            viewport_width=int(data.get("viewport_width") or 0),
            viewport_height=int(data.get("viewport_height") or 0),
            scroll_width=int(data.get("scroll_width") or 0),
            client_width=int(data.get("client_width") or 0),
            body_text_sample=str(data.get("body_text_sample") or "")[:4000],
            h1_count=(int(data["h1_count"]) if data.get("h1_count") is not None else None),
            has_meta_viewport=(bool(data["has_meta_viewport"])
                               if data.get("has_meta_viewport") is not None else None),
            meta_viewport_content=str(data.get("meta_viewport_content") or "")[:200],
            elements=tuple(InteractiveElement.from_dict(e)
                           for e in (data.get("elements") or [])[:MAX_ELEMENTS]),
            fields=tuple(FormField.from_dict(f)
                         for f in (data.get("fields") or [])[:MAX_FIELDS]),
            images=tuple(ImageInfo.from_dict(i)
                         for i in (data.get("images") or [])[:MAX_IMAGES]),
            text_samples=tuple(TextSample.from_dict(t)
                               for t in (data.get("text_samples") or [])[:MAX_TEXT_SAMPLES]),
            headings=tuple(HeadingInfo.from_dict(h)
                           for h in (data.get("headings") or [])[:60]),
            duplicate_ids=tuple(DuplicateId.from_dict(d)
                                for d in (data.get("duplicate_ids") or [])[:20]),
            truncated=tuple(TruncatedText.from_dict(t)
                            for t in (data.get("truncated") or [])[:20]),
            bidi_candidates=tuple(BidiCandidate.from_dict(b)
                                  for b in (data.get("bidi_candidates") or [])[:20]),
        )

    @property
    def has_horizontal_overflow(self) -> bool:
        # 1px tolerance for sub-pixel rounding / scrollbar differences.
        return self.scroll_width > self.client_width + 1

    @property
    def overflow_px(self) -> int:
        return max(0, self.scroll_width - self.client_width)

    @property
    def has_arabic_text(self) -> bool:
        return bool(_ARABIC_RE.search(self.body_text_sample))

    @property
    def is_rtl(self) -> bool:
        return self.dir == "rtl"


async def extract_snapshot(page: Any) -> PageSnapshot:
    """Run the snapshot script in a Playwright page (duck-typed)."""
    data = await page.evaluate(_SNAPSHOT_JS)
    return PageSnapshot.from_dict(data or {})


# ---------------------------------------------------------------------------
# Pure analysis helpers
# ---------------------------------------------------------------------------

_RGB_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})"
    r"(?:\s*,\s*([\d.]+))?\s*\)"
)
_HEX_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$")


def parse_color(value: str | None) -> tuple[int, int, int] | None:
    """Parse rgb()/rgba()/#rgb/#rrggbb. Fully transparent -> None."""
    if not value:
        return None
    text = value.strip().lower()
    if text == "transparent":
        return None
    match = _RGB_RE.match(text)
    if match:
        if match.group(4) is not None and float(match.group(4)) == 0:
            return None
        return tuple(min(255, int(match.group(i))) for i in (1, 2, 3))  # type: ignore[return-value]
    match = _HEX_RE.match(text)
    if match:
        hexpart = match.group(1)
        if len(hexpart) == 3:
            hexpart = "".join(c * 2 for c in hexpart)
        return tuple(int(hexpart[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    return None


def _linear_channel(channel: int) -> float:
    srgb = channel / 255.0
    return srgb / 12.6 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = (_linear_channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground: str, background: str) -> float | None:
    """WCAG contrast ratio, or None when either colour is unparseable."""
    fg, bg = parse_color(foreground), parse_color(background)
    if fg is None or bg is None:
        return None
    lum_fg, lum_bg = relative_luminance(fg), relative_luminance(bg)
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


def required_contrast(sample: TextSample) -> float:
    """WCAG 2.2 AA: 4.5:1 normal text, 3:1 large text."""
    large = sample.font_size_px >= 24 or (
        sample.font_size_px >= 18.66 and sample.font_weight >= 700
    )
    return 3.0 if large else 4.5


def is_low_contrast(sample: TextSample) -> bool:
    ratio = contrast_ratio(sample.color, sample.background)
    return ratio is not None and ratio < required_contrast(sample)


_VAGUE_LABELS = frozenset({
    "click here", "here", "submit", "ok", "go", "more", "link",
    "اضغط هنا", "انقر هنا", "هنا", "ارسال", "موافق", "المزيد",
})


def is_vague_label(label: str | None) -> bool:
    """True for labels that tell the user nothing about the outcome.

    "Submit" alone is vague (submit what?); "Submit order" is not.
    Arabic equivalents included; comparison is on the whole label.
    """
    return normalize_text(label) in {normalize_text(v) for v in _VAGUE_LABELS}


# Repeated per-item actions (one per product card / row) are not
# redundant CTAs; excluding them keeps precision on real catalogues.
_REPEATABLE_LABELS = frozenset({
    "add to cart", "اضف الي السله", "view", "details", "view details",
    "التفاصيل", "edit", "تعديل", "read more", "learn more",
})


_CTA_DISPLAYS = frozenset(
    {"inline-block", "block", "flex", "inline-flex", "grid", "inline-grid"})
# Region pairs whose repetition is normal site chrome, never a
# competing-CTA bug: the same label in the header nav and again in
# the footer (example-store.test: الأسعار / المميزات / كيف تعمل in both)
# is how sites are built. Header-vs-hero/main still counts — that
# is the Broken Store's seeded duplicate Sign Up.
_NON_COMPETING_REGION_PAIRS = frozenset({
    frozenset({"header", "footer"}),
    frozenset({"nav", "footer"}),
})


def _region_of(el: InteractiveElement) -> str:
    """Landmark region, falling back to selector path segments for
    snapshots taken before region extraction existed."""
    if el.region in ("header", "footer", "nav", "main", "aside"):
        return el.region
    for segment in re.split(r"[\s>]+", el.selector or ""):
        tag = re.split(r"[.#:\[]", segment, maxsplit=1)[0].lower()
        if tag in ("header", "footer", "nav", "main", "aside"):
            return tag
    return ""


def _is_true_cta(el: InteractiveElement) -> bool:
    """A primary action, not a plain navigation/text link.

    Buttons and button-role controls always qualify. Anchors only
    qualify when styled as buttons (buttonish display) outside
    nav/footer chrome — footer link lists are commonly display:block
    and are navigation, not CTAs, however they are styled. An anchor
    with unknown display (pre-extraction snapshot) does not qualify:
    precision over recall for this heuristic.
    """
    if el.in_text_block:
        return False
    if el.tag == "button" or el.role == "button":
        return True
    if el.tag == "input" and el.type in ("submit", "button", "image"):
        return True
    if el.tag == "a" or el.role == "link":
        if _region_of(el) in ("nav", "footer"):
            return False
        return el.display in _CTA_DISPLAYS
    return False


def _competing(a: InteractiveElement, b: InteractiveElement,
               viewport_height: float) -> bool:
    """Two same-label CTAs compete only if a user can see both at
    once: not a header/nav-vs-footer chrome pair, and within one
    viewport height of each other vertically (some scroll position
    shows both). Boxes are viewport-relative at scroll 0, so the
    vertical distance is the scroll distance between them."""
    pair = frozenset({_region_of(a), _region_of(b)})
    if len(pair) == 2 and pair in _NON_COMPETING_REGION_PAIRS:
        return False
    height = viewport_height if viewport_height and viewport_height > 0 else 900
    return abs(a.box.y - b.box.y) < height


def duplicate_cta_groups(
    elements: tuple[InteractiveElement, ...] | list[InteractiveElement],
    *,
    viewport_height: float = 900,
) -> list[tuple[str, list[InteractiveElement]]]:
    """Same-label true CTAs competing in one view (>= 2).

    Plain navigation links never qualify (see ``_is_true_cta``),
    header/nav-vs-footer repetition is normal chrome, and CTAs a
    full viewport apart do not compete. Per-item card actions
    (Add to Cart x N) are excluded as legitimate repetition. The
    returned cluster is the largest set competing with one anchor,
    so a header+hero duplicate is reported without dragging the
    footer instance into the count.
    """
    # Same label + same action kind/target only. A header "Sign in"
    # LINK (navigates to /login) and the login form's "Sign in"
    # SUBMIT button do different things; grouping them was a
    # self-scan false positive. Two same-label buttons, or two
    # same-label links to the same href, genuinely compete.
    groups: dict[tuple[str, str], list[InteractiveElement]] = {}
    for el in elements:
        if not el.visible or el.disabled or not _is_true_cta(el):
            continue
        label = normalize_text(el.name or el.text)
        if not label or label in {normalize_text(v) for v in _REPEATABLE_LABELS}:
            continue
        if el.tag == "a" or el.role == "link":
            action_key = f"href:{(el.href or '').split('#')[0]}"
        else:
            action_key = "button"
        groups.setdefault((label, action_key), []).append(el)
    result: list[tuple[str, list[InteractiveElement]]] = []
    for (label, _action_key), els in groups.items():
        if len(els) < 2:
            continue
        best: list[InteractiveElement] = []
        for anchor in els:
            cluster = [anchor] + [
                el for el in els
                if el is not anchor and _competing(anchor, el, viewport_height)
            ]
            if len(cluster) > len(best):
                best = cluster
        if len(best) >= 2:
            result.append((label, best))
    return result


def dead_control_candidates(
    elements: tuple[InteractiveElement, ...] | list[InteractiveElement],
) -> list[InteractiveElement]:
    """Controls with no declarative effect: type=button, no href, no
    form, no disclosure ARIA wiring. A *candidate* only — the personas
    confirm deadness by clicking (where policy allows) and observing
    that nothing changes; JS handlers are invisible to static analysis.
    """
    candidates = []
    for el in elements:
        if not el.visible or el.disabled:
            continue
        is_buttonish = el.tag == "button" or el.role == "button" or (
            el.tag == "input" and el.type in ("button", "image")
        )
        if not is_buttonish:
            continue
        # type=button inside a form still has no declarative
        # effect (the coupon button hid there); only submit
        # controls and links act by themselves.
        if el.href or el.type == "submit":
            continue
        if el.aria_haspopup or el.aria_expanded or el.aria_controls:
            continue
        candidates.append(el)
    return candidates


def overflowing_elements(
    snapshot: PageSnapshot,
) -> list[InteractiveElement]:
    """Visible interactive elements extending past the viewport edge."""
    width = snapshot.viewport_width or snapshot.client_width
    if not width:
        return []
    return [
        el for el in snapshot.elements
        if el.visible and (el.box.right > width + 1 or el.box.x < -1)
    ]


def images_missing_alt(snapshot: PageSnapshot) -> list[ImageInfo]:
    """Visible images with no alt attribute (alt="" = decorative, ok)."""
    return [img for img in snapshot.images if img.visible and img.alt is None]


def unlabeled_fields(snapshot: PageSnapshot) -> list[FormField]:
    """Visible fields whose only name is a placeholder (or nothing)."""
    return [
        f for f in snapshot.fields
        if f.visible and f.type not in ("hidden", "submit", "button")
        and not f.label.strip()
    ]


#: Mobile tap-target floor. WCAG 2.2 SC 2.5.8 (AA) requires 24px,
#: SC 2.5.5 (AAA) and Apple HIG ask ~44px; 40px is the practical
#: floor below which real thumbs miss. Aggregated per page (below)
#: so one small-button template is one finding, not forty.
MIN_TAP_TARGET_PX = 40
_BUTTONISH_DISPLAYS = frozenset(
    {"inline-block", "block", "flex", "inline-flex", "grid", "inline-grid"})


def small_tap_targets(
    snapshot: PageSnapshot,
) -> list[InteractiveElement]:
    """Visible primary controls smaller than 40px on a mobile viewport.

    Inline text links inside paragraphs/lists/table cells are exempt
    (WCAG target-size exception for inline targets, and flagging
    every footer link would drown the signal). Checkboxes/radios are
    exempt: their label is the real target. Only the first ~3
    viewport-heights are judged — far-below-fold boxes at scroll 0
    are still measurable, but a 40-screen catalogue should not be
    judged by its tail.
    """
    width = snapshot.viewport_width or snapshot.client_width
    if not width or width > 480:
        return []
    max_y = (snapshot.viewport_height or 844) * 3
    targets = []
    for el in snapshot.elements:
        if not el.visible or el.disabled or el.in_text_block:
            continue
        if el.tag == "input" and el.type in (
                "checkbox", "radio", "hidden", "file", "range", "color"):
            continue
        is_primary = (
            el.tag in ("button", "input", "select", "textarea")
            or el.role == "button"
            or (el.tag == "a" and el.display in _BUTTONISH_DISPLAYS)
        )
        if not is_primary:
            continue
        box = el.box
        if box.width <= 0 or box.height <= 0:
            continue
        if box.y > max_y or box.x >= width or box.right <= 0:
            continue
        if box.height < MIN_TAP_TARGET_PX or box.width < MIN_TAP_TARGET_PX:
            targets.append(el)
    return targets


@dataclass(frozen=True)
class DomIssue:
    kind: str  # overflow | rtl_dir | low_contrast | vague_label |
    #            duplicate_cta | dead_candidate | missing_alt |
    #            unlabeled_field | missing_h1 | missing_meta_viewport |
    #            small_tap_target
    title: str
    selector: str | None
    evidence: dict[str, Any] = field(default_factory=dict)


_PHONE_TEXT_RE = re.compile(
    r"(\+\d{1,3}[\s-]?)?(\(?\d{2,4}\)?[\s-]){2,}\d{3,4}"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b")
_INLINE_DISPLAYS = frozenset(
    {"inline", "inline-block", "inline-flex", "inline-grid"})


def _bidi_isolated(cand: BidiCandidate) -> bool:
    """True when the number itself is bidi-isolated.

    dir="ltr" (direction ltr) always counts. An inline wrapper
    (<bdi> or a span with unicode-bidi: isolate/plaintext) counts
    only when its text is essentially just the number — an inline
    isolate around a whole Arabic sentence still reverses the
    number groups inside it. Block-level isolate is the browser
    default for paragraphs and never counts on its own.
    """
    if cand.direction != "rtl":
        return True
    if cand.unicode_bidi not in ("isolate", "plaintext",
                                 "-webkit-isolate"):
        return False
    inline = cand.display in _INLINE_DISPLAYS or cand.tag in (
        "bdi", "span", "a", "b", "strong", "em", "small", "time")
    if not inline:
        return False
    remainder = _PHONE_TEXT_RE.sub("", cand.text or "")
    return len(re.sub(r"[^0-9A-Za-z؀-ۿ]", "", remainder)) <= 2


def analyze_snapshot(snapshot: PageSnapshot) -> list[DomIssue]:
    """Deterministic static checks over one snapshot (Phase 5 audit
    core, reused by personas). No clicking, no guessing: every issue
    here is a measurable fact about the DOM."""
    issues: list[DomIssue] = []

    if snapshot.has_horizontal_overflow:
        offenders = overflowing_elements(snapshot)
        issues.append(DomIssue(
            kind="overflow",
            title=f"Horizontal overflow of {snapshot.overflow_px}px "
                  f"at {snapshot.viewport_width}px viewport",
            selector=offenders[0].selector if offenders else None,
            evidence={
                "overflow_px": snapshot.overflow_px,
                "scroll_width": snapshot.scroll_width,
                "client_width": snapshot.client_width,
                "dir": snapshot.dir,
                "offending_selectors": [e.selector for e in offenders[:10]],
                # First offender's box lets the report draw a real
                # red box instead of a banner (Phase 6 annotation).
                "bbox": offenders[0].box.to_dict() if offenders else None,
                "bboxes": [e.box.to_dict() for e in offenders[:5]],
            },
        ))

    if snapshot.has_arabic_text and not snapshot.is_rtl:
        issues.append(DomIssue(
            kind="rtl_dir",
            title="Arabic content rendered without dir=\"rtl\"",
            selector="html",
            evidence={"lang": snapshot.lang, "dir": snapshot.dir or "(unset)"},
        ))

    for sample in snapshot.text_samples:
        ratio = contrast_ratio(sample.color, sample.background)
        if ratio is not None and ratio < required_contrast(sample):
            issues.append(DomIssue(
                kind="low_contrast",
                title=f"Text contrast {ratio:.2f}:1 below WCAG "
                      f"{required_contrast(sample):.1f}:1 minimum",
                selector=sample.selector,
                evidence={
                    "ratio": round(ratio, 2),
                    "required": required_contrast(sample),
                    "color": sample.color,
                    "background": sample.background,
                    "font_size_px": sample.font_size_px,
                    "text_snippet": sample.text[:80],
                    "bbox": sample.box.to_dict(),
                },
            ))

    for el in snapshot.elements:
        if el.visible and not el.disabled and is_vague_label(el.name or el.text):
            issues.append(DomIssue(
                kind="vague_label",
                title=f"Vague control label: {(el.name or el.text)!r}",
                selector=el.selector,
                evidence={"label": (el.name or el.text)[:80], "tag": el.tag,
                          "bbox": el.box.to_dict()},
            ))

    for label, els in duplicate_cta_groups(
            snapshot.elements,
            viewport_height=snapshot.viewport_height or 900):
        issues.append(DomIssue(
            kind="duplicate_cta",
            title=f"Duplicate CTA {label!r} appears {len(els)} times",
            selector=els[0].selector,
            evidence={
                "label": label,
                "count": len(els),
                "selectors": [e.selector for e in els[:10]],
                "regions": [_region_of(e) or "page" for e in els[:10]],
                "bbox": els[0].box.to_dict(),
                "bboxes": [e.box.to_dict() for e in els[:5]],
            },
        ))

    for el in dead_control_candidates(snapshot.elements):
        issues.append(DomIssue(
            kind="dead_candidate",
            title=f"Possible dead control: {(el.name or el.text or el.selector)!r} "
                  "has no href, form, or disclosure wiring",
            selector=el.selector,
            evidence={"label": (el.name or el.text)[:80], "tag": el.tag,
                      "type": el.type, "confirmed": False,
                      "bbox": el.box.to_dict()},
        ))

    for img in images_missing_alt(snapshot):
        issues.append(DomIssue(
            kind="missing_alt",
            title="Image without alt attribute",
            selector=img.selector,
            evidence={"src_path": img.src_path, "bbox": img.box.to_dict()},
        ))

    for fld in unlabeled_fields(snapshot):
        issues.append(DomIssue(
            kind="unlabeled_field",
            title=f"Form field without an accessible label "
                  f"({fld.type} input)",
            selector=fld.selector,
            evidence={"type": fld.type, "placeholder": fld.placeholder[:80],
                      "required": fld.required, "bbox": fld.box.to_dict()},
        ))

    # Missing <h1>: only on a page with real content (a near-empty
    # shell is a coverage problem, not a heading problem), and only
    # when the snapshot actually measured h1s (None = unknown).
    if snapshot.h1_count == 0 and len(snapshot.body_text_sample.strip()) >= 20:
        issues.append(DomIssue(
            kind="missing_h1",
            title="Page has no <h1> heading",
            selector=None,
            evidence={"h1_count": 0, "title": snapshot.title[:120]},
        ))

    if snapshot.has_meta_viewport is False:
        issues.append(DomIssue(
            kind="missing_meta_viewport",
            title="Missing <meta name=\"viewport\"> — page will not "
                  "scale to mobile screens",
            selector="head",
            evidence={"has_meta_viewport": False},
        ))

    for dup in snapshot.duplicate_ids:
        issues.append(DomIssue(
            kind="duplicate_id",
            title=f"Duplicate element id {dup.id!r} used {dup.count} times",
            selector=dup.selectors[0] if dup.selectors else None,
            evidence={"id": dup.id, "count": dup.count,
                      "selectors": list(dup.selectors)},
        ))

    prev_level = 0
    for heading in snapshot.headings:
        if prev_level and heading.level > prev_level + 1:
            issues.append(DomIssue(
                kind="heading_order",
                title=(f"Heading order skips from h{prev_level} to "
                       f"h{heading.level}"),
                selector=heading.selector or None,
                evidence={"from_level": prev_level,
                          "to_level": heading.level,
                          "text": heading.text},
            ))
            break  # one structural finding per page is enough
        prev_level = heading.level

    for trunc in snapshot.truncated:
        issues.append(DomIssue(
            kind="truncated_text",
            title="Text is clipped/truncated with no way to read it in full",
            selector=trunc.selector,
            evidence={"text_snippet": trunc.text,
                      "client_width": trunc.client_width,
                      "scroll_width": trunc.scroll_width,
                      "bbox": trunc.box.to_dict()},
        ))

    if snapshot.is_rtl:
        for cand in snapshot.bidi_candidates:
            # A phone/date inside RTL flow without bidi isolation
            # renders its groups in reversed visual order. Proper
            # isolation is dir="ltr" on the number's wrapper
            # (direction ltr here) or an INLINE isolate/plaintext
            # wrapper (<bdi>, span) whose text is the number itself.
            # A block box computes unicode-bidi: isolate by default
            # in browsers — that isolates the paragraph from its
            # surroundings, not the number inside it — so block-level
            # isolate must not silence this (the missed demo bug 15:
            # <p id="support-phone"> computed isolate).
            if cand.direction == "rtl" and not _bidi_isolated(cand):
                issues.append(DomIssue(
                    kind="bidi_number",
                    title=(f"{cand.kind.capitalize()} number inside RTL "
                           "text without bidi isolation (groups render "
                           "in reversed order)"),
                    selector=cand.selector,
                    evidence={"kind": "bidi_number",
                              "kind_detail": cand.kind,
                              "text_snippet": cand.text,
                              "tag": cand.tag, "display": cand.display,
                              "direction": cand.direction,
                              "unicode_bidi": cand.unicode_bidi or "normal",
                              "bbox": cand.box.to_dict()},
                ))

    tap_targets = small_tap_targets(snapshot)
    if tap_targets:
        first = tap_targets[0]
        issues.append(DomIssue(
            kind="small_tap_target",
            title=f"{len(tap_targets)} mobile tap target(s) smaller "
                  f"than {MIN_TAP_TARGET_PX}px",
            selector=None,  # aggregated: one finding per scan via dedupe
            evidence={
                "count": len(tap_targets),
                "min_px": MIN_TAP_TARGET_PX,
                "examples": [
                    {
                        "selector": el.selector,
                        "label": (el.name or el.text)[:60],
                        "width": round(el.box.width),
                        "height": round(el.box.height),
                    }
                    for el in tap_targets[:8]
                ],
                "bbox": first.box.to_dict(),
                "bboxes": [el.box.to_dict() for el in tap_targets[:5]],
            },
        ))

    return issues
