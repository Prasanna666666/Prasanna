"""Compare existing Atlas startup policies on hosted macOS, with no user input or model data."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas_core import document_worker, sandbox
from atlas_core.isolated import IsolatedEngine

ROOT = Path(__file__).resolve().parents[1]
SENTINEL = (
    "print('interpreter', flush=True); from atlas_core import sandbox; "
    "print('imports', flush=True); sandbox.install_network_deny(allow_unix=False); print('attested', flush=True)"
)
PHASES = ("attested", "imports", "interpreter")
BOOT_TIMEOUT = 10


def startup_result(stdout: bytes, exit_code: int) -> dict[str, int | str]:
    lines = stdout.splitlines()
    phase = next((name for name in PHASES if name.encode() in lines), "before interpreter")
    return {"phase": phase, "exit": exit_code}


def finish(process: subprocess.Popen[bytes]) -> dict[str, int | str]:
    try:
        stdout, _ = process.communicate(timeout=BOOT_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return {"phase": "timed out", "exit": process.returncode}
    report = startup_result(stdout, process.returncode)
    if report["exit"] != 0:
        sys.path.insert(0, str(ROOT / "tests"))
        try:
            from native_crash_summary import recent_startup_denials

            report["public_denial_summary"] = recent_startup_denials(process.pid)
        finally:
            sys.path.pop(0)
    return report


def document_startup() -> dict[str, int | str]:
    roots, files, imports = document_worker._runtime_paths()
    prefix = sandbox.document_launch_prefix(roots, files, sys.executable)
    with subprocess.Popen(  # noqa: S603 - fixed runtime and sentinel
        [*prefix, sys.executable, "-P", "-S", "-c", SENTINEL],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PYTHONPATH": os.pathsep.join(imports), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        cwd="/",
    ) as process:
        return finish(process)


def model_startup(engine: IsolatedEngine) -> dict[str, int | str]:
    command = engine._command()
    with engine._spawn([*command[: command.index("-m")], "-c", SENTINEL]) as process:
        return finish(process)


def paired_policies(baseline: str, document: str, cpu: str) -> dict[str, str]:
    """Keep the established compatibility policy and add one restriction at a time."""
    read_start = document.index("(deny file-read-data)")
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
        with engine._spawn([*control, "-c", SENTINEL]) as process:
            reports[label] = finish(process)
    return reports


def main() -> int:
    if sys.platform != "darwin" or platform.machine() != "arm64" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("Startup comparison runs only on GitHub-hosted Apple silicon.", file=sys.stderr)
        return 2
    with TemporaryDirectory(prefix="atlas-startup-check-") as directory:
        scope = sandbox.WorkerReadScope(directory)
        comparisons = {
            "packaged_document_policy": document_startup(),
            "strict_cpu_policy": model_startup(IsolatedEngine("llama_cpp", strict_cpu_candidate=True, owner_scope=scope)),
            "strict_apple_model_policy": model_startup(IsolatedEngine("mlx", strict_mlx_candidate=True, owner_scope=scope)),
        }
        controls = paired_startup(scope)
    print(
        json.dumps(
            {
                "macos": platform.mac_ver()[0],
                "python": platform.python_version(),
                "synthetic_startup_only": True,
                "comparisons": comparisons,
                "single_restriction_controls": controls,
            },
            indent=2,
        )
    )
    return int(any(outcome["phase"] != "attested" or outcome["exit"] != 0 for outcome in comparisons.values()))


if __name__ == "__main__":
    sys.exit(main())
