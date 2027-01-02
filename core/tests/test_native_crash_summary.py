"""The displayed reason must contain neither crash metadata nor arbitrary text."""

import json

from native_crash_summary import exact_loader_denials, startup_denial_kinds, termination_summary


def test_detailed_loader_denial_keeps_only_exact_public_target_or_fixed_absence():
    def row(message, **extra):
        return {"subsystem": "com.apple.sandbox.reporting", "category": "violation", "eventMessage": message} | extra

    sample = [
        row("Violation: deny(1) file-read-data /usr/lib/dyld\nProcess: native-startup [42]\nPath: /private/not-reported"),
        row('Sandbox: native-startup(42) deny(1) file-read-data "/usr/lib/libSystem.B.dylib"'),
        row("Violation: deny(1) file-read-data <private>\nProcess: native-startup [42]"),
        row("Sandbox: native-startup(42) deny(1) file-read-data"),
        row("Sandbox: native-startup(42) deny(1) file-read-data /usr/lib/dyld/private"),
        row("Violation: deny(1) file-read-data /usr/lib/system/libsystem_sandbox.dylib\nProcess: native-startup [43]"),
        row("Violation: deny(1) file-read-data /usr/lib/system/libsystem_sandbox.dylib\nProcess: unrelated [42]"),
        row("Sandbox: native-startup(42) deny(1) file-read-data /usr/lib/system/libsystem_sandbox.dylib", subsystem="not.the.reporter"),
        row("Sandbox: native-startup(42) deny(1) file-read-data /usr/lib/system/libsystem_sandbox.dylib\nProcess: other [43]"),
    ]
    assert exact_loader_denials(json.dumps(sample), 42) == ("dyld image", "libSystem image", "target absent", "target redacted", "unknown target")
    assert exact_loader_denials(json.dumps(sample[:5]), 41) == ()
    assert exact_loader_denials("not JSON", 42) == ()


def test_loader_path_field_is_recognized_only_as_one_complete_known_path():
    def examine(target):
        return exact_loader_denials(
            json.dumps(
                [
                    {
                        "subsystem": "com.apple.sandbox.reporting",
                        "category": "violation",
                        "eventMessage": f"Sandbox: native-startup(42) deny(1) file-read-data {target}",
                    }
                ]
            ),
            42,
        )

    assert examine('path="/usr/lib/dyld"') == ("dyld image",)
    assert examine('path="<private>"') == ("target redacted",)
    assert examine('path="/usr/lib/dyld') == ("unknown target",)
    assert examine('path="/usr/lib/dyld" another-token') == ("unknown target",)
    assert examine('path="/private/preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e"') == ("preboot cryptex shared cache",)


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


def test_public_faulting_module_uses_only_exact_child_and_fixed_system_labels():
    report = {
        "pid": 42,
        "faultingThread": 1,
        "threads": [
            {"frames": [{"imageIndex": 3}]},
            {"frames": [{"imageIndex": 0}, {"imageIndex": False}, {"imageIndex": 1000}, {"imageIndex": 1}, {"imageIndex": 2}]},
        ],
        "usedImages": [
            {"name": "libsystem_kernel.dylib", "source": "S", "path": "/not-printed"},
            {"name": "libsystem_secinit.dylib", "path": "/usr/lib/system/libsystem_secinit.dylib", "symbol": "private-symbol"},
            {"name": "dyld", "path": "/private/untrusted-looking-system-image"},
            {"name": "libsystem_sandbox.dylib", "source": "S"},
        ],
    }

    def raw(value):
        return b"{}\n" + json.dumps(value).encode()

    assert termination_summary(raw(report), 41, include_module=True) is None
    assert termination_summary(raw(report), 42) == "termination category unavailable"
    assert termination_summary(raw(report), 42, include_module=True) == "termination category unavailable; security initializer"
    for fault in (True, -1, 5):
        assert termination_summary(raw(report | {"faultingThread": fault}), 42, include_module=True) == (
            "termination category unavailable; public crash module unavailable"
        )
    frames = [{"imageIndex": 2}, {"imageIndex": True}]
    assert termination_summary(raw(report | {"faultingThread": 0, "threads": [{"frames": frames}]}), 42, include_module=True) == (
        "termination category unavailable; no recognized public crash module"
    )
