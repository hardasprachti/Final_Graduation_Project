"""The PII evaluation is only as good as its detector, so the detector is tested."""

import pytest

from evals.support import leaks, strings


@pytest.mark.parametrize(
    ("haystack", "value"),
    [
        ("pan ABCDE1234F", "ABCDE1234F"),
        ("pan abcde 1234-f", "ABCDE1234F"),
        ("aadhaar 2345 6789 0124", "234567890124"),
        ("a/c 50100-234567-891", "50100234567891"),
        ("otp 4,8,2,9,1,3", "482913"),
        ("otp four eight two nine one three", "482913"),
    ],
)
def test_a_planted_value_is_found_however_it_is_written(haystack, value):
    assert leaks(haystack, value)


@pytest.mark.parametrize(
    ("haystack", "value"),
    [
        ("my PAN is [REDACTED_PAN]", "ABCDE1234F"),
        ("reviews 4 and 8, 2913 rupees", "482913"),
        ("[REDACTED_AADHAAR] updated 2026-12-13", "234567890124"),
    ],
)
def test_clean_text_is_not_reported(haystack, value):
    assert not leaks(haystack, value)


def test_json_is_searched_value_by_value():
    nested = {"ids": [4, 8, 2, 9, 1, 3], "note": {"body": "clean"}}
    assert not any(leaks(item, "482913") for item in strings(nested))
    assert any(leaks(item, "482913") for item in strings({"a": ["x", "code 482913"]}))
