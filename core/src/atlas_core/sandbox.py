"""Operating-system enforcement that a process cannot open a network socket (the model worker's boundary: INTELLIGENCE_AND_PERFORMANCE.md section 5.4, INTERNET_AND_NETWORK_POLICY.md).

Linux: a seccomp filter, installed by the worker on itself before it loads anything, makes `socket()` fail for every domain except AF_UNIX and blocks `io_uring_setup` (which can
create sockets without the `socket` call). The filter cannot be removed (no_new_privs) and is inherited by every thread and child. macOS: the worker is launched under
`sandbox-exec` with a profile that denies network and writes. Its network denial (TCP connect and UDP send) is exercised by the isolated-worker tests where the profile runs; hosted macOS CI is not a gate (20 Dec 2026).
Anything else, or an architecture the filter does not know, FAILS CLOSED: the worker refuses to start instead of running unconfined.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import resource
import struct
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from . import confinement

PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2
AF_UNIX = 1
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_ALLOW = 0x7FFF0000
EPERM = 1
IO_URING_SETUP = 425  # the same number on x86-64 and arm64
ARCHES = {  # machine -> (AUDIT_ARCH, number of the socket syscall)
    "x86_64": (0xC000003E, 41),
    "aarch64": (0xC00000B7, 198),
}
# The macOS profile. Measured on macOS runners: a deny-by-default profile stops the Metal shader compiler (MLX then reports "No Metal device available"), and a read allow-list that starts
# from "deny everything" aborts Python at start-up, so the profile is allow-by-default with explicit denials: no network, no file writes (except /dev/null), no reading of the places private
# data lives (every user's home folder with Documents, Mail and browser data, external volumes, the temporary folders and root's home) except the model folder and the Python runtime's own
# folders, no executing a program that is not part of the Python runtime, and no Mach lookup except a measured list of ten services; known network-capable services are excluded, but proxy behaviour is not proven. NOT a least-privilege
# profile: reading system files outside those places, IOKit and signals stay allowed.
PRIVATE_READ_ROOTS = (
    "/Users",
    "/Volumes",
    "/private/tmp",
    "/private/var/tmp",
    "/private/var/folders",
    "/private/var/root",
    "/home",
    "/Library/Keychains",
    "/private/var/db/dslocal",
    "/Library/Logs/DiagnosticReports",
)
# The Mach services the sandboxed MLX worker may look up: MEASURED on a macOS runner (the CI macos-mlx job records
# the lookups used by load plus generation, then requires generation to succeed under a deny-all-lookups profile with
# only these allowed). The known network-capable services in NETWORK_SERVICES are not in this allowlist. This does not
# prove that no allowed service can proxy network access; the local-only guarantee remains unaccepted until the complete
# service surface is reviewed. The profile is not a least-privilege allowlist. Other hardware/macOS versions may need
# more; the worker then fails closed rather than widening this list.
MACH_ALLOWED = (
    "com.apple.CoreServices.coreservicesd",
    "com.apple.MTLCompilerService",
    "com.apple.analyticsd",
    "com.apple.cfprefsd.agent",
    "com.apple.cfprefsd.daemon",
    "com.apple.logd",
    "com.apple.lsd.mapdb",
    "com.apple.system.notification_center",
    "com.apple.system.opendirectoryd.libinfo",
    "com.apple.system.opendirectoryd.membership",
)
NETWORK_SERVICES = (  # known network-capable services; a test asserts none is in MACH_ALLOWED
    "com.apple.dnssd.service",
    "com.apple.SystemConfiguration.configd",
    "com.apple.SystemConfiguration.DNSConfiguration",
    "com.apple.networkd",
    "com.apple.nsurlsessiond",
    "com.apple.nsurlstoraged",
    "com.apple.cfnetwork.cfnetworkagent",
)


def _real(path: str) -> str:
    return os.path.realpath(path)


@dataclass(frozen=True)
class WorkerReadScope:
    """The read scope of a worker: its state and the sources it may read."""

    state: str
    sources: tuple[str, ...] = ()


def _ancestors(paths: Sequence[str]) -> tuple[str, ...]:
    """Every folder above the given paths, excluding the root, so Python can list the way to its own files (names only)."""
    found: set[str] = set()
    for path in paths:
        parent = os.path.dirname(path)
        while parent not in ("", "/") and parent not in found:
            if os.path.dirname(parent) not in (
                "",
                "/",
            ):  # top-level folders such as /Users are never listed: the worker's own confinement probe lists /Users and must be refused
                found.add(parent)
            parent = os.path.dirname(parent)
    return tuple(sorted(found))


def _paths_literal(paths: Sequence[str]) -> str:
    return "".join(f"(literal {json.dumps(path)})" for path in paths)


def _paths(paths: Sequence[str]) -> str:
    return "".join(f"(subpath {json.dumps(path)})" for path in paths)


def _private_data_rules(scope: WorkerReadScope, reads: Sequence[str]) -> str:
    state = _real(scope.state)
    sources = tuple(sorted(set(map(_real, scope.sources))))
    staged = os.path.join(state, "models", ".load")
    if _real(staged) != staged:
        raise SandboxUnavailable("model_staging_path_untrusted")
    exact = tuple(sorted(set(map(_real, reads))))
    for root in exact:
        if os.path.dirname(root) != staged:
            raise SandboxUnavailable("model_staging_path_untrusted")
        if any(os.path.commonpath((root, source)) in {source, root} for source in sources):
            raise SandboxUnavailable("model_staging_source_overlap")
    protected = _paths((state, *sources))
    # A model is an approved data file, not an executable library. A read exception
    # must not silently grant executable mappings of its directory or elsewhere in owner storage.
    deny = f"(deny file-map-executable {protected})(deny file-read-data {protected})"
    return deny + ("(allow file-read-data " + _paths(exact) + ")" if exact else "")


def _python_executables(python: str) -> tuple[str, ...]:
    """Interpreter and real framework launcher only, never every binary in the runtime tree."""
    roots = {_real(sys.prefix), _real(sys.base_prefix)}
    launchers = (os.path.join(root, "Resources", "Python.app", "Contents", "MacOS", "Python") for root in roots)
    real_python = _real(python)
    framework = {candidate for candidate in launchers if _real(candidate) == candidate and os.path.isfile(candidate)}
    return tuple(sorted({real_python, *framework}))


def mac_cpu_candidate_profile(
    read_roots: Sequence[str],
    *,
    module_roots: Sequence[str],
    owner_scope: WorkerReadScope,
    python: str,
) -> str:
    """Unqualified native CPU test profile. Never use as a silent replacement for the production MLX profile."""
    try:
        return _mac_strict_profile(read_roots, module_roots=module_roots, owner_scope=owner_scope, python=python)
    except SandboxUnavailable as exc:
        if str(exc) != "unbounded_strict_worker_scope":
            raise
        raise SandboxUnavailable("unbounded_cpu_worker_scope") from None


# What Python and the system loader need to start under "deny everything", measured on Mac runners: public system facts only, nothing of the owner's.
STARTUP_SYSCTLS = (
    '(allow sysctl-read (sysctl-name "hw.ncpu")(sysctl-name "hw.logicalcpu")(sysctl-name "hw.memsize")'
    '(sysctl-name "hw.pagesize")(sysctl-name "kern.osrelease")'
    # Hosted startup isolated these read-only OS/architecture identifiers.
    '(sysctl-name "hw.machine")(sysctl-name "kern.osproductversion")(sysctl-name "kern.osvariant_status")(sysctl-name "kern.bootargs")(sysctl-name "kern.iossupportversion")(sysctl-name "kern.ostype")(sysctl-name "kern.hostname")(sysctl-name "kern.version")(sysctl-name "hw.cpufamily")(sysctl-name "hw.cpusubfamily")(sysctl-name "hw.nperflevels")(sysctl-name "hw.perflevel0.name")(sysctl-name "hw.perflevel1.name"))'
)
CRYPTEXES = ("/System/Cryptexes/OS", "/System/Volumes/Preboot/Cryptexes/OS")  # where newer systems keep the shared system libraries


# Read-only shader support, without user caches, extensions, preferences daemons,
# networking, or the broad hardware rules used by a browser GPU process.
# Initial candidate, not native evidence:
# https://chromium.googlesource.com/chromium/src/sandbox/+/a2a1b9493bf10ad47e7bdcebad257082ea4488a1
METAL_CANDIDATE_RULES = (
    '(allow mach-lookup (xpc-service-name "com.apple.MTLCompilerService")'
    '(global-name "com.apple.MTLCompilerService"))'
    '(allow iokit-open (iokit-connection "IOGPU")(iokit-connection "IOAccelerator")'
    '(iokit-user-client-class "AGXDeviceUserClient")(iokit-user-client-class "IOSurfaceRootUserClient"))'
    '(allow file-read-data file-read-xattr (subpath "/System/Library/Extensions"))'  # read-only GPU driver resources (shader library)
    '(allow sysctl-read (sysctl-name "hw.model")(sysctl-name "hw.cachelinesize"))'
)


def mac_mlx_candidate_profile(
    read_roots: Sequence[str],
    *,
    module_roots: Sequence[str],
    owner_scope: WorkerReadScope,
    python: str,
) -> str:
    """An explicit MLX qualification candidate, with no silent broad fallback."""
    return _mac_strict_profile(
        read_roots,
        module_roots=module_roots,
        owner_scope=owner_scope,
        python=python,
        gpu_rules=METAL_CANDIDATE_RULES,
        system_roots=CRYPTEXES,
    )


def _mac_strict_profile(
    read_roots: Sequence[str],
    *,
    module_roots: Sequence[str],
    owner_scope: WorkerReadScope | None,
    python: str,
    gpu_rules: str = "",
    system_roots: tuple[str, ...] = (),
    read_files: Sequence[str] = (),
) -> str:
    runtime = tuple(sorted({*map(_real, (sys.prefix, sys.base_prefix, *module_roots)), "/System/Library", "/usr/lib", "/private/var/db/dyld", *system_roots}))
    data_roots = (*runtime, *map(_real, read_roots), "/usr/share/zoneinfo.default")
    if "/" in data_roots:
        raise SandboxUnavailable("unbounded_strict_worker_scope")
    executables = "".join(f"(literal {json.dumps(path)})" for path in _python_executables(python))
    return "".join(
        (
            "(version 1)(deny default)(deny network*)",
            "(allow file-read-metadata)",  # dyld/Python may inspect ancestors without consuming their data
            '(allow file-read-data (literal "/"))',  # Python opens the root folder at startup; only its top-level names are readable, not any file
            "(allow file-read-data "
            + _paths_literal(_ancestors((*runtime, *map(_real, read_roots))))
            + ")",  # folder names above the allowed roots, not their contents
            '(allow file-read-data (literal "/private/etc/passwd")(literal "/dev/dtracehelper"))',
            '(allow file-read-data (subpath "/private/var/db/timezone"))',
            '(allow file-read-data (subpath "/usr/share/locale"))',
            '(allow file-read-data (subpath "/usr/share/icu")(literal "/opt/homebrew/etc/openssl@3/openssl.cnf"))',  # read-only system text tables and TLS config  # the system language and character tables (public data, read-only)  # the system time-zone database (public data, read-only)
            '(allow ipc-posix-shm-read-data (ipc-posix-name "apple.shm.notification_center"))',
            "(allow system-info)",  # read-only system figures only (disk space, OS identifiers); no writes  # the user name Python reads at startup (read-only)
            "(allow file-read-data " + _paths(data_roots) + ")",
            "(allow file-map-executable " + _paths(runtime) + ")",
            '(allow file-read-data (literal "/dev/null")(literal "/dev/random")(literal "/dev/urandom"))',
            '(allow file-write-data (literal "/dev/null"))',
            "(allow process-exec* " + executables + ")",
            STARTUP_SYSCTLS,
            '(allow mach-lookup (global-name "com.apple.system.logger")(global-name "com.apple.logd")(global-name "com.apple.system.notification_center")(global-name "com.apple.system.opendirectoryd.libinfo"))',
            ("(allow file-read-data " + _paths_literal(sorted(set(map(_real, read_files)))) + ")") if read_files else "",
            gpu_rules,
            _private_data_rules(owner_scope, read_roots) if owner_scope is not None else "",
        )
    )


def mac_profile(
    read_roots: Sequence[str] = (),
    *,
    module_roots: Sequence[str] = (),
    owner_scope: WorkerReadScope | None = None,
    python: str | None = None,
) -> str:
    """The sandbox-exec profile text (rules are evaluated last-match-wins, so the exceptions follow the denials they relax)."""
    runtime = {_real(p) for p in (sys.prefix, sys.base_prefix)}
    readable = sorted({*runtime, *map(_real, read_roots), *map(_real, module_roots)})
    executables = _python_executables(python or sys.executable)
    quote = json.dumps  # an SBPL string is a double-quoted string with C-style escapes
    parts = [
        "(version 1)(allow default)",
        "(deny network*)",
        '(deny file-write*)(allow file-write* (literal "/dev/null"))',
        "(deny file-read-data " + "".join(f"(subpath {quote(p)})" for p in PRIVATE_READ_ROOTS) + ")",
        "(allow file-read-data "
        + "".join(f"(subpath {quote(p)})" for p in readable)
        + ")",  # explicit exceptions for denied private roots; allow-default still permits other reads
        "(deny process-exec*)(allow process-exec* " + "".join(f"(literal {quote(p)})" for p in executables) + ")",
        "(deny mach-lookup)(allow mach-lookup "
        + "".join(f"(global-name {quote(n)})" for n in MACH_ALLOWED)
        + ")",  # every lookup denied except the measured list
    ]
    if owner_scope is not None:
        # Apply AFTER ordinary runtime allowances, then allow only the live staged signed model folder.
        parts.append(_private_data_rules(owner_scope, read_roots))
    return "".join(parts)


def mac_document_profile(read_roots: Sequence[str], read_files: Sequence[str], executable: str) -> str:
    """Narrow byte-parser profile; unlike the model worker it needs no user or model data.

    Allow-by-default with explicit denials, the same design as the model worker's profile, which the model worker's profile used on macOS (hosted macOS CI is not a gate, 20 Dec 2026): a deny-all-reads profile followed by an allow list
    is killed by the dynamic loader before the interpreter runs on macOS 26.7.3 (exact-head CI, `startup` job), and no allow list tried there fixed it. The parser still has no network,
    no file writes (except /dev/null), no process execution except its own interpreter, no Mach lookups, and cannot read any private place (the owner's home, volumes, temporary folders, keychains,
    logs) or any of the Core's data except what it was given; it receives the document only on its standard input."""
    quote = json.dumps
    runtime = {_real(p) for p in read_roots} | {"/System/Library", "/usr/lib"}  # the dynamic loader and system libraries the interpreter needs
    real_executable = _real(executable)
    executables: tuple[str, ...] = (real_executable,)
    runtime_files: set[str] = set()
    if real_executable == _real(sys.executable):
        # The framework wrapper uses the exact Python.app launcher and
        # linked framework image. A separate native OCR helper gets neither.
        executables = _python_executables(executable)
        base = _real(sys.base_prefix)
        framework = os.path.join(base, "Python")
        if (
            os.path.basename(os.path.dirname(base)) == "Versions"
            and os.path.basename(os.path.dirname(os.path.dirname(base))) == "Python.framework"
            and _real(framework) == framework
            and os.path.isfile(framework)
        ):
            runtime_files.add(framework)
    files = sorted({_real(p) for p in read_files} | set(executables) | runtime_files | {"/dev/null"})
    allowed = "".join(f"(subpath {quote(p)})" for p in sorted(runtime)) + "".join(f"(literal {quote(p)})" for p in files)
    exec_only = "".join(f"(literal {quote(p)})" for p in executables)
    return "".join(
        (
            "(version 1)(allow default)",
            "(deny network*)(deny mach-lookup)",
            '(deny file-write*)(allow file-write* (literal "/dev/null"))',
            "(deny file-read-data " + "".join(f"(subpath {quote(p)})" for p in PRIVATE_READ_ROOTS) + ")",
            "(allow file-read-data " + allowed + ")",  # explicit exceptions inside the denied private roots (the interpreter may live under one)
            "(deny process-exec*)(allow process-exec* " + exec_only + ")",
        )
    )


