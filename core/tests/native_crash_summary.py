"""Fixed-field crash diagnostics for synthetic native CI, never report paths or frames."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime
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


_PUBLIC_CRASH_MODULES = (
    ("libsystem_secinit.dylib", "/usr/lib/system/libsystem_secinit.dylib", "security initializer"),
    ("libsystem_sandbox.dylib", "/usr/lib/system/libsystem_sandbox.dylib", "sandbox runtime"),
    ("dyld", "/usr/lib/dyld", "dynamic loader"),
    ("libdyld.dylib", "/usr/lib/system/libdyld.dylib", "dynamic loader"),
    ("libsystem_kernel.dylib", "/usr/lib/system/libsystem_kernel.dylib", "system runtime"),
)

_EXACT_LOADER_FILES = {
    "/usr/lib/dyld": "dyld image",
    "/usr/lib/libSystem.B.dylib": "libSystem image",
    "/usr/lib/system/libsystem_secinit.dylib": "security initializer image",
    "/usr/lib/system/libsystem_sandbox.dylib": "sandbox runtime image",
    "/System/Library/dyld/dyld_shared_cache_arm64e": "system shared cache",
    "/System/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e": "cryptex shared cache",
    "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e": "preboot cryptex shared cache",
    "/private/preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e": "preboot cryptex shared cache",
    "/private/var/db/dyld/dyld_shared_cache_arm64e": "loader cache file",
}


def _matched_document(raw: bytes, child_pid: int) -> dict[str, object] | None:
    if len(raw) > _MAX_REPORT_BYTES:
        return None
    try:
        # macOS IPS starts with a one-line metadata object, then the payload.
        document = json.loads(raw.split(b"\n", 1)[1])
    except (ValueError, IndexError, RecursionError):
        return None
    if not isinstance(document, dict) or type(document.get("pid")) is not int or document["pid"] != child_pid:
        return None
    return document


def _public_faulting_module(document: dict[str, object]) -> str:
    threads, images, fault = document.get("threads"), document.get("usedImages"), document.get("faultingThread")
    if not isinstance(threads, list) or not isinstance(images, list) or type(fault) is not int:
        return "public crash module unavailable"
    if not (0 <= fault < len(threads) <= 128 and len(images) <= 4096):
        return "public crash module unavailable"
    thread = threads[fault]
    frames = thread.get("frames") if isinstance(thread, dict) else None
    if not isinstance(frames, list) or len(frames) > 2048:
        return "public crash module unavailable"
    present = set()
    for frame in frames[:24]:
        index = frame.get("imageIndex") if isinstance(frame, dict) else None
        if type(index) is not int or not 0 <= index < len(images):
            continue
        image = images[index]
        if not isinstance(image, dict):
            continue
        # Compare known paths in memory; do not emit image names, paths, or frames.
        for name, path, label in _PUBLIC_CRASH_MODULES:
            if image.get("name") == name and (image.get("source") in ("S", "C") or image.get("path") == path):
                present.add(label)
    return next((label for _, _, label in _PUBLIC_CRASH_MODULES if label in present), "no recognized public crash module")


def termination_summary(raw: bytes, child_pid: int, *, include_module: bool = False) -> str | None:
    document = _matched_document(raw, child_pid)
    if document is None:
        return None
    summary = _termination_category(document)
    if include_module:
        return f"{summary}; {_public_faulting_module(document)}"
    return summary


def _termination_category(document: dict[str, object]) -> str:
    termination = document.get("termination")
    if not isinstance(termination, dict):
        return "termination category unavailable"
    namespace = termination.get("namespace")
    if not isinstance(namespace, str) or namespace not in _NAMESPACES:
        return "uncategorized termination"
    code = termination.get("code")
    return f"{namespace}/{code}" if type(code) is int and -(2**31) <= code <= 2**32 - 1 else namespace


def recent_termination(root: Path, child_pid: int, started: float, *, include_module: bool = False) -> str:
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
                    summary = termination_summary(raw, child_pid, include_module=include_module)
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


def _fixed_loader_target(detail: str) -> str:
    bare = detail.strip()
    if field := re.fullmatch(r'path[ \t]*=[ \t]*(?:"([^"\r\n]*)"|([^ \t"\r\n]+))', bare):
        bare = field[1] if field[1] is not None else field[2]
    elif quoted := re.fullmatch(r'"([^"\r\n]*)"', bare):
        bare = quoted[1]
    return _EXACT_LOADER_FILES.get(bare, "target redacted" if bare == "<private>" else "unknown target" if bare else "target absent")


def exact_loader_denials(raw: str, child_pid: int) -> tuple[str, ...]:
    """Apple's diagnostic reporter format, only for the inert native-startup fixture."""
    if child_pid <= 0 or len(raw) > _MAX_REPORT_BYTES:
        return ()
    try:
        entries = json.loads(raw)
    except (ValueError, RecursionError):
        return ()
    if not isinstance(entries, list) or len(entries) > 1024:
        return ()
    process = re.compile(rf"(?m)^Process: native-startup \[{child_pid}\][ \t]*$")
    violation = re.compile(r"(?m)^Violation: deny\(\d+\) file-read-data(?:[ \t]+([^\r\n]*))?$")
    header = re.compile(rf"(?m)^Sandbox: native-startup\({child_pid}\) deny\(\d+\) file-read-data(?:[ \t]+([^\r\n]*))?$")
    targets: set[str] = set()
    for row in entries:
        if not isinstance(row, dict) or row.get("subsystem") != "com.apple.sandbox.reporting" or row.get("category") != "violation":
            continue
        message = row.get("eventMessage")
        if not isinstance(message, str) or len(message) > 32768:
            continue
        if re.search(r"(?m)^Process:", message):
            if len(re.findall(r"(?m)^Process:", message)) != 1 or not process.search(message):
                continue
            match = violation.search(message)
        else:
            match = header.search(message)
        if match:
            targets.add(_fixed_loader_target(match[1] or ""))
    return tuple(sorted(targets))


def recent_exact_loader_denials(child_pid: int, started: float, finished: float) -> str:
    """Read only bounded hosted diagnostic reports for the disposable native sentinel."""
    if not (child_pid > 0 and 0 <= finished - started <= 15):
        return "report window unavailable"
    stamp = "%Y-%m-%d %H:%M:%S"
    start = datetime.fromtimestamp(started - 1).strftime(stamp)
    end = datetime.fromtimestamp(max(finished + 1, started + 2)).strftime(stamp)
    predicate = (
        'subsystem == "com.apple.sandbox.reporting" AND category == "violation" '
        f'AND (eventMessage CONTAINS "native-startup({child_pid})" OR eventMessage CONTAINS "native-startup [{child_pid}]")'
    )
    try:
        result = subprocess.run(
            ["/usr/bin/log", "show", "--start", start, "--end", end, "--style", "json", "--info", "--debug", "--predicate", predicate],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return "detailed denial report unavailable"
    if result.returncode or len(result.stdout) > _MAX_REPORT_BYTES:
        return "detailed denial report unavailable"
    return ", ".join(exact_loader_denials(result.stdout, child_pid)) or "no matching detailed file denial"
