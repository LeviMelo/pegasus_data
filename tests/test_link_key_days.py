"""A pass's date key may carry `{days: [first, last]}`: parsed into `Pass.near`, refused in any other form."""
import pytest

from pegasus_data.linkage.engine import _pass


def test_key_days_parsed_and_refused():
    p = _pass("x", {"name": "p", "keys": [["a.sex", "b.sex"], ["a.end", "b.date", {"days": [-1, 0]}]]})
    assert p.keys == (("a.sex", "b.sex"), ("a.end", "b.date")) and p.near == ("a.end", "b.date", -1, 0)
    assert _pass("x", {"name": "p", "keys": [["a.sex", "b.sex"]]}).near is None
    for bad in ({"days": [1, 0]}, {"days": [0]}, {"day": [0, 1]}, {"days": [0, 1], "x": 1}, "1"):
        with pytest.raises(ValueError, match="third element"):
            _pass("x", {"name": "p", "keys": [["a.end", "b.date", bad]]})
    with pytest.raises(ValueError, match="one key"):
        _pass("x", {"name": "p", "keys": [["a.end", "b.date", {"days": [0, 1]}], ["a.s", "b.s", {"days": [0, 1]}]]})
