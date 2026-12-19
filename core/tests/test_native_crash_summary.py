"""The displayed reason must contain neither crash metadata nor arbitrary text."""

import json

from native_crash_summary import termination_summary


def test_native_crash_summary_whitelists_termination_for_exact_pid():
    mock = {"pid": 88, "termination": {"namespace": "DYLD", "code": 1, "indicator": "SECRET-FIXTURE"}, "threads": ["SECRET-FIXTURE"]}
    data = b'{"name":"SECRET-FIXTURE"}\n' + json.dumps(mock).encode()
    assert termination_summary(data, 88) == "DYLD/1"
    assert termination_summary(data, 87) is None
    assert termination_summary(b"not an IPS file", 88) is None


def test_native_crash_summary_never_prints_untrusted_namespace_or_code():
    for info, label in [
        ({"namespace": "SECRET-FIXTURE", "code": 1}, "uncategorized termination"),
        ({"namespace": "SIGNAL", "code": "SECRET-FIXTURE"}, "SIGNAL"),
        ({"namespace": "SIGNAL", "code": True}, "SIGNAL"),
        ([], "termination category unavailable"),
    ]:
        raw = b"{}\n" + json.dumps({"pid": 3, "termination": info}).encode()
        assert termination_summary(raw, 3) == label
