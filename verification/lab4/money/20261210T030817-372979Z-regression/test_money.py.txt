"""Eighteen independent cases for exact yuan-to-cents conversion (lab 4)."""

import unittest
from unittest.mock import patch

from core import money


class MoneyTests(unittest.TestCase):
    """Check monetary rules without creating or opening any database."""

    def setUp(self):
        connection_guard = patch(
            "sqlite3.connect", side_effect=AssertionError("Money tests must not open databases")
        )
        connection_guard.start()
        self.addCleanup(connection_guard.stop)

    def assert_cents(self, text, expected, **options):
        actual = money(text, **options)
        self.assertIs(type(actual), int)
        self.assertEqual(actual, expected)

    def test_m01_decimal_price(self):
        self.assert_cents("19.90", 1990)

    def test_m02_whole_yuan(self):
        self.assert_cents("12", 1200)

    def test_m03_one_cent(self):
        self.assert_cents("0.01", 1)

    def test_m04_maximum_price(self):
        self.assert_cents("99999999.99", 9999999999)

    def test_m05_surrounding_whitespace(self):
        self.assert_cents("  19.90  ", 1990)

    def test_m06_trailing_fractional_zeros(self):
        self.assert_cents("1.2300", 123)

    def test_m07_zero_rejected_by_default(self):
        with self.assertRaises(ValueError):
            money("0")

    def test_m08_zero_allowed_explicitly(self):
        self.assert_cents("0", 0, allow_zero=True)

    def test_m09_negative_price_rejected(self):
        with self.assertRaises(ValueError):
            money("-0.01")

    def test_m10_above_maximum_rejected(self):
        with self.assertRaises(ValueError):
            money("100000000")

    def test_m11_fraction_of_cent_rejected(self):
        with self.assertRaises(ValueError):
            money("1.234")

    def test_m12_empty_input_rejected(self):
        with self.assertRaises(ValueError):
            money("")

    def test_m13_nonnumeric_input_rejected(self):
        with self.assertRaises(ValueError):
            money("abc")

    def test_m14_nan_rejected(self):
        with self.assertRaises(ValueError):
            money("NaN")

    def test_m15_infinity_rejected(self):
        with self.assertRaises(ValueError):
            money("Infinity")

    def test_m16_long_nonzero_tail_rejected(self):
        with self.assertRaises(ValueError):
            money("1.00000000000000000000000000001")

    def test_m17_long_nonzero_tail_after_price_rejected(self):
        with self.assertRaises(ValueError):
            money("19.90000000000000000000000000001")

    def test_m18_long_zero_tail_accepted(self):
        self.assert_cents("1.00000000000000000000000000000", 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
