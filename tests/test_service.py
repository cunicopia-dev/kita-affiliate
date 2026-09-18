"""Unit tests for kita-affiliate pure logic. No database required."""
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from kita_affiliate import (
    generate_affiliate_code,
    click_fingerprint,
    compute_commission,
)


def test_code_slug_from_name():
    code = generate_affiliate_code("Acme Partners", lambda c: False)
    assert code == "ACMEPARTNERS"


def test_code_collision_suffix():
    taken = {"ACMEPARTNERS"}
    code = generate_affiliate_code("Acme Partners", lambda c: c in taken)
    assert code.startswith("ACMEPARTNERS") and len(code) == len("ACMEPARTNERS") + 4
    assert code != "ACMEPARTNERS"


def test_code_falls_back_when_name_empty():
    code = generate_affiliate_code("!!!", lambda c: False)
    assert code == "PARTNER"


def test_code_is_uppercase_alnum():
    code = generate_affiliate_code("O'Brien & Sons!", lambda c: False)
    assert code == "OBRIENSONS"


def test_fingerprint_deterministic():
    a = click_fingerprint("1.2.3.4", "Mozilla/5.0")
    b = click_fingerprint("1.2.3.4", "Mozilla/5.0")
    assert a == b and len(a) == 64


def test_fingerprint_differs_by_ip_or_ua():
    base = click_fingerprint("1.2.3.4", "UA")
    assert click_fingerprint("5.6.7.8", "UA") != base
    assert click_fingerprint("1.2.3.4", "Other") != base


def test_commission_math():
    assert compute_commission(Decimal("100.00"), Decimal("20.0")) == Decimal("20.00")
    assert compute_commission(Decimal("9.99"), Decimal("20.0")) == Decimal("2.00")


def test_commission_rounds_half_up():
    # 10.005 -> 10.01 under ROUND_HALF_UP
    assert compute_commission(Decimal("50.025"), Decimal("20.0")) == Decimal("10.01")


def test_zero_payment_zero_commission():
    assert compute_commission(Decimal("0"), Decimal("20.0")) == Decimal("0.00")
