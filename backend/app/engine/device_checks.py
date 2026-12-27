"""Device-matrix + 200% text-size checks (persona variations).

Two bounded layout passes the desktop/mobile audit pair cannot see:

1. **Device matrix** — the root page at 360x740 (small phone),
   768x1024 (tablet) and 1280x800 (laptop), skipping widths the
   scan already audits. A finding fires only when the page scrolls
   sideways by more than ``SIDEWAYS_THRESHOLD_PX`` at a matrix width
   *and* no audited viewport scrolls sideways: if an audited
   viewport already breaks, the existing overflow finding (static
   audit / RTL Breaker) owns that bug and this pass stays silent
   instead of double-reporting the same responsive failure.
2. **Font scaling** — the root page at 1280x800 with the root
   font-size doubled (200% text size, WCAG 2.2 SC 1.4.4), compared
   against a 100% baseline probe in the same load. Only elements
   whose text is *newly* cut off at 200% (fixed-height boxes with
   hidden overflow that fit at 100%) are reported; elements already
   cut off at 100% belong to the truncated-text check.

Attribution is ``ux_auditor``: these are deterministic layout
measurements by the orchestrator's audit component, not a persona
discovery (same honesty rule as runtime/security checks). Both
passes run on the root page only — templates repeat across pages,
and four extra loads per page would burn the request budget on
real sites. Findings flow through the normal aggregation, scoring
(clarity) and Verified 2/2 replay: the replay re-runs the same
pass in a fresh context (see orchestrator.replay_once).

False-positive discipline:

- Sideways scroll must exceed 8px (sub-pixel rounding, scrollbar
  differences and 1-2px hairlines never fire).
- Cut-off text must exceed both an absolute floor and a fraction
  of the box (vertical: > max(8px, 25% of height); horizontal:
  > max(16px, 15% of width); ellipsis boxes stricter, and a
  ``title`` attribute excuses horizontal ellipsis only).
- Visually-hidden helpers (client box < 20px), invisible elements
  and text shorter than 4 chars are ignored; only the innermost
  cut-off box is listed, never its equally cut-off parent.
- An unpassed entry gate or a blocked page is never judged: the
  pass skips that load rather than grading the gate page.
- Root font-size is doubled from its *measured* baseline (a site
  using the 62.5% / 10px root trick is scaled to 20px, not 32px),
  and the finding only fires if the scaled root actually reached
  >= 1.8x baseline.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.engine.coverage import detect_blocked_reason
from app.engine.dom import extract_snapshot
from app.engine.runner import pass_entry_gate, sanitize_url
from app.engine.schemas import (
    LAPTOP,
    SMALL_PHONE,
    TABLET,
    Finding,
    FindingCategory,
    PersonaName,
    Severity,
    Viewport,
)

logger = logging.getLogger(__name__)

DEVICE_KIND = "device_matrix_sideways_scroll"
FONT_KIND = "font_scaling_cut_off"

#: Matrix widths, smallest first. Widths already in the scan config
#: are skipped at run time (already audited).
DEVICE_MATRIX: tuple[Viewport, ...] = (SMALL_PHONE, TABLET, LAPTOP)
#: Font scaling is judged at laptop width: text-size breakage is a
#: box-height problem, not a narrow-screen problem, and 1280px is
#: distinct from the audited desktop/mobile widths so its replay
#: group never collides with the static audit's.
FONT_SCALING_VIEWPORT = LAPTOP
TEXT_SCALE_PERCENT = 200

SIDEWAYS_THRESHOLD_PX = 8
_MAX_OFFENDERS = 10
_MAX_EXAMPLES = 8

_SELECTOR_JS = r"""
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
        const sibs = Array.from(parent.children)
          .filter(c => c.tagName === node.tagName);
        if (sibs.length > 1)
          part += ':nth-of-type(' + (sibs.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      if (node.id) { parts[0] = '#' + esc(node.id); break; }
      node = parent;
    }
    return parts.join(' > ');
  }
  function visible(el) {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' &&
           parseFloat(s.opacity || '1') > 0 && r.width > 0 && r.height > 0;
  }
  function box(el) {
    const r = el.getBoundingClientRect();
    return {x: r.x, y: r.y, width: r.width, height: r.height,
            right: r.right, bottom: r.bottom};
  }