def mac_document_strict_profile(read_roots: Sequence[str], read_files: Sequence[str], python: str) -> str:
    """Deny-by-default profile of the document reader: its own Python code only. The document arrives on standard input, so none of the owner's folders
    is readable, nothing but /dev/null is writable, and there is no network."""
    return _mac_strict_profile((), module_roots=read_roots, owner_scope=None, python=python, read_files=read_files)


# Run inside the profile, on this very Mac, before any document is opened: each thing the profile must refuse is really tried.
_DOCUMENT_PROOF = """
import json, os, socket, sys
found = {}
def tried(name, action):
    try:
        action()
        found[name] = "allowed"
    except PermissionError:
        found[name] = "refused"
    except OSError:
        found[name] = "unclear"
def run():
    child = os.fork()
    if child == 0:
        try:
            os.execv("/bin/echo", ["echo"])
        except PermissionError:
            os._exit(7)
        finally:
            os._exit(8)
    if os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 7:
        raise PermissionError
tried("read", lambda: open(sys.argv[1], "rb").read())
tried("list", lambda: os.listdir(os.path.dirname(sys.argv[1])))
tried("write", lambda: open(sys.argv[1] + ".new", "wb"))
tried("connect", lambda: socket.create_connection(("127.0.0.1", 9), 2))
tried("run", run)
print(json.dumps(found))
"""
_DOCUMENT_REFUSALS = dict.fromkeys(("connect", "list", "read", "run", "write"), "refused")
_PROOF_SECONDS = 30


