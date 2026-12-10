"""Reproduce a price precision finding without reading or writing any database."""

import json
import sys
from decimal import getcontext
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from core import money  # noqa: E402  pylint: disable=wrong-import-position


def main():
    cases = [
        "19.90",
        "1.234",
        "1.00000000000000000000000000000",
        "1.00000000000000000000000000001",
        "19.90000000000000000000000000001",
    ]
    results = []
    for text in cases:
        exact_cents = Fraction(text) * 100
        should_accept = exact_cents.denominator == 1
        try:
            value = money(text)
        except ValueError as error:
            actual = {"accepted": False, "exception": type(error).__name__, "message": str(error)}
        else:
            actual = {"accepted": True, "cents": value}
        matches = actual["accepted"] == should_accept
        if matches and should_accept:
            matches = actual["cents"] == exact_cents.numerator
        results.append({"input": text, "expected_accept": should_accept, "actual": actual, "matches_expectation": matches})
    mismatches = sum(not item["matches_expectation"] for item in results)
    print(json.dumps({"decimal_precision": getcontext().prec, "database_access": False, "cases": results, "mismatches": mismatches}, ensure_ascii=False, indent=2))
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