"""

_DEVICE_PROBE_JS = r"""
() => { /*testify-device-probe*/
""" + _SELECTOR_JS + r"""
  const doc = document.documentElement;
  const clientWidth = doc.clientWidth;
  const scrollWidth = Math.max(
    doc.scrollWidth, document.body ? document.body.scrollWidth : 0);
  const offenders = [];
  if (scrollWidth > clientWidth + 8) {
    const all = document.querySelectorAll('body *');
    for (let i = 0; i < all.length && i < 3000; i++) {
      const el = all[i];
      if (!visible(el)) continue;
      const r = el.getBoundingClientRect();
      const excess = Math.max(r.right - clientWidth, -r.x);
      if (excess <= 8) continue;
      offenders.push({
        selector: selectorFor(el),
        text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 80),
        excess_px: Math.round(excess),
        box: box(el),
      });
    }
    // Most-excess first; narrower (more specific) box wins ties, so
    // the fixed-width banner is named, not a wide ancestor.
    offenders.sort((a, b) => (b.excess_px - a.excess_px) ||
                             (a.box.width - b.box.width));
  }
  return {
    scroll_width: scrollWidth,
    client_width: clientWidth,
    offenders: offenders.slice(0, 10),
  };
}
"""

_FONT_PROBE_JS = r"""
() => { /*testify-font-probe*/
""" + _SELECTOR_JS + r"""
  function cutOff(el) {
    if (!visible(el)) return null;
    const st = getComputedStyle(el);
    const hiddenY = ['hidden', 'clip'].includes(st.overflowY);
    const hiddenX = ['hidden', 'clip'].includes(st.overflowX);
    if (!hiddenY && !hiddenX) return null;
    if (el.clientHeight < 20 || el.clientWidth < 20) return null;
    const txt = (el.innerText || '').trim().replace(/\s+/g, ' ');
    if (txt.length < 4) return null;
    const excessY = hiddenY ? el.scrollHeight - el.clientHeight : 0;
    const excessX = hiddenX ? el.scrollWidth - el.clientWidth : 0;
    if (excessY <= 2 && excessX <= 2) return null;
    return {
      selector: selectorFor(el), text: txt.slice(0, 100),
      client_width: el.clientWidth, scroll_width: el.scrollWidth,
      client_height: el.clientHeight, scroll_height: el.scrollHeight,
      text_overflow: st.textOverflow || '',
      has_title: !!el.getAttribute('title'),
      box: box(el),
    };
  }
  const items = [];
  const nodes = document.querySelectorAll(
    'button, a, span, div, p, li, td, th, label, h1, h2, h3, h4, h5, h6');
  for (const el of nodes) {
    if (items.length >= 40) break;
    const item = cutOff(el);
    if (!item) continue;
    // Innermost box only: a cut-off parent whose child is equally
    // cut off is one issue, not two.
    if (Array.from(el.children).some(c => cutOff(c))) continue;
    items.push(item);
  }
  return {
    root_font_size_px:
      parseFloat(getComputedStyle(document.documentElement).fontSize) || 16,
    items,
  };
}
"""


def _font_scale_js(target_px: float) -> str:
    return (
        "() => { /*testify-font-scale*/"
        "document.documentElement.style.setProperty("
        f"'font-size', '{target_px:.2f}px', 'important');"
        "return parseFloat("
        "getComputedStyle(document.documentElement).fontSize) || 0; }"
    )


# ---------------------------------------------------------------------------
# Pure finding builders (unit-testable without a browser)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DeviceProbe:
    viewport: Viewport
    scroll_width: int = 0
    client_width: int = 0
    offenders: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def sideways_px(self) -> int:
        return max(0, self.scroll_width - self.client_width)


def device_matrix_findings(
    probes: Iterable[DeviceProbe],
    *,
    page_url: str,
    baseline_sideways_px: int = 0,
    audited_widths: Iterable[int] = (),
) -> list[Finding]:
    """Sideways-scroll findings per matrix width (differential).

    Silent when an audited viewport already scrolls sideways: that
    bug is already reported by the overflow check, and a second
    finding at 360px would double-count one responsive failure.
    """
    if baseline_sideways_px > SIDEWAYS_THRESHOLD_PX:
        return []
    clean_url = sanitize_url(page_url)
    findings: list[Finding] = []
    for probe in probes:
        if probe.sideways_px <= SIDEWAYS_THRESHOLD_PX:
            continue
        offenders = [o for o in probe.offenders
                     if isinstance(o, dict) and o.get("selector")]
        first = offenders[0] if offenders else {}
        findings.append(Finding(
            persona=PersonaName.UX_AUDITOR,
            title=(f"Layout breaks at {probe.viewport.width}px device "
                   f"width: page scrolls sideways by "
                   f"{probe.sideways_px}px"),
            severity=(Severity.HIGH if probe.viewport.width <= 480
                      else Severity.MEDIUM),
            category=FindingCategory.UX,
            viewport=probe.viewport.label,
            page_url=clean_url,
            selector=first.get("selector") or None,
            repro_steps=[
                f"Open {clean_url} at {probe.viewport.width}px "
                f"device width ({probe.viewport.width}x"
                f"{probe.viewport.height})",
                "Observe the page scrolling sideways; content is "
                "cut off at the edge at this device width",
            ],
            evidence={
                "kind": DEVICE_KIND,
                "page_url": clean_url,
                "device_width": probe.viewport.width,
                "device_height": probe.viewport.height,
                "sideways_px": probe.sideways_px,
                "scroll_width": probe.scroll_width,
                "client_width": probe.client_width,
                "baseline_sideways_px": baseline_sideways_px,
                "audited_widths": sorted({int(w) for w in audited_widths}),
                "offending_selectors": [
                    str(o["selector"]) for o in offenders[:_MAX_OFFENDERS]],
                "bbox": first.get("box"),
                "standard_reference": "WCAG 2.2 SC 1.4.10 Reflow",
                "detection": "device matrix check at widths the "
                             "desktop/mobile audit does not cover, "
                             "replay-verified",
            },
        ))
    return findings


def _cut_off_excess(item: dict[str, Any]) -> tuple[int, str] | None:
    """(excess_px, axis) when an item is clearly cut off, else None.

    Conservative thresholds: a few px of descender rounding is not a
    bug; a label whose second line is hidden is.
    """
    try:
        client_w = int(item.get("client_width") or 0)
        scroll_w = int(item.get("scroll_width") or 0)
        client_h = int(item.get("client_height") or 0)
        scroll_h = int(item.get("scroll_height") or 0)
    except (TypeError, ValueError):
        return None
    if client_w < 20 or client_h < 20:
        return None
    excess_y = scroll_h - client_h
    excess_x = scroll_w - client_w
    vertical = excess_y > max(8, 0.25 * client_h)
    if str(item.get("text_overflow") or "") == "ellipsis":
        # Ellipsis is a design choice when the full text is one
        # hover away; only a large loss with no title counts.
        horizontal = (not item.get("has_title")
                      and excess_x > max(24, 0.25 * client_w))
    else:
        horizontal = excess_x > max(16, 0.15 * client_w)
    if vertical and (not horizontal or excess_y >= excess_x):
        return excess_y, "vertical"
    if horizontal:
        return excess_x, "horizontal"
    if vertical:
        return excess_y, "vertical"
    return None


def font_scaling_findings(
    baseline_items: Iterable[dict[str, Any]],
    scaled_items: Iterable[dict[str, Any]],
    *,
    page_url: str,
    viewport: Viewport = FONT_SCALING_VIEWPORT,
) -> list[Finding]:
    """One aggregated finding for text newly cut off at 200% size.

    Differential by selector against the 100% baseline: an element
    already cut off at 100% is the truncated-text check's finding,
    not a font-scaling one.
    """
    baseline_cut = {
        str(item.get("selector"))
        for item in baseline_items or []
        if isinstance(item, dict) and item.get("selector")
        and _cut_off_excess(item) is not None
    }
    examples: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in scaled_items or []:
        if not isinstance(item, dict):
            continue
        selector = str(item.get("selector") or "")
        if not selector or selector in seen or selector in baseline_cut:
            continue
        excess = _cut_off_excess(item)
        if excess is None:
            continue
        seen.add(selector)
        excess_px, axis = excess
        examples.append({
            "selector": selector,
            "text_snippet": str(item.get("text") or "")[:80],
            "axis": axis,
            "cut_off_px": excess_px,
            "client_width": int(item.get("client_width") or 0),
            "scroll_width": int(item.get("scroll_width") or 0),
            "client_height": int(item.get("client_height") or 0),
            "scroll_height": int(item.get("scroll_height") or 0),
            "bbox": item.get("box"),
        })
    if not examples:
        return []
    clean_url = sanitize_url(page_url)
    first = examples[0]
    return [Finding(
        persona=PersonaName.UX_AUDITOR,
        title=(f"Text cut off at {TEXT_SCALE_PERCENT}% text size on "
               f"{len(examples)} element(s) (font scaling)"),
        severity=Severity.MEDIUM,
        category=FindingCategory.ACCESSIBILITY,
        viewport=viewport.label,
        page_url=clean_url,
        selector=first["selector"],
        repro_steps=[
            f"Open {clean_url} at {viewport.width}px viewport",
            f"Set text size to {TEXT_SCALE_PERCENT}% (double the "
            "root font-size, as a low-vision user would)",
            "Observe label text cut off inside fixed-height boxes "
            "that fit at 100% text size",
        ],
        evidence={
            "kind": FONT_KIND,
            "page_url": clean_url,
            "text_scale_percent": TEXT_SCALE_PERCENT,
            "viewport_width": viewport.width,
            "count": len(examples),
            "baseline_cut_off_count": len(baseline_cut),
            "examples": [
                {k: v for k, v in ex.items() if k != "bbox"}
                for ex in examples[:_MAX_EXAMPLES]
            ],
            "bbox": first.get("bbox"),
            "bboxes": [ex.get("bbox") for ex in examples[:5]],
            "standard_reference": "WCAG 2.2 SC 1.4.4 Resize Text",
            "detection": "root font-size doubled vs 100% baseline "
                         "in the same load; only newly cut-off "
                         "elements count, replay-verified",
        },
    )]


# ---------------------------------------------------------------------------
# Browser passes (duck-typed handles; fakes in tests)
# ---------------------------------------------------------------------------

async def _load_behind_gate(
    runner: Any, viewport: Viewport, *, page_url: str, policy: Any,
) -> Any | None:
    """Fresh load with the entry gate passed, or None to skip.

    A gate page / bot wall at a matrix width is not the site: never
    judge it. The caller owns closing a returned handle.
    """
    handle = await runner.new_page(viewport)
    try:
        response = await handle.goto(page_url)
        await handle.page.wait_for_timeout(400)
        snapshot = await extract_snapshot(handle.page)
        http_status = getattr(response, "status", None)
        http_status = http_status if isinstance(http_status, int) else None
        initial_blocked = detect_blocked_reason(
            http_status=http_status,
            requested_url=page_url,
            final_url=snapshot.url or page_url,
            title=snapshot.title,
            body_text=snapshot.body_text_sample,
            elements_seen=len(snapshot.elements),
        )
        gate_unpassed = False
        if initial_blocked in (None, "consent_wall", "near_empty_page"):
            gate = await pass_entry_gate(
                handle, policy=policy, snapshot=snapshot,
                target_url=page_url)
            if gate.final_snapshot is not None:
                snapshot = gate.final_snapshot
            gate_unpassed = gate.detected and not gate.passed
        blocked = detect_blocked_reason(
            http_status=http_status,
            requested_url=page_url,
            final_url=snapshot.url or page_url,
            title=snapshot.title,
            body_text=snapshot.body_text_sample,
            elements_seen=len(snapshot.elements),
        )
        if gate_unpassed or blocked:
            await handle.close()
            return None
        return handle
    except Exception:
        await handle.close()
        raise


async def _screenshot(handle: Any, name: str) -> str | None:
    try:
        return await handle.screenshot(name)
    except Exception:
        return None


async def run_device_font_checks(
    runner: Any,
    *,
    page_url: str,
    policy: Any,
    baseline_sideways_px: int = 0,
    audited_widths: Iterable[int] = (),
    passes: Iterable[str] = ("device", "font"),
    device_widths: Iterable[int] | None = None,
    with_screenshots: bool = True,
) -> list[Finding]:
    """Run the device-matrix and/or font-scaling pass on one page.

    At most 3 fresh loads (360 / 768 / 1280; the 1280 load doubles
    as the font-scaling load, probed at 100% before scaling).
    A failed load skips that width — it never sinks the scan.
    """
    wanted = set(passes)
    audited = {int(w) for w in audited_widths}
    only_widths = ({int(w) for w in device_widths}
                   if device_widths is not None else None)
    findings: list[Finding] = []

    loads: list[tuple[Viewport, bool, bool]] = []  # vp, device?, font?
    for viewport in DEVICE_MATRIX:
        device = (
            "device" in wanted
            and viewport.width not in audited
            and (only_widths is None or viewport.width in only_widths)
        )
        font = "font" in wanted and viewport is FONT_SCALING_VIEWPORT
        if device or font:
            loads.append((viewport, device, font))
    if "font" in wanted and not any(font for _, _, font in loads):
        loads.append((FONT_SCALING_VIEWPORT, False, True))

    for viewport, do_device, do_font in loads:
        handle = None
        try:
            handle = await _load_behind_gate(
                runner, viewport, page_url=page_url, policy=policy)
            if handle is None:
                continue
            if do_device:
                raw = await handle.page.evaluate(_DEVICE_PROBE_JS) or {}
                if isinstance(raw, dict) and "scroll_width" in raw:
                    probe = DeviceProbe(
                        viewport=viewport,
                        scroll_width=int(raw.get("scroll_width") or 0),
                        client_width=int(raw.get("client_width") or 0),
                        offenders=tuple(
                            o for o in (raw.get("offenders") or [])
                            if isinstance(o, dict)),
                    )
                    found = device_matrix_findings(
                        [probe], page_url=page_url,
                        baseline_sideways_px=baseline_sideways_px,
                        audited_widths=audited)
                    if found and with_screenshots:
                        shot = await _screenshot(
                            handle, f"device-{viewport.width}")
                        for finding in found:
                            finding.screenshot_path = shot
                    findings.extend(found)
            if do_font:
                baseline = await handle.page.evaluate(_FONT_PROBE_JS) or {}
                if not isinstance(baseline, dict) \
                        or "root_font_size_px" not in baseline:
                    continue
                root_px = float(baseline.get("root_font_size_px") or 16)
                scaled_root = await handle.page.evaluate(
                    _font_scale_js(root_px * TEXT_SCALE_PERCENT / 100))
                if not isinstance(scaled_root, (int, float)) \
                        or scaled_root < root_px * 1.8:
                    logger.info(
                        "font scaling skipped on %s: root font-size "
                        "%s -> %s (did not reach 200%%)",
                        sanitize_url(page_url), root_px, scaled_root)
                    continue
                await handle.page.wait_for_timeout(250)
                scaled = await handle.page.evaluate(_FONT_PROBE_JS) or {}
                if not isinstance(scaled, dict):
                    continue
                found = font_scaling_findings(
                    baseline.get("items") or [],
                    scaled.get("items") or [],
                    page_url=page_url, viewport=viewport)
                if found and with_screenshots:
                    shot = await _screenshot(handle, "font-scaling-200")
                    for finding in found:
                        finding.screenshot_path = shot
                findings.extend(found)
        except Exception as exc:
            logger.warning(
                "device/font check skipped at %spx on %s: %s: %s",
                viewport.width, sanitize_url(page_url),
                type(exc).__name__, exc)
        finally:
            if handle is not None:
                await handle.close()
    return findings