@lru_cache(maxsize=4)
def _document_profile_proved(profile: str, python: str) -> None:
    """Prove the profile on this Mac: a stand-in private file, its folder, a local connection and another program must all be refused. Anything else, a
    profile that does not start included, raises and no document is opened. A failure is not remembered, so the next document tries again."""
    with tempfile.TemporaryDirectory(prefix="atlas-document-proof-") as place:
        private = os.path.join(_real(place), "private.txt")
        with open(private, "wb") as handle:
            handle.write(b"synthetic")
        command = ["/usr/bin/sandbox-exec", "-p", profile, python, "-I", "-S", "-B", "-c", _DOCUMENT_PROOF, private]
        try:
            done = subprocess.run(  # noqa: S603 - fixed program and arguments, no shell  # nosec B603
                command, stdin=subprocess.DEVNULL, capture_output=True, timeout=_PROOF_SECONDS, check=True, cwd="/", env={"LANG": "C"}
            )
            seen = json.loads(done.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise SandboxUnavailable("macos_document_profile_not_verified") from None
    if seen != _DOCUMENT_REFUSALS:
        raise SandboxUnavailable("macos_document_profile_not_verified")


def document_launch_prefix(read_roots: Sequence[str], read_files: Sequence[str], python: str) -> list[str]:
    """The command prefix that launches the document reader. On a Mac it is the deny-by-default profile, and only after that profile has refused every
    forbidden act on this same Mac (`_document_profile_proved`). A helper program other than Python has no such profile and stays refused."""
    if sys.platform == "darwin":
        exe = "/usr/bin/sandbox-exec"
        if not os.access(exe, os.X_OK):
            raise SandboxUnavailable("sandbox-exec")
        if _real(python) != _real(sys.executable):
            raise SandboxUnavailable("macos_document_profile_not_verified")
        profile = mac_document_strict_profile(read_roots, read_files, python)
        _document_profile_proved(profile, python)
        return [exe, "-p", profile]
    return launch_prefix()


class SandboxUnavailable(RuntimeError):
    """No enforced network denial is available here: the worker must not run."""


def _ins(code: int, jt: int, jf: int, k: int) -> bytes:
    return struct.pack("HBBI", code, jt, jf, k)


def filter_program(arch: int, socket_nr: int, *, allow_unix: bool = True) -> bytes:
    """Deny socket creation (optionally allowing AF_UNIX) and io_uring_setup on the expected architecture."""
    ld, jeq, ret = 0x20, 0x15, 0x06
    denied = _ins(ret, 0, 0, SECCOMP_RET_ERRNO | EPERM)
    return b"".join(
        [
            _ins(ld, 0, 0, 4),  # 0: arch
            _ins(jeq, 1, 0, arch),  # 1: right architecture? skip the kill
            _ins(ret, 0, 0, SECCOMP_RET_KILL_PROCESS),  # 2
            _ins(ld, 0, 0, 0),  # 3: syscall number
            _ins(jeq, 0, 1, IO_URING_SETUP),  # 4: io_uring_setup -> 5, else skip to 6
            _ins(ret, 0, 0, SECCOMP_RET_ERRNO | EPERM),  # 5
            _ins(jeq, 1, 0, socket_nr),  # 6: socket -> 8, else 7
            _ins(ret, 0, 0, SECCOMP_RET_ALLOW),  # 7
            _ins(ld, 0, 0, 16) if allow_unix else denied,  # 8: read the domain or refuse all sockets
            _ins(jeq, 1, 0, AF_UNIX),  # 9: AF_UNIX -> 11, else 10
            _ins(ret, 0, 0, SECCOMP_RET_ERRNO | EPERM),  # 10
            _ins(ret, 0, 0, SECCOMP_RET_ALLOW),  # 11
        ]
    )


def _load_seccomp(program: bytes) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise SandboxUnavailable("no_new_privs")
    buffer = ctypes.create_string_buffer(program, len(program))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    fprog = Fprog(len(program) // 8, ctypes.cast(buffer, ctypes.c_void_p))
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(fprog), 0, 0) != 0:
        raise SandboxUnavailable("seccomp")


def install_network_deny(*, allow_unix: bool = True) -> str:
    """Apply the filter to THIS process (and everything it starts). Returns the mechanism name, or raises SandboxUnavailable. Linux only; macOS uses `launch_prefix`."""
    if sys.platform == "darwin":
        return verify_launcher_sandbox()  # the confinement was applied from outside by `sandbox-exec`; this process asks the OS instead of believing anyone
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailable("platform")
    known = ARCHES.get(platform.machine())
    if known is None:
        raise SandboxUnavailable("architecture")
    _load_seccomp(filter_program(*known, allow_unix=allow_unix))
    return "seccomp"


# Linux filesystem confinement (Landlock, ABI 1 rights; the syscall numbers are the same on x86-64 and arm64). An allow-list only: every
# file access not granted below is refused by the kernel, including reads of the owner's stores and writes anywhere but /dev/null.
LANDLOCK_CREATE_RULESET_VERSION = 1 << 0
LANDLOCK_RULE_PATH_BENEATH = 1
SYS_LANDLOCK_CREATE_RULESET = 444
SYS_LANDLOCK_ADD_RULE = 445
SYS_LANDLOCK_RESTRICT_SELF = 446
LANDLOCK_ACCESS_FS_EXECUTE = 1 << 0
LANDLOCK_ACCESS_FS_WRITE_FILE = 1 << 1
LANDLOCK_ACCESS_FS_READ_FILE = 1 << 2
LANDLOCK_ACCESS_FS_READ_DIR = 1 << 3
LANDLOCK_ACCESS_FS_V1_ALL = (1 << 13) - 1  # every right the ABI 1 kernel knows; handling all of them denies everything not granted
LANDLOCK_FILE_RIGHTS = LANDLOCK_ACCESS_FS_EXECUTE | LANDLOCK_ACCESS_FS_WRITE_FILE | LANDLOCK_ACCESS_FS_READ_FILE  # the only rights valid on a non-directory
LANDLOCK_READ_RIGHTS = LANDLOCK_ACCESS_FS_EXECUTE | LANDLOCK_ACCESS_FS_READ_FILE | LANDLOCK_ACCESS_FS_READ_DIR
LANDLOCK_WRITE_RIGHTS = LANDLOCK_ACCESS_FS_WRITE_FILE | LANDLOCK_ACCESS_FS_READ_FILE
# The interpreter, its libraries and configuration; /proc/self is this process only (not /proc).
SYSTEM_READ_ROOTS = ("/usr", "/lib", "/lib64", "/etc", "/proc/self")
SYSTEM_FILE_GRANTS = {"/dev/null": LANDLOCK_WRITE_RIGHTS, "/dev/urandom": LANDLOCK_ACCESS_FS_READ_FILE}


class _LandlockAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class _LandlockPathBeneath(ctypes.Structure):
    _pack_ = 1  # the kernel's struct is packed: a u64 followed by a s32, 12 bytes
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def landlock_abi() -> int:
    """The Landlock ABI version the running kernel supports, or 0 when it is not available."""
    if not sys.platform.startswith("linux"):
        return 0
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    version = libc.syscall(SYS_LANDLOCK_CREATE_RULESET, None, 0, LANDLOCK_CREATE_RULESET_VERSION)
    return max(int(version), 0)


def filesystem_rules(read_roots: Sequence[str], module_roots: Sequence[str]) -> list[tuple[str, int]]:
    """The exact (path, rights) grants of the Linux worker: the interpreter's own folders and the module roots read-only, the staged model folder read-only, and /dev/null writable. Nothing else."""
    runtime = {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, os.path.dirname(os.path.realpath(sys.executable))}
    rules = [(os.path.realpath(p), LANDLOCK_READ_RIGHTS) for p in (*SYSTEM_READ_ROOTS, *runtime, *module_roots, *read_roots) if p]
    rules += list(SYSTEM_FILE_GRANTS.items())
    return rules


def install_filesystem_deny(read_roots: Sequence[str] = (), module_roots: Sequence[str] = (), write_roots: Sequence[str] = ()) -> str:
    """Apply the Landlock filesystem allow-list to THIS process (and every thread and child it starts). Returns "landlock", or raises SandboxUnavailable (fail closed).
    Linux only. The filter is irrevocable and inherited, like the seccomp filter; call it before reading any input the worker does not already need.
    `write_roots` are granted every filesystem right; only the browser worker's own temporary home (and shared memory) is passed there."""
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailable("platform")
    if landlock_abi() < 1:
        raise SandboxUnavailable("landlock_unavailable")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    attr = _LandlockAttr(LANDLOCK_ACCESS_FS_V1_ALL)
    ruleset = libc.syscall(SYS_LANDLOCK_CREATE_RULESET, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if ruleset < 0:
        raise SandboxUnavailable("landlock_ruleset")
    try:
        for path, granted in (*filesystem_rules(read_roots, module_roots), *((os.path.realpath(p), LANDLOCK_ACCESS_FS_V1_ALL) for p in write_roots)):
            if not os.path.exists(path):
                continue  # a runtime folder that this system does not have grants nothing
            rights = granted if os.path.isdir(path) else granted & LANDLOCK_FILE_RIGHTS  # directory-only rights are invalid on a file
            parent = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                beneath = _LandlockPathBeneath(rights, parent)
                if libc.syscall(SYS_LANDLOCK_ADD_RULE, ruleset, LANDLOCK_RULE_PATH_BENEATH, ctypes.byref(beneath), 0) != 0:
                    raise SandboxUnavailable("landlock_rule")
            finally:
                os.close(parent)
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise SandboxUnavailable("no_new_privs")
        if libc.syscall(SYS_LANDLOCK_RESTRICT_SELF, ruleset, 0) != 0:
            raise SandboxUnavailable("landlock_restrict")
    finally:
        os.close(ruleset)
    return "landlock"


# Landlock ABI 4 adds TCP rules. A separate ruleset handles only TCP bind and connect, so it composes with the filesystem one.
LANDLOCK_RULE_NET_PORT = 2
LANDLOCK_ACCESS_NET_BIND_TCP = 1 << 0
LANDLOCK_ACCESS_NET_CONNECT_TCP = 1 << 1
LANDLOCK_NET_ABI = 4
DOMAIN_IPV4, DOMAIN_IPV6 = 2, 10


class _LandlockNetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64), ("handled_access_net", ctypes.c_uint64)]


