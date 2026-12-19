"""Fixed-field crash diagnostics for synthetic native CI, never report paths or frames."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

_MAX_REPORT_BYTES = 1_048_576
_NAMESPACES = frozenset(
    {
        "DYLD",
        "CODESIGNING",
        "LIBSYSTEM",
        "SIGNAL",
        "SANDBOX",
        "WATCHDOG",
        "EXEC",
        "LIBXPC",
        "SECINIT",
        "GUARD",
        "TCC",
        "OBJC",
        "FOUNDATION",
        "SECURITY",
        "SELF_RESTRICT",
    }
)
_DENIAL_KINDS = frozenset({"file-read-data", "file-read-metadata", "file-map-executable", "mach-lookup", "process-exec", "process-fork", "sysctl-read"})
_PUBLIC_BOOT_SYSCTLS = frozenset(
    {
        "hw.activecpu",
        "hw.cachelinesize",
        "hw.cpusubtype",
        "hw.cputype",
        "hw.logicalcpu",
        "hw.machine",
        "hw.memsize",
        "hw.model",
        "hw.ncpu",
        "hw.pagesize",
        "hw.physicalcpu",
        "kern.osproductversion",
        "kern.osrelease",
        "kern.osvariant_status",
        "kern.osversion",
        "sysctl.proc_translated",
    }
)
_PUBLIC_BOOT_PATHS = (
    ("/System/Library/", "system-library"),
    ("/System/Cryptexes/OS/", "system-cryptex"),
    ("/System/Volumes/Preboot/Cryptexes/OS/", "preboot-cryptex"),
    ("/usr/lib/", "system-libraries"),
    ("/private/var/db/dyld/", "system-loader-cache"),
    ("/Library/Frameworks/Python.framework/", "python-framework"),
    ("/Library/Apple/System/Library/", "system-apple-library"),
    ("/usr/share/zoneinfo/", "system-timezone"),
    ("/private/var/db/timezone/", "system-timezone-data"),
    ("/private/var/folders/", "temporary-system-area"),
    ("/private/etc/", "system-configuration"),
    ("/etc/", "system-configuration"),
    ("/dev/", "system-device"),
)


def termination_summary(raw: bytes, child_pid: int) -> str | None:
    try:
        # macOS IPS starts with a one-line metadata object, then the payload.
        document = json.loads(raw.split(b"\n", 1)[1])
    except (ValueError, IndexError):
        return None
    if not isinstance(document, dict) or type(document.get("pid")) is not int or document["pid"] != child_pid:
        return None
    termination = document.get("termination")
    if not isinstance(termination, dict):
        return "termination category unavailable"
    namespace = termination.get("namespace")
    if not isinstance(namespace, str) or namespace not in _NAMESPACES:
        return "uncategorized termination"
    code = termination.get("code")
    return f"{namespace}/{code}" if type(code) is int and -(2**31) <= code <= 2**32 - 1 else namespace


def recent_termination(root: Path, child_pid: int, started: float) -> str:
    """Only call for an exact, synthetic CI child, not from Atlas itself."""
    for attempt in range(3):
        try:
            candidates = [p for p in root.glob("*.ips") if p.name.lower().startswith(("python", "sandbox-exec", "native-startup"))]
            for report in sorted(candidates)[-12:]:
                try:
                    attrs = report.stat()
                    if report.is_symlink() or attrs.st_mtime < started - 1 or attrs.st_size > _MAX_REPORT_BYTES:
                        continue
                    with report.open("rb") as stream:
                        raw = stream.read(_MAX_REPORT_BYTES + 1)
                    if len(raw) > _MAX_REPORT_BYTES:
                        continue
                    summary = termination_summary(raw, child_pid)
                    if summary is not None:
                        return summary
                except OSError:
                    continue
        except OSError:
            return "crash report inaccessible"
        if attempt != 2:
            time.sleep(0.5)
    return "no matching crash report"


def startup_denial_kinds(raw: str, child_pid: int, runtime_roots: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return coarse kinds only from messages naming the exact synthetic child."""
    try:
        entries = json.loads(raw)
    except ValueError:
        return ()
    if not isinstance(entries, list):
        return ()
    pattern = re.compile(rf"\bSandbox: [^\r\n()]{{1,64}}\({child_pid}\) deny\(\d+\) ([a-z-]+)\b(?: ([^\r\n]+))?")
    kinds = set()
    for row in entries:
        message = row.get("eventMessage") if isinstance(row, dict) else None
        if not isinstance(message, str) or not (match := pattern.search(message)) or match[1] not in _DENIAL_KINDS:
            continue
        kind, detail = match[1], (match[2] or "").strip()
        if kind == "sysctl-read":
            keys = sorted(set(re.findall(r"(?<![\w.])[\w.]+(?![\w.])", detail)) & _PUBLIC_BOOT_SYSCTLS)
            if keys:
                kinds.update(f"{kind}:{key}" for key in keys)
            else:
                kinds.add(kind)
            continue
        if kind.startswith("file-"):
            path = re.search(r'(?:^|[\s="])(/[^"\r\n]+)', detail)
            if path:
                scope = (
                    *_PUBLIC_BOOT_PATHS,
                    *((root.rstrip("/") + "/", "active-python-runtime") for root in runtime_roots if root.startswith("/") and root != "/"),
                )
                category = next((label for prefix, label in scope if path[1].startswith(prefix)), None)
                if category:
                    kinds.add(f"{kind}:{category}")
                    continue
        kinds.add(kind)
    return tuple(sorted(kinds))


def recent_startup_denials(child_pid: int) -> str:
    """Hosted CI only: no log entry, path, service name, or other PID is returned."""
    predicate = f'eventMessage CONTAINS "({child_pid}) deny(" AND eventMessage CONTAINS "Sandbox:"'
    try:
        result = subprocess.run(
            ["/usr/bin/log", "show", "--last", "2m", "--style", "json", "--info", "--predicate", predicate],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "denial log unavailable"
    if result.returncode or len(result.stdout) > _MAX_REPORT_BYTES:
        return "denial log unavailable"
    return ", ".join(startup_denial_kinds(result.stdout, child_pid, (sys.prefix, sys.base_prefix))) or "no matching denial kind"
