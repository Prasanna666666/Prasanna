"""Compare existing Atlas startup policies on hosted macOS, with no user input or model data."""

from __future__ import annotations

import inspect
import json
import os
import platform
import plistlib
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas_core import document_worker, sandbox
from atlas_core.isolated import IsolatedEngine

ROOT = Path(__file__).resolve().parents[1]
SENTINEL = (
    "print('interpreter', flush=True); from atlas_core import sandbox; "
    "print('imports', flush=True); sandbox.install_network_deny(allow_unix=False); print('attested', flush=True)"
)
PHASES = ("attested", "imports", "interpreter", "native-main")
BOOT_TIMEOUT = 10


def startup_result(stdout: bytes, exit_code: int) -> dict[str, int | str]:
    lines = stdout.splitlines()
    phase = next((name for name in PHASES if name.encode() in lines), "before interpreter")
    return {"phase": phase, "exit": exit_code}


def startup_stderr_category(stderr: bytes) -> str:
    sample = stderr[:16384].lower()
    if b"library not loaded" in sample or b"symbol not found" in sample or b"dyld[" in sample:
        return "dynamic loader"
    if b"fatal python error" in sample:
        return "Python initialization"
    if b"sandbox-exec:" in sample or b"sandbox_init:" in sample:
        return "sandbox launcher"
    return "unclassified stderr" if sample else "no stderr"


