"""Amounts are kept in hundredths. A currency with more decimals than that (ISO 4217: CLF and UYW have four) must refuse an amount that needs the extra decimal, never round it silently."""

import pytest

from kit import money


@pytest.mark.parametrize("code", ["CLF", "UYW"])
def test_a_four_decimal_currency_is_known_to_have_four_decimals(code):
    assert money.currency_decimals(code) == 4


def test_a_four_decimal_amount_that_needs_the_extra_decimal_is_refused_not_rounded():
    with pytest.raises(ValueError, match="4 decimals"):
        money.check_fits("1.2345", "CLF")


def test_a_four_decimal_amount_that_fits_in_hundredths_is_accepted():
    money.check_fits("1.2300", "CLF")  # exact in hundredths: nothing lost