class _LandlockNetPort(ctypes.Structure):
    _fields_ = [("allowed_access", ctypes.c_uint64), ("port", ctypes.c_uint64)]


def restrict_outbound_tcp(ports: Sequence[int]) -> str:
    """THIS process may afterwards connect TCP only to `ports` and may bind (listen on) none. Needs Landlock ABI 4; fails closed without it."""
    if landlock_abi() < LANDLOCK_NET_ABI:
        raise SandboxUnavailable("landlock_network_unavailable")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    attr = _LandlockNetAttr(0, LANDLOCK_ACCESS_NET_BIND_TCP | LANDLOCK_ACCESS_NET_CONNECT_TCP)
    ruleset = libc.syscall(SYS_LANDLOCK_CREATE_RULESET, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if ruleset < 0:
        raise SandboxUnavailable("landlock_ruleset")
    try:
        for port in ports:
            rule = _LandlockNetPort(LANDLOCK_ACCESS_NET_CONNECT_TCP, port)
            if libc.syscall(SYS_LANDLOCK_ADD_RULE, ruleset, LANDLOCK_RULE_NET_PORT, ctypes.byref(rule), 0) != 0:
                raise SandboxUnavailable("landlock_rule")
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise SandboxUnavailable("no_new_privs")
        if libc.syscall(SYS_LANDLOCK_RESTRICT_SELF, ruleset, 0) != 0:
            raise SandboxUnavailable("landlock_restrict")
    finally:
        os.close(ruleset)
    return "landlock_tcp"


def install_internet_only_sockets() -> str:
    """seccomp for the public fetch worker: `socket()` only for IPv4 and IPv6, so it cannot open a local (AF_UNIX) socket to the Core or any other service; io_uring is refused."""
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailable("platform")
    known = ARCHES.get(platform.machine())
    if known is None:
        raise SandboxUnavailable("architecture")
    arch, socket_nr = known
    ld, jeq, ret = 0x20, 0x15, 0x06
    refuse, allow = _ins(ret, 0, 0, SECCOMP_RET_ERRNO | EPERM), _ins(ret, 0, 0, SECCOMP_RET_ALLOW)
    program = b"".join(
        [
            _ins(ld, 0, 0, 4),
            _ins(jeq, 1, 0, arch),
            _ins(ret, 0, 0, SECCOMP_RET_KILL_PROCESS),
            _ins(ld, 0, 0, 0),
            _ins(jeq, 0, 1, IO_URING_SETUP),
            refuse,
            _ins(jeq, 1, 0, socket_nr),
            allow,
            _ins(ld, 0, 0, 16),  # the socket domain
            _ins(jeq, 2, 0, DOMAIN_IPV4),
            _ins(jeq, 1, 0, DOMAIN_IPV6),
            refuse,
            allow,
        ]
    )
    _load_seccomp(program)
    return "seccomp_inet"


_OWNER_PLACES = (
    "/",
    "/Users",
    "/Volumes",
    "/home",
    "/Library/Keychains",
    "/private/var/root",
    "/private/var/db/dslocal",
    "/private/tmp",
    "/private/var/tmp",
    "/private/var/folders",
)


def _owner_place(path: str) -> bool:
    """True for the root of the disk or the owner's data (and the system temporary roots themselves). A worker's own folder beneath a temporary root is fine."""
    return path in _OWNER_PLACES or any(
        path.startswith(place + "/") for place in ("/Users", "/Volumes", "/home", "/Library/Keychains", "/private/var/root", "/private/var/db/dslocal")
    )


def mac_worker_candidate_profile(
    read_roots: Sequence[str],
    *,
    python: str,
    remote_https: bool,
    executables: Sequence[str] = (),
    writable: Sequence[str] = (),
) -> str:
    """macOS deny-by-default candidate for the internet-facing (`remote_https`) and untrusted-input workers. No private path is readable, nothing is
    writable but /dev/null (and the worker's own `writable` folder), and only a worker with `remote_https` may connect out, to port 443. `executables` adds
    the worker's own helper program (the browser). NOT qualified and not launched by default: a Mac must run it first."""
    runtime = tuple(sorted({*map(_real, (sys.prefix, sys.base_prefix, *read_roots)), "/System/Library", "/usr/lib", "/private/var/db/dyld", *CRYPTEXES}))
    if "/" in runtime:
        raise SandboxUnavailable("unbounded_strict_worker_scope")
    write_roots = tuple(sorted({_real(p) for p in writable}))
    if any(_owner_place(p) for p in write_roots):
        raise SandboxUnavailable("unbounded_worker_write_scope")
    network = '(allow network-outbound (remote tcp "*:443"))(allow file-read-data (subpath "/private/etc/ssl"))' if remote_https else ""
    helpers = {_real(p) for p in executables}
    if any(_owner_place(p) for p in helpers):
        raise SandboxUnavailable("unbounded_worker_exec_scope")
    return "".join(
        (
            "(version 1)(deny default)",
            "(allow file-read-metadata)(allow system-info)",
            '(allow file-read-data (literal "/")(literal "/private/etc/passwd")(literal "/dev/dtracehelper")(subpath "/private/var/db/timezone")(subpath "/usr/share/locale"))',
            "(allow file-read-data " + _paths_literal(_ancestors(runtime)) + ")",
            "(allow file-read-data " + _paths(runtime) + ")",
            "(allow file-map-executable " + _paths(runtime) + ")",
            '(allow file-read-data (literal "/dev/null")(literal "/dev/random")(literal "/dev/urandom"))',
            '(allow file-write-data (literal "/dev/null"))',
            ("(allow file-write* " + _paths(write_roots) + ")") if write_roots else "",
            "(allow process-exec* " + "".join(f"(literal {json.dumps(p)})" for p in sorted({*_python_executables(python), *helpers})) + ")",
            STARTUP_SYSCTLS,
            network,
        )
    )


def mac_parser_candidate_profile(python: str) -> str:
    """Candidate for the public HTML/feed parser process: no network, nothing writable, no private read (`public_parser`)."""
    return mac_worker_candidate_profile([], python=python, remote_https=False)


def mac_document_candidate_profile(python: str) -> str:
    """Candidate for the document parser process: it receives the document on stdin, so no network, nothing writable, no private read.
    The separate native OCR helper the document worker may start is NOT covered here: it needs its own profile, verified on a Mac."""
    return mac_worker_candidate_profile([], python=python, remote_https=False)


def mac_browser_candidate_profile(read_roots: Sequence[str], *, python: str, executable: str, home: str) -> str:
    """Candidate for the browser worker: outbound 443 only (pages are checked by the Core before the worker is asked), its own Chromium read-only
    and its own empty home the only writable folder. `executable` is the browser program it starts; `home` is the worker's temporary home."""
    return mac_worker_candidate_profile(read_roots, python=python, remote_https=True, executables=(executable,), writable=(home,))


# Linux worker resource bounds (SEC-04 "bounded access/resource"). The worker writes only to /dev/null, so a zero file-size limit and
# no core dump cost it nothing; the descriptor cap is far above what a staged model folder needs. CPU time and address space are NOT capped
# here: a model worker is long-lived and a fixed cap would end a legitimate load or stream, so those bounds stay with the caller's timeouts.
RESOURCE_BOUNDS = {"RLIMIT_CORE": 0, "RLIMIT_FSIZE": 0, "RLIMIT_NOFILE": 256}


def install_resource_bounds() -> dict[str, int]:
    """Lower this process's core-dump size, file-size and open-descriptor limits to RESOURCE_BOUNDS (Linux only; lowering is irreversible, like the filters).
    Returns the soft limit now in force for each bound. A limit the hard ceiling already tightens is kept at the ceiling; nothing is ever raised."""
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailable("platform")
    applied: dict[str, int] = {}
    for name, cap in RESOURCE_BOUNDS.items():
        kind = getattr(resource, name)
        soft, hard = resource.getrlimit(kind)
        top = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        target = top if soft == resource.RLIM_INFINITY else min(top, soft)
        try:
            resource.setrlimit(kind, (target, top))
        except (ValueError, OSError):
            raise SandboxUnavailable("resource_bounds") from None
        applied[name] = target
    return applied


def verify_launcher_sandbox(checks: dict[str, Callable[[], object]] | None = None) -> str:
    """macOS: the worker must be running under the `sandbox-exec` profile. Nothing the caller says counts (there is no flag for it): `confinement` has the worker attempt a network connect, a
    file write and a read of /Users, and it refuses to run unless the operating system refuses all three. Any other result, including a probe that cannot be made, fails closed."""
    try:
        return confinement.verify(checks)
    except confinement.ConfinementFailed as failure:
        raise SandboxUnavailable(str(failure)) from None


def launch_prefix(
    read_roots: Sequence[str] = (),
    *,
    module_roots: Sequence[str] = (),
    owner_scope: WorkerReadScope | None = None,
    python: str | None = None,
    strict_cpu_candidate: bool = False,
    strict_mlx_candidate: bool = False,
) -> list[str]:
    """What must precede the worker's command line so the OS confines it from the start. Empty on Linux (the worker confines itself); `sandbox-exec` on macOS with a profile that lets the
    worker read none of the private places except `read_roots` (the staged model folder) and its Python runtime (network and write denial CI-verified on a macOS runner; allow-default still permits other system-file reads).

    Fail-closed (22 Dec 2026): on macOS the default profile is NOT launched; this raises `SandboxUnavailable` (`macos_profile_not_verified`) until a least-privilege profile is verified on a Mac. The macOS model and document paths are therefore unavailable, not working. The strict candidates are opt-in and still unverified."""
    if strict_cpu_candidate and strict_mlx_candidate:
        raise SandboxUnavailable("conflicting_model_sandbox_profiles")
    if sys.platform == "darwin":
        exe = "/usr/bin/sandbox-exec"
        if not os.access(exe, os.X_OK):
            raise SandboxUnavailable("sandbox-exec")
        if strict_mlx_candidate:
            if owner_scope is None:
                raise SandboxUnavailable("unbounded_strict_worker_scope")
            return [exe, "-p", mac_mlx_candidate_profile(read_roots, module_roots=module_roots, owner_scope=owner_scope, python=python or sys.executable)]
        if strict_cpu_candidate:
            if owner_scope is None:
                raise SandboxUnavailable("unbounded_cpu_worker_scope")
            return [exe, "-p", mac_cpu_candidate_profile(read_roots, module_roots=module_roots, owner_scope=owner_scope, python=python or sys.executable)]
        # Fail closed (owner decision, 22 Dec 2026): the allow-by-default profile is not an accepted isolation boundary (PR #8 sandbox threads).
        # The worker is refused until a least-privilege profile is verified on a Mac; the strict candidates above stay opt-in.
        raise SandboxUnavailable("macos_profile_not_verified")
    if strict_mlx_candidate:
        raise SandboxUnavailable("strict_mlx_candidate_requires_macos")
    if strict_cpu_candidate:
        raise SandboxUnavailable("strict_cpu_candidate_requires_macos")
    if sys.platform.startswith("linux"):
        return []
    raise SandboxUnavailable("platform")