def finish(process: subprocess.Popen[bytes], started: float, *, exact_native_sentinel: bool = False, collect_system_logs: bool = True) -> dict[str, int | str]:
    try:
        stdout, stderr = process.communicate(timeout=BOOT_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return {"phase": "timed out", "exit": process.returncode}
    finished = time.time()
    report = startup_result(stdout, process.returncode)
    if report["exit"] != 0:
        if stderr is not None:
            report["stderr_category"] = startup_stderr_category(stderr)
        if not collect_system_logs:
            return report
        sys.path.insert(0, str(ROOT / "tests"))
        try:
            from native_crash_summary import recent_startup_denials, recent_termination

            report["public_denial_summary"] = recent_startup_denials(process.pid)
            if report["phase"] == "before interpreter" and process.returncode < 0:
                crash_directory = Path.home() / "Library" / "Logs" / "DiagnosticReports"
                report["termination_category"] = recent_termination(crash_directory, process.pid, started, include_module=True)
                if exact_native_sentinel:
                    from native_crash_summary import recent_exact_loader_denials

                    report["exact_loader_denial"] = recent_exact_loader_denials(process.pid, started, finished)
        finally:
            sys.path.pop(0)
    return report


def document_environment(imports: list[str]) -> dict[str, str]:
    return {"PYTHONPATH": os.pathsep.join(imports), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def document_startup(exact_files: tuple[str, ...] = (), public_roots: tuple[str, ...] = (), *, collect_system_logs: bool = True) -> dict[str, int | str]:
    roots, files, imports = document_worker._runtime_paths()
    prefix = sandbox.document_launch_prefix([*roots, *public_roots], [*files, *exact_files], sys.executable)
    started = time.time()
    with subprocess.Popen(  # noqa: S603 - fixed runtime and sentinel
        [*prefix, sys.executable, "-P", "-S", "-c", SENTINEL],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,  # Synthetic child; only a fixed category is reported.
        env=document_environment(imports),
        cwd="/",
    ) as process:
        return finish(process, started, collect_system_logs=collect_system_logs)


def native_document_startup(directory: Path) -> dict[str, int | str]:
    """Synthetic boundary control; never a production parser or qualification."""
    native_binary = directory.resolve() / "native-startup"
    source = b"""#include <unistd.h>
int main(void) {
    const char marker[] = "native-main\\n";
    _exit(write(STDOUT_FILENO, marker, sizeof marker - 1) == (ssize_t)(sizeof marker - 1) ? 0 : 1);
}
"""
    try:
        built = subprocess.run(  # noqa: S603 - fixed synthetic program, never owner input
            ["/usr/bin/clang", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", str(native_binary)],
            input=source,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"phase": "native probe build unavailable", "exit": 2}
    if built.returncode != 0:
        return {"phase": "native probe build failed", "exit": built.returncode}
    try:
        _, _, imports = document_worker._runtime_paths()
        prefix = sandbox.document_launch_prefix((), (), str(native_binary))
        started = time.time()
        with subprocess.Popen(  # noqa: S603 - newly built fixed sentinel
            [*prefix, str(native_binary)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=document_environment(imports),
            cwd="/",
        ) as process:
            return finish(process, started, exact_native_sentinel=True)
    except (OSError, sandbox.SandboxUnavailable):
        return {"phase": "native probe launch unavailable", "exit": 2}


def compile_boundary_fixture(directory: Path) -> dict[str, str]:
    """Synthetic targets only. Never sign, run, or install them here."""
    fixture = ROOT / "tools" / "fixtures" / "parser_boundary"
    results = {"host": "not compiled", "service": "not compiled"}
    try:
        if plistlib.loads((fixture / "FixtureService.entitlements").read_bytes()) != {"com.apple.security.app-sandbox": True}:
            return dict.fromkeys(results, "unexpected entitlement declaration")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return dict.fromkeys(results, "entitlement declaration unavailable")
    for key, name, flags in (("host", "FixtureHost", []), ("service", "FixtureService", ["-D", "FIXTURE_SERVICE"])):
        try:
            built = subprocess.run(  # noqa: S603 - fixed compiler arguments and synthetic source
                [
                    "/usr/bin/xcrun",
                    "swiftc",
                    "-parse-as-library",
                    "-target",
                    "arm64-apple-macosx15.0",
                    *flags,
                    str(fixture / "BoundaryProbe.swift"),
                    "-o",
                    str(directory / name),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=45,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            results[key] = "compiler unavailable"
        else:
            results[key] = "compiled only" if built.returncode == 0 else "compile failed"
    return results


def synthetic_spawn(engine: IsolatedEngine, command: list[str]) -> subprocess.Popen[bytes]:
    """Keep the original probe runnable with older packaged Core builds."""
    spawn = engine._spawn
    if "capture_diagnostic_stderr" in inspect.signature(spawn).parameters:
        return spawn(command, capture_diagnostic_stderr=True)
    return spawn(command)


def model_startup(engine: IsolatedEngine, *, collect_system_logs: bool = True) -> dict[str, int | str]:
    command = engine._command()
    started = time.time()
    with synthetic_spawn(engine, [*command[: command.index("-m")], "-c", SENTINEL]) as process:
        return finish(process, started, collect_system_logs=collect_system_logs)


def model_startup_without_ambient_paths(engine: IsolatedEngine) -> dict[str, int | str]:
    """Synthetic comparison: identical policy and interpreter, no HOME or TMPDIR."""
    command = engine._command()
    argv = [*command[: command.index("-m")], "-c", SENTINEL]
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C",
        "PYTHONPATH": os.pathsep.join(engine._module_roots()),
        "PYTHONNOUSERSITE": "1",
    }
    started = time.time()
    with subprocess.Popen(  # noqa: S603 - identical candidate and fixed synthetic sentinel
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        env=env,
        close_fds=True,
        cwd="/",
    ) as process:
        return finish(process, started)


def paired_policies(baseline: str, document: str, cpu: str) -> dict[str, str]:
    """Keep the established compatibility policy and add one restriction at a time."""
    read_start = document.find("(deny file-read-data)")
    if read_start < 0:  # the document profile no longer has the deny-all-reads form this control isolated
        read_start = document.index("(deny file-read-data ")
    read_end = document.index("(deny process-exec*)", read_start)
    syscall_start = cpu.index("(allow sysctl-read")
    syscall_end = cpu.index("(allow mach-lookup", syscall_start)
    return {
        "compatibility_control": baseline,
        "plus_document_read_boundary": baseline + document[read_start:read_end],
        "plus_no_mach_lookup": baseline + "(deny mach-lookup)",
        "plus_cpu_system_read_boundary": baseline + "(deny sysctl-read)" + cpu[syscall_start:syscall_end],
    }


def paired_startup(scope: sandbox.WorkerReadScope) -> dict[str, dict[str, int | str]]:
    engine = IsolatedEngine("mlx", owner_scope=scope)
    command = engine._command()
    profile_index = command.index("-p") + 1
    before_module = command[: command.index("-m")]
    roots, files, _ = document_worker._runtime_paths()
    document = sandbox.mac_document_profile(roots, files, sys.executable)
    cpu = sandbox.mac_cpu_candidate_profile((), module_roots=engine._module_roots(), owner_scope=scope, python=sys.executable)
    reports = {}
    for label, profile in paired_policies(command[profile_index], document, cpu).items():
        control = before_module.copy()
        control[profile_index] = profile + sandbox._private_data_rules(scope, ())
        started = time.time()
        with synthetic_spawn(engine, [*control, "-c", SENTINEL]) as process:
            reports[label] = finish(process, started)
    return reports


def document_public_startup_controls() -> dict[str, dict[str, int | str]]:
    """Public CI bootstrap controls only; no document, model, or production fallback."""
    libraries = (
        "/private/var/db/dyld",
        "/System/Cryptexes/OS",
        "/System/Volumes/Preboot/Cryptexes/OS",
        "/Library/Apple/System/Library",
    )
    entropy = ("/dev/random", "/dev/urandom")
    locale_roots = ("/usr/share/zoneinfo.default", "/private/var/db/timezone")
    runtime = tuple(sorted({os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)}))
    if "/" in runtime:
        raise RuntimeError("unbounded synthetic runtime control refused")
    return {
        "plus_public_loader_roots": document_startup(public_roots=libraries),
        "plus_public_entropy_and_timezone": document_startup(exact_files=entropy, public_roots=locale_roots),
        "plus_active_python_runtime": document_startup(public_roots=runtime),
        "combined_public_boot_inputs": document_startup(exact_files=entropy, public_roots=(*libraries, *locale_roots, *runtime)),
    }


def local_bundle_startup() -> int:
    """Run only synthetic exact-policy sentinels. Do not query logs or owner files."""
    runtime = Path(sys.base_prefix).resolve()
    executable = Path(sys.executable).resolve()
    if (
        sys.platform != "darwin"
        or platform.machine() != "arm64"
        or runtime.parts[-3:] != ("Contents", "Resources", "python")
        or runtime.parents[2].suffix != ".app"
        or executable.parent != runtime / "bin"
        or not executable.is_file()
    ):
        print("Run this check using Atlas.app’s bundled Python on an Apple-silicon Mac.", file=sys.stderr)
        return 2
    try:
        with TemporaryDirectory(prefix="atlas-local-startup-") as directory:
            scope = sandbox.WorkerReadScope(directory)
            checks = {
                "document": document_startup(collect_system_logs=False),
                "local_ai": model_startup(IsolatedEngine("mlx", strict_mlx_candidate=True, owner_scope=scope), collect_system_logs=False),
            }
    except (OSError, ValueError, sandbox.SandboxUnavailable, subprocess.SubprocessError):
        print("Atlas could not start the synthetic check.", file=sys.stderr)
        return 2
    print(json.dumps(checks, sort_keys=True))
    return int(any(outcome["phase"] != "attested" or outcome["exit"] != 0 for outcome in checks.values()))


def main() -> int:
    if sys.argv[1:] == ["--local-bundle"]:
        return local_bundle_startup()
    if sys.argv[1:]:
        print("Usage: hosted_apple_startup.py [--local-bundle]", file=sys.stderr)
        return 2
    if sys.platform != "darwin" or platform.machine() != "arm64" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("Startup comparison runs only on GitHub-hosted Apple silicon.", file=sys.stderr)
        return 2
    from hosted_apple_boundary import qualify_fixture
    from hosted_document_reader import probe as replacement_probe

    sys.path.insert(0, str(ROOT / "tests"))
    try:
        replacement_status = replacement_probe()
    finally:
        sys.path.pop(0)
    print("Replacement document reader: " + replacement_status, flush=True)

    with TemporaryDirectory(prefix="atlas-startup-check-") as directory:
        scope = sandbox.WorkerReadScope(directory)
        cpu = IsolatedEngine("llama_cpp", strict_cpu_candidate=True, owner_scope=scope)
        mlx = IsolatedEngine("mlx", strict_mlx_candidate=True, owner_scope=scope)
        comparisons = {
            "packaged_document_policy": document_startup(),
            "strict_cpu_policy": model_startup(cpu),
            "strict_apple_model_policy": model_startup(mlx),
        }
        no_ambient_paths = {
            "strict_cpu_policy": model_startup_without_ambient_paths(cpu),
            "strict_apple_model_policy": model_startup_without_ambient_paths(mlx),
        }
        controls = paired_startup(scope)
        document_controls = document_public_startup_controls()
        native_control = native_document_startup(Path(directory))
        fixture_compilation = compile_boundary_fixture(Path(directory))
    print(
        json.dumps(
            {
                "macos": platform.mac_ver()[0],
                "python": platform.python_version(),
                "synthetic_startup_only": True,
                "replacement_document_reader": replacement_status,
                "comparisons": comparisons,
                "same_policy_without_ambient_paths": no_ambient_paths,
                "single_restriction_controls": controls,
                "document_public_boot_controls": document_controls,
                "native_document_control": native_control,
                "boundary_fixture_compile_only": fixture_compilation,
                "boundary_fixture_runtime": qualify_fixture(),
            },
            indent=2,
        )
    )
    return int(any(outcome["phase"] != "attested" or outcome["exit"] != 0 for outcome in comparisons.values()))


if __name__ == "__main__":
    sys.exit(main())
