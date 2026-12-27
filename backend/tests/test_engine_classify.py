"""Classification is the safety edge: bias hard toward not clicking."""

import pytest

from app.engine.classify import ActionClass, classify_control, classify_form
from app.engine.guardrails import ScanAction


@pytest.mark.parametrize("kwargs,expected", [
    # Payment: always COMPLETE_REAL_PAYMENT (forbidden in every mode)
    (dict(text="Pay now", tag="button"), ActionClass.PAYMENT),
    (dict(text="ادفع الآن", tag="button"), ActionClass.PAYMENT),
    (dict(text="تأكيد الدفع", tag="button"), ActionClass.PAYMENT),
    (dict(text="Continue", href="/billing/pay", tag="a"), ActionClass.PAYMENT),
    # Checkout
    (dict(text="Place Order", tag="button", type_attr="button"),
     ActionClass.CHECKOUT),
    (dict(text="Proceed to Checkout", href="/checkout", tag="a"),
     ActionClass.CHECKOUT),
    (dict(text="إتمام الشراء", tag="button"), ActionClass.CHECKOUT),
    (dict(text="تأكيد الطلب", tag="button"), ActionClass.CHECKOUT),
    (dict(text="Continue", href="/checkout/confirm", tag="a"),
     ActionClass.CHECKOUT),
    # Destructive beats navigation and submit
    (dict(text="Delete account", href="/settings", tag="a"),
     ActionClass.DESTRUCTIVE),
    (dict(text="Cancel subscription", tag="button"), ActionClass.DESTRUCTIVE),
    (dict(text="حذف الحساب", tag="button"), ActionClass.DESTRUCTIVE),
    (dict(text="إلغاء الاشتراك", tag="button"), ActionClass.DESTRUCTIVE),
    # Benign apply (coupon/promo/filter): reprice/re-list, probeable in
    # Safe Live — but a POST form makes it a real submission again.
    (dict(text="Apply Coupon", tag="button", type_attr="button"),
     ActionClass.SAFE),
    (dict(text="Apply filters", tag="button", type_attr="button"),
     ActionClass.SAFE),
    (dict(text="تطبيق الكوبون", tag="button", type_attr="button"),
     ActionClass.SAFE),
    (dict(text="Apply Coupon", tag="button", type_attr="submit",
          form_action="/cart/coupon", form_method="post"),
     ActionClass.SUBMIT),
    # Submit
    (dict(text="Apply now", tag="button", type_attr="button"),
     ActionClass.SUBMIT),
    (dict(text="Submit order form", tag="button"), ActionClass.SUBMIT),
    (dict(text="إرسال النموذج", tag="button"), ActionClass.SUBMIT),
    (dict(text="Go", tag="button", type_attr="submit",
          form_action="/subscribe", form_method="post"), ActionClass.SUBMIT),
    # Safe / navigation
    (dict(text="Search", tag="button", type_attr="button"), ActionClass.SAFE),
    (dict(text="بحث", tag="button", type_attr="button"), ActionClass.SAFE),
    (dict(text="Add to Cart", tag="button", type_attr="button"),
     ActionClass.SAFE),
    (dict(text="العربية (RTL)", tag="button", type_attr="button"),
     ActionClass.SAFE),
    (dict(text="Products", href="/products", tag="a"), ActionClass.NAVIGATION),
    (dict(text="المنتجات", href="/products", tag="a"), ActionClass.NAVIGATION),
    # Ambiguous => default-deny
    (dict(text="Click Here", tag="button", type_attr="button"),
     ActionClass.AMBIGUOUS),
    (dict(text="اضغط هنا", tag="button", type_attr="button"),
     ActionClass.AMBIGUOUS),
    (dict(text="", tag="button", type_attr="button"), ActionClass.AMBIGUOUS),
    (dict(text="✨", tag="button", type_attr="button"), ActionClass.AMBIGUOUS),
    (dict(text="Mystery action", tag="button", type_attr="button"),
     ActionClass.AMBIGUOUS),
    (dict(text="Open", href="#", tag="a"), ActionClass.AMBIGUOUS),
    (dict(text="Open", href="javascript:void(0)", tag="a"),
     ActionClass.AMBIGUOUS),
    (dict(text="", href="/somewhere", tag="a"), ActionClass.AMBIGUOUS),
])
def test_classify_control(kwargs, expected):
    assert classify_control(**kwargs).action_class is expected


def test_ambiguous_maps_to_destructive_action():
    result = classify_control(text="Click Here", tag="button", type_attr="button")
    assert result.scan_action is ScanAction.DESTRUCTIVE_ACTION
    assert result.is_destructive_like


def test_payment_maps_to_always_forbidden_action():
    result = classify_control(text="Pay", tag="button")
    assert result.scan_action is ScanAction.COMPLETE_REAL_PAYMENT


def test_aria_label_wins_over_visible_text():
    # Icon button whose aria-label says Delete must not slip through.
    result = classify_control(text="", aria_label="Delete item",
                              tag="button", type_attr="button")
    assert result.action_class is ActionClass.DESTRUCTIVE


@pytest.mark.parametrize("kwargs,expected", [
    (dict(action="/checkout", method="post", submit_text="Continue"),
     ActionClass.CHECKOUT),
    (dict(action="/pay", method="post", submit_text="Continue"),
     ActionClass.PAYMENT),
    (dict(action="/newsletter", method="post", submit_text="Join"),
     ActionClass.SUBMIT),
    (dict(action="/search", method="get", submit_text="Search"),
     ActionClass.SAFE),
    (dict(action="/feedback", method="get", submit_text="Whatever"),
     ActionClass.SUBMIT),
])
def test_classify_form(kwargs, expected):
    assert classify_form(**kwargs).action_class is expected
