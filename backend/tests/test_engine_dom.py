"""Pure DOM analysis helpers: contrast math, vague labels, duplicates."""

import pytest

from app.engine.dom import (
    InteractiveElement,
    PageSnapshot,
    TextSample,
    analyze_snapshot,
    contrast_ratio,
    dead_control_candidates,
    duplicate_cta_groups,
    is_low_contrast,
    is_vague_label,
    parse_color,
)


def el(selector, name, tag="button", type_="button", href="", **kw):
    return InteractiveElement(tag=tag, selector=selector, name=name,
                              text=name, type=type_, href=href, **kw)


# -- colour / contrast -----------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    ("rgb(255, 0, 0)", (255, 0, 0)),
    ("rgba(0, 128, 255, 0.5)", (0, 128, 255)),
    ("rgba(0, 0, 0, 0)", None),
    ("transparent", None),
    ("#fff", (255, 255, 255)),
    ("#2563eb", (37, 99, 235)),
    ("not-a-color", None),
    ("", None),
    (None, None),
])
def test_parse_color(value, expected):
    assert parse_color(value) == expected


def test_contrast_black_on_white_is_21():
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.1)


def test_contrast_broken_store_low_contrast_copy():
    # demo-store Bug 6: #c9cdd4 on #e5e7eb
    ratio = contrast_ratio("#c9cdd4", "#e5e7eb")
    assert ratio is not None and ratio < 1.5


def test_low_contrast_thresholds():
    small = TextSample(selector="#a", text="hello", color="#c9cdd4",
                       background="#e5e7eb", font_size_px=14)
    assert is_low_contrast(small)
    ok = TextSample(selector="#b", text="hello", color="#111827",
                    background="#ffffff", font_size_px=14)
    assert not is_low_contrast(ok)
    # Large text only needs 3:1 (#767676 on white is ~4.54:1 anyway);
    # use a ~3.5:1 pair that passes large but fails normal.
    large = TextSample(selector="#c", text="Big", color="#8a8a8a",
                       background="#ffffff", font_size_px=24)
    normal = TextSample(selector="#d", text="small", color="#8a8a8a",
                        background="#ffffff", font_size_px=14)
    assert not is_low_contrast(large)
    assert is_low_contrast(normal)


# -- vague labels ----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Click Here", "click here", "Here", "Submit", "OK",
    "اضغط هنا", "انقر هنا", "إرسال", "هنا",
])
def test_vague_labels(label):
    assert is_vague_label(label)


@pytest.mark.parametrize("label", [
    "Submit order", "إرسال الطلب", "Search products", "Place Order",
    "Add to Cart", "", None,
])
def test_specific_labels_are_not_vague(label):
    assert not is_vague_label(label)


# -- duplicate CTAs --------------------------------------------------------

def test_duplicate_signup_cta_grouped_add_to_cart_excluded():
    elements = (
        el("#signup-cta-1", "Sign Up"),
        el("#signup-cta-2", "Sign Up"),
        el(".add-1", "Add to Cart"),
        el(".add-2", "Add to Cart"),
        el(".add-3", "Add to Cart"),
        el("#search", "Search"),
    )
    groups = duplicate_cta_groups(elements)
    assert [label for label, _ in groups] == ["sign up"]
    assert len(groups[0][1]) == 2


def test_duplicate_cta_ignores_hidden_and_disabled():
    elements = (
        el("#a", "Sign Up"),
        el("#b", "Sign Up", visible=False),
        el("#c", "Sign Up", disabled=True),
    )
    assert duplicate_cta_groups(elements) == []


# -- dead-control candidates ----------------------------------------------

def test_dead_candidates_exclude_wired_controls():
    elements = (
        el("#apply-coupon-btn", "Apply Coupon"),
        el("#go", "Checkout", tag="a", type_="", href="/checkout"),
        el("#submit", "Send", type_="submit", in_form=True),
        el("#menu", "Menu", aria_haspopup="true"),
        el("#hidden", "Ghost", visible=False),
    )
    candidates = dead_control_candidates(elements)
    assert [c.selector for c in candidates] == ["#apply-coupon-btn"]


# -- snapshot analysis -----------------------------------------------------

def broken_snapshot() -> PageSnapshot:
    return PageSnapshot.from_dict({
        "url": "http://127.0.0.1:3001/?lang=ar",
        "title": "Broken",
        "lang": "ar",
        "dir": "rtl",
        "viewport_width": 390,
        "viewport_height": 844,
        "scroll_width": 480,
        "client_width": 390,
        "body_text_sample": "متجر معدات المطورين Sign Up Click Here",
        "elements": [
            {"tag": "button", "selector": "#signup-cta-1", "name": "Sign Up",
             "text": "Sign Up", "type": "button", "visible": True,
             "box": {"x": 10, "y": 10, "width": 90, "height": 36,
                     "right": 100, "bottom": 46}},
            {"tag": "button", "selector": "#signup-cta-2", "name": "Sign Up",
             "text": "Sign Up", "type": "button", "visible": True,
             "box": {"x": 10, "y": 60, "width": 90, "height": 36,
                     "right": 100, "bottom": 96}},
            {"tag": "button", "selector": "#vague-cta-btn", "name": "Click Here",
             "text": "Click Here", "type": "button", "visible": True,
             "box": {"x": 10, "y": 110, "width": 90, "height": 36,
                     "right": 100, "bottom": 146}},
            {"tag": "button", "selector": "#apply-coupon-btn",
             "name": "Apply Coupon", "text": "Apply Coupon", "type": "button",
             "visible": True,
             "box": {"x": 10, "y": 160, "width": 120, "height": 36,
                     "right": 130, "bottom": 196}},
        ],
        "fields": [
            {"tag": "input", "selector": "#qty-input", "type": "number",
             "label": "Qty:", "visible": True},
            {"tag": "input", "selector": "#coupon-input", "type": "text",
             "label": "", "placeholder": "Coupon code", "visible": True},
        ],
        "images": [
            {"selector": "img.hero", "alt": None, "src_path": "/hero.png",
             "visible": True},
            {"selector": "img.deco", "alt": "", "src_path": "/deco.png",
             "visible": True},
        ],
        "text_samples": [
            {"selector": "#low-contrast-copy", "text": "Exclusive deals",
             "color": "rgb(201, 205, 212)", "background": "rgb(229, 231, 235)",
             "font_size_px": 14, "font_weight": 400},
        ],
    })


def test_analyze_snapshot_finds_seeded_issue_kinds():
    snapshot = broken_snapshot()
    assert snapshot.has_horizontal_overflow
    assert snapshot.overflow_px == 90
    assert snapshot.has_arabic_text and snapshot.is_rtl
    kinds = {issue.kind for issue in analyze_snapshot(snapshot)}
    assert {"overflow", "low_contrast", "vague_label", "duplicate_cta",
            "dead_candidate", "missing_alt", "unlabeled_field"} <= kinds
    assert "rtl_dir" not in kinds  # dir=rtl is correct here


def test_arabic_without_rtl_dir_flagged():
    snapshot = PageSnapshot.from_dict({
        "url": "https://example.com/", "lang": "ar", "dir": "ltr",
        "viewport_width": 390, "client_width": 390, "scroll_width": 390,
        "body_text_sample": "مرحبا بالعالم",
        "elements": [], "fields": [], "images": [], "text_samples": [],
    })
    kinds = {issue.kind for issue in analyze_snapshot(snapshot)}
    assert kinds == {"rtl_dir"}
