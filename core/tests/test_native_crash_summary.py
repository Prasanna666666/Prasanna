"""The displayed reason must contain neither crash metadata nor arbitrary text."""

import json

from native_crash_summary import startup_denial_kinds, termination_summary


def test_native_crash_summary_whitelists_termination_for_exact_pid():
    mock = {"pid": 88, "termination": {"namespace": "DYLD", "code": 1, "indicator": "SECRET-FIXTURE"}, "threads": ["SECRET-FIXTURE"]}
    data = b'{"name":"SECRET-FIXTURE"}\n' + json.dumps(mock).encode()
    assert termination_summary(data, 88) == "DYLD/1"
    assert termination_summary(data, 87) is None
    assert termination_summary(b"not an IPS file", 88) is None


def test_native_crash_summary_never_prints_untrusted_namespace_or_code():
    for info, label in [
        ({"namespace": "LIBXPC", "code": 2, "indicator": "SECRET-FIXTURE"}, "LIBXPC/2"),
        ({"namespace": "SECINIT", "code": True}, "SECINIT"),
        ({"namespace": "SECURITY", "code": 2}, "SECURITY/2"),
        ({"namespace": "SELF_RESTRICT", "code": "SECRET-FIXTURE"}, "SELF_RESTRICT"),
        ({"namespace": "SECRET-FIXTURE", "code": 1}, "uncategorized termination"),
        ({"namespace": "SIGNAL", "code": "SECRET-FIXTURE"}, "SIGNAL"),
        ({"namespace": "SIGNAL", "code": True}, "SIGNAL"),
        ([], "termination category unavailable"),
    ]:
        raw = b"{}\n" + json.dumps({"pid": 3, "termination": info}).encode()
        assert termination_summary(raw, 3) == label


def test_sandbox_diagnostic_keeps_only_allowed_kinds_for_the_exact_child():
    rows = [
        {"eventMessage": "Sandbox: Python(88) deny(1) mach-lookup SECRET-SERVICE"},
        {"eventMessage": "Sandbox: Python(88) deny(1) file-read-data /SECRET-PATH"},
        {"eventMessage": "Sandbox: Python(88) deny(1) file-read-data /System/Library/SECRET-NAME"},
        {"eventMessage": "Sandbox: Python(88) deny(1) sysctl-read kern.osvariant_status"},
        {"eventMessage": "Sandbox: Python(88) deny(1) sysctl-read SECRET-NAME"},
        {"eventMessage": "Sandbox: Python(888) deny(1) sysctl-read SECRET-NAME"},
        {"eventMessage": "Sandbox: Python(88) deny(1) unknown-kind SECRET"},
        {"eventMessage": "Sandbox: Python(88) deny(1) mach-lookup SECRET-SERVICE"},
        {"eventMessage": ["Sandbox: Python(88) deny(1) process-fork"]},
    ]
    assert startup_denial_kinds(json.dumps(rows), 88) == (
        "file-read-data",
        "file-read-data:system-library",
        "mach-lookup",
        "sysctl-read",
        "sysctl-read:kern.osvariant_status",
    )
    assert startup_denial_kinds("not JSON", 88) == ()


def test_sandbox_diagnostic_classifies_runtime_and_public_reads_without_disclosing_the_log():
    rows = [
        {"eventMessage": 'Sandbox: Python(42) deny(1) file-read-data path="/relocated-test-runtime/lib/PRIVATE"'},
        {"eventMessage": 'Sandbox: Python(42) deny(1) file-read-data path="/private/etc/PRIVATE"'},
        {"eventMessage": 'Sandbox: Python(42) deny(1) sysctl-read name="kern.osvariant_status" PRIVATE'},
        {"eventMessage": 'Sandbox: Python(42) deny(1) sysctl-read name="kern.osvariant_status.PRIVATE"'},
        {"eventMessage": 'Sandbox: Python(42) deny(1) file-read-data path="/owner-private/do-not-log"'},
    ]
    assert startup_denial_kinds(json.dumps(rows), 42, ("/relocated-test-runtime", "/")) == (
        "file-read-data",
        "file-read-data:active-python-runtime",
        "file-read-data:system-configuration",
        "sysctl-read",
        "sysctl-read:kern.osvariant_status",
    )
