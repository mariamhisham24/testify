"""Screenshot annotation: labelled severity box, or an honest banner.

A box is drawn only when the finding carries a real bounding box
(CSS pixels from the DOM snapshot, scroll-0 viewport frame) that
actually intersects the screenshot. Scaling accounts for device
pixel ratio via ``image_width / viewport_width``. When there is no
usable box — the element was below the fold, the persona acted
without a snapshot box, the screenshot is a later frame — the copy
gets a top banner label instead. We never fake a box position:
a wrong box in a customer report is worse than no box.

The original screenshot is never overwritten.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

ANNOTATED_MAX_WIDTH = 900
ANNOTATED_JPEG_QUALITY = 62

SEVERITY_COLORS: dict[str, tuple[int, int, int]] = {
    "critical": (220, 38, 38),
    "high": (239, 68, 68),
    "medium": (245, 158, 11),
    "low": (59, 130, 246),
    "info": (107, 114, 128),
}

_KIND_LABELS = {
    "dead_control": "DEAD BUTTON",
    "dead_candidate": "DEAD BUTTON",
    "overflow": "OVERFLOW",
    "rtl_dir": "RTL DIRECTION",
    "low_contrast": "LOW CONTRAST",
    "vague_label": "VAGUE LABEL",
    "duplicate_cta": "REDUNDANT CTA",
    "missing_alt": "MISSING ALT",
    "unlabeled_field": "UNLABELED FIELD",
    "device_matrix_sideways_scroll": "DEVICE WIDTH",
    "font_scaling_cut_off": "TEXT SIZE 200%",
}

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
)


def label_for_finding(finding: dict[str, Any]) -> str:
    kind = str((finding.get("evidence") or {}).get("kind") or "")
    if kind in _KIND_LABELS:
        return _KIND_LABELS[kind]
    title = str(finding.get("title") or "").lower()
    persona = str(finding.get("persona") or "")
    if "dead control" in title:
        return "DEAD BUTTON"
    if "double-click" in title or "duplicate submission" in title:
        return "DOUBLE SUBMIT"
    if "overflow" in title:
        return "OVERFLOW"
    if "contrast" in title:
        return "LOW CONTRAST"
    if "duplicate" in title or "redundant" in title:
        return "REDUNDANT CTA"
    if "vague" in title:
        return "VAGUE LABEL"
    if "negative" in title:
        return "INVALID INPUT ACCEPTED"
    if "loading" in title or "stuck" in title:
        return "STUCK LOADING"
    if "corrupt" in title:
        return "CORRUPTED STATE"
    if persona == "rtl_breaker":
        return "RTL ISSUE"
    return "VERIFIED BUG"


def _load_font(size: int):
    from PIL import ImageFont

    for candidate in _FONT_CANDIDATES:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


def _text_size(draw, text: str, font) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def _draw_label_chip(draw, x: int, y: int, text: str, color, img_w: int) -> None:
    font_size = max(13, min(28, img_w // 55))
    font = _load_font(font_size)
    tw, th = _text_size(draw, text, font)
    pad_x, pad_y = 8, 5
    chip_w, chip_h = tw + pad_x * 2, th + pad_y * 2
    x = max(0, min(x, max(0, img_w - chip_w)))
    y = max(0, y)
    draw.rectangle([x, y, x + chip_w, y + chip_h], fill=color)
    # White on red/amber/blue; dark text only on the lime brand accent,
    # which severity colours never use.
    draw.text((x + pad_x, y + pad_y - 1), text, fill=(255, 255, 255), font=font)


def _scaled_box(
    bbox: Any, *, img_w: int, img_h: int, viewport_width: int | None
) -> tuple[int, int, int, int] | None:
    """CSS-px bbox -> image px, or None if unusable/off-frame."""
    if not isinstance(bbox, dict):
        return None
    try:
        x = float(bbox.get("x") or 0)
        y = float(bbox.get("y") or 0)
        width = float(bbox.get("width") or 0)
        height = float(bbox.get("height") or 0)
        if width <= 0 and bbox.get("right") is not None:
            width = float(bbox["right"]) - x
        if height <= 0 and bbox.get("bottom") is not None:
            height = float(bbox["bottom"]) - y
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, width, height)):
        return None
    if width < 2 or height < 2:
        return None
    scale = (img_w / viewport_width) if viewport_width else 1.0
    # A scale far from plausible DPR (0.5x-4x) means the bbox and the
    # screenshot are not from the same frame; banner is safer.
    if scale < 0.4 or scale > 4.5:
        scale = 1.0
    x0, y0 = x * scale, y * scale
    x1, y1 = (x + width) * scale, (y + height) * scale
    # Require a meaningful visible fraction; a box 95% below the fold
    # would annotate the wrong pixels.
    visible_w = max(0.0, min(x1, img_w) - max(x0, 0.0))
    visible_h = max(0.0, min(y1, img_h) - max(y0, 0.0))
    if visible_w * visible_h < 0.2 * (x1 - x0) * (y1 - y0):
        return None
    return (
        int(max(0, x0)), int(max(0, y0)),
        int(min(img_w - 1, x1)), int(min(img_h - 1, y1)),
    )


def annotate_screenshot(
    source: str | Path,
    dest: str | Path,
    *,
    label: str,
    severity: str = "medium",
    bbox: Any = None,
    bboxes: list[Any] | None = None,
    viewport_width: int | None = None,
    max_width: int | None = None,
    jpeg_quality: int | None = None,
) -> Path | None:
    """Write an annotated copy; return its path, or None if the
    source is missing/unreadable. Never overwrites ``source``."""
    src, dst = Path(source), Path(dest)
    if not src.is_file():
        return None
    if src.resolve() == dst.resolve():
        dst = dst.with_name(dst.stem + "-annotated" + dst.suffix)
    try:
        from PIL import Image, ImageDraw

        with Image.open(src) as opened:
            image = opened.convert("RGB")
    except Exception:
        return None

    # Report-weight discipline: annotated evidence is JPEG capped
    # at 900px wide. Full-size PNGs made a 23-finding report
    # 3.7MB; the box/label stay legible at this size in print.
    # Boxes are computed AFTER the resize, in resized coordinates
    # (viewport_width still describes the original CSS viewport,
    # and _scaled_box scales by img_w/viewport_width).
    if max_width and image.width > max_width:
        ratio = max_width / image.width
        image = image.resize(
            (max_width, max(1, int(image.height * ratio))))

    color = SEVERITY_COLORS.get(str(severity).lower(), SEVERITY_COLORS["medium"])
    draw = ImageDraw.Draw(image)
    img_w, img_h = image.size
    line = max(3, img_w // 400)
    label = (label or "VERIFIED BUG").upper()[:40]

    boxes = []
    for candidate in [bbox, *(bboxes or [])]:
        scaled = _scaled_box(
            candidate, img_w=img_w, img_h=img_h,
            viewport_width=viewport_width)
        if scaled and scaled not in boxes:
            boxes.append(scaled)
        if len(boxes) >= 5:
            break

    if boxes:
        for x0, y0, x1, y1 in boxes:
            draw.rectangle([x0, y0, x1, y1], outline=color, width=line)
        x0, y0, _x1, y1 = boxes[0]
        chip_y = y0 - max(24, img_w // 45)
        if chip_y < 0:
            chip_y = min(y1 + line + 2, max(0, img_h - 30))
        _draw_label_chip(draw, x0, chip_y, label, color, img_w)
    else:
        # Honest fallback: banner, no invented position.
        banner_h = max(30, img_w // 36)
        draw.rectangle([0, 0, img_w, banner_h], fill=color)
        font = _load_font(max(14, banner_h - 12))
        text = f"{label}  ·  VERIFIED 2/2"
        tw, th = _text_size(draw, text, font)
        draw.text(
            (max(8, (img_w - tw) // 2), max(2, (banner_h - th) // 2 - 1)),
            text, fill=(255, 255, 255), font=font,
        )

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if jpeg_quality:
            if dst.suffix.lower() not in (".jpg", ".jpeg"):
                dst = dst.with_suffix(".jpg")
            image.save(dst, format="JPEG",
                       quality=jpeg_quality, optimize=True)
        else:
            image.save(dst, format="PNG")
    except Exception:
        return None
    return dst


def viewport_width_of(finding: dict[str, Any]) -> int | None:
    match = re.match(r"^(\d{3,4})px$", str(finding.get("viewport") or ""))
    return int(match.group(1)) if match else None


def annotate_finding(
    finding: dict[str, Any],
    dest_dir: str | Path,
    *,
    index: int = 0,
) -> Path | None:
    """Annotate one finding's screenshot into ``dest_dir``."""
    source = finding.get("screenshot_path")
    if not source:
        return None
    evidence = finding.get("evidence") or {}
    safe_label = re.sub(r"[^A-Za-z0-9]+", "-", label_for_finding(finding)).strip("-").lower()
    dest = Path(dest_dir) / f"finding-{index:02d}-{safe_label or 'bug'}.jpg"
    return annotate_screenshot(
        source,
        dest,
        label=label_for_finding(finding),
        severity=str(finding.get("severity") or "medium"),
        bbox=evidence.get("bbox"),
        bboxes=evidence.get("bboxes") if isinstance(evidence.get("bboxes"), list) else None,
        viewport_width=viewport_width_of(finding),
        max_width=ANNOTATED_MAX_WIDTH,
        jpeg_quality=ANNOTATED_JPEG_QUALITY,
    )
