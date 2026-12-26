"""Real MLX inference inside the real isolated worker on macOS (sandbox-exec). Skipped unless a model folder is provided: the CI `macos-mlx` job downloads a small public one.

It proves the real library loads and generates under the sandbox profile (network denied, writes denied). It says nothing about speed, memory or answer quality of the models
the owner will choose; those are measurements for the real hardware and models.
"""

from __future__ import annotations

import os
import sys

import pytest

from atlas_core.isolated import IsolatedEngine

MODEL = os.environ.get("ATLAS_MLX_MODEL_DIR")
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not MODEL, reason="needs macOS, mlx-lm and a model folder (ATLAS_MLX_MODEL_DIR)")


def test_a_real_model_loads_and_generates_inside_the_sandboxed_worker():
    engine = IsolatedEngine("mlx")
    try:
        engine.load(MODEL or "")
        assert engine.network_denied == "launcher"  # the worker really ran under sandbox-exec
        text = "".join(engine.stream("The capital of France is", 12))
        assert text.strip(), "the real model produced no text"
    finally:
        engine.close()


def test_the_sandboxed_worker_with_the_real_library_still_cannot_reach_the_network_or_write():
    engine = IsolatedEngine("mlx")
    try:
        engine.load(MODEL or "")
        import json
        import socket
        import subprocess

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        probe = (
            "import socket,sys,json\n"
            "r={}\n"
            "try:\n s=socket.socket(); s.connect(('127.0.0.1',int(sys.argv[1]))); r['tcp']='CONNECTED'\n"
            "except OSError as e:\n r['tcp']='blocked'\n"
            "try:\n open('/tmp/atlas-mlx-probe','w').write('x'); r['write']='WROTE'\n"
            "except OSError:\n r['write']='blocked'\n"
            "print(json.dumps(r))\n"
        )
        from atlas_core import sandbox

        done = subprocess.run(
            [*sandbox.launch_prefix([MODEL or ""]), sys.executable, "-c", probe, str(listener.getsockname()[1])],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            cwd="/",
        )  # from / (not the checkout, which the profile rightly forbids reading); fmt: skip
        assert json.loads(done.stdout) == {"tcp": "blocked", "write": "blocked"}
        listener.close()
    finally:
        engine.close()


@pytest.mark.skipif(
    os.environ.get("ATLAS_TEST_STRICT_MLX_CANDIDATE") != "1",
    reason="explicit default-deny MLX qualification on an Apple silicon test host",
)
def test_default_deny_mlx_candidate_loads_and_generates_without_falling_back(monkeypatch):
    import shutil
    import subprocess
    import tempfile
    import time
    from pathlib import Path

    from native_crash_summary import recent_startup_denials, recent_termination

    from atlas_core.intelligence import RuntimeFailure
    from atlas_core.sandbox import WorkerReadScope

    with tempfile.TemporaryDirectory(dir="/private/var/tmp") as local, tempfile.TemporaryFile() as diagnostic:
        base = Path(local).resolve()
        state = base / "atlas"
        stage = state / "models" / ".load" / "synthetic"
        stage.parent.mkdir(parents=True)
        shutil.copytree(Path(MODEL or "").resolve(strict=True), stage)
        engine = IsolatedEngine("mlx", owner_scope=WorkerReadScope(str(state)), strict_mlx_candidate=True)
        popen = subprocess.Popen
        strict_children = []

        def spawn(command, *args, **kwargs):
            strict = command[:1] == ["/usr/bin/sandbox-exec"]
            if strict:
                kwargs["stderr"] = diagnostic
            process = popen(command, *args, **kwargs)
            if strict:
                strict_children.append(process)
            return process

        monkeypatch.setattr(subprocess, "Popen", spawn)
        phase = "startup/load"
        started = time.time()
        try:
            assert "(deny default)" in engine._command()[2]
            engine.load(str(stage))
            assert engine.network_denied == "launcher"
            phase = "generation"
            assert "".join(engine.stream("The capital of France is", 12)).strip()
        except RuntimeFailure as error:
            diagnostic.seek(0)
            category = _startup_diagnostic(diagnostic.read(4096))
            code = str(error) if str(error) in {"worker_gone", "worker_silent", "isolation_unavailable", "load_failed"} else "runtime_refused"
            exit_code = strict_children[-1].returncode if strict_children else None
            startup = _startup_milestone(engine) if phase == "startup/load" and code == "worker_gone" else "not probed"
            reason = "not collected"
            denials = "not collected"
            if os.environ.get("GITHUB_ACTIONS") == "true" and strict_children and exit_code == -6:
                reason = recent_termination(Path.home() / "Library" / "Logs" / "DiagnosticReports", strict_children[0].pid, started)
                denials = recent_startup_denials(strict_children[0].pid)
            baseline = _strict_cpu_boot_probe(state) if startup == "interpreter did not start" else "not probed"
            pytest.fail(
                f"Strict MLX {phase} failed ({code}; exit {exit_code}; {category}; probe: {startup}; CPU: {baseline}; OS: {reason}; denials: {denials}).",
                pytrace=False,
            )
        finally:
            engine.close()


def _startup_diagnostic(message: bytes) -> str:
    """Fixed labels only: never print runtime paths, environment or worker output."""
    data = message.lower()
    for markers, description in (
        ((b"failed to initialize sandbox", b"unable to apply sandbox", b"invalid profile"), "sandbox launcher rejected profile"),
        ((b"library not loaded", b"symbol not found", b"dyld"), "dynamic loader refused runtime"),
        ((b"modulenotfounderror", b"no module named", b"failed to import site", b"init_fs_encoding"), "Python could not load module"),
        ((b"permission denied", b"operation not permitted"), "operating system denied a startup operation"),
        ((b"sandbox-exec:",), "sandbox launcher reported startup failure"),
    ):
        if any(marker in data for marker in markers):
            return description
    return "no classified startup diagnostic"


def _startup_milestone(engine: IsolatedEngine) -> str:
    """Synthetic child under the exact profile, with no model or private content."""
    import subprocess

    snippet = (
        "print('atlas_probe_python', flush=True)\n"
        "from atlas_core import worker\n"
        "print('atlas_probe_import', flush=True)\n"
        "worker.sandbox.install_network_deny(allow_unix=False)\n"
        "print('atlas_probe_denial', flush=True)\n"
        "channel = worker._Channel()\n"
        "channel.send({'test_marker': 'atlas_probe_channel'})\n"
        "worker._engine('mlx', False)\n"
        "channel.send({'test_marker': 'atlas_probe_engine'})\n"
    )
    command = engine._command()
    process = engine._spawn([*command[: command.index("-m")], "-X", "faulthandler", "-c", snippet])
    try:
        stdout, _ = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return "startup probe timed out"
    for marker, phase in (
        (b"atlas_probe_engine", "engine initialized"),
        (b"atlas_probe_channel", "worker channel created"),
        (b"atlas_probe_denial", "confinement verified"),
        (b"atlas_probe_import", "worker imports loaded"),
        (b"atlas_probe_python", "Python started"),
    ):
        if marker in stdout:
            return phase
    return "interpreter did not start"


def _strict_cpu_boot_probe(state) -> str:
    """Compare interpreter bootstrap under a stricter, CPU-only test profile.

    No model is loaded, no application decision uses it, and there is no
    fallback to this profile on any Atlas runtime path.
    """
    import subprocess

    from atlas_core.sandbox import WorkerReadScope, _python_executables

    engine = IsolatedEngine("llama_cpp", strict_cpu_candidate=True, owner_scope=WorkerReadScope(str(state)))
    full_command = engine._command()
    command = full_command[: full_command.index("-m")]
    python_index = command.index(engine._python)

    def probe(argv: list[str]) -> str:
        process = engine._spawn([*argv, "-c", "print('atlas_cpu_probe_start', flush=True)"])
        try:
            stdout, _ = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return "timed out"
        return "started" if b"atlas_cpu_probe_start" in stdout else f"did not start (exit {process.returncode})"

    normal = probe(command)
    if normal == "started":
        return normal
    # This application-bundle executable is already allowed by the same
    # policy. A sentinel-only comparison distinguishes the outer wrapper
    # from interpreter startup without granting any new policy permission.
    launcher = next((p for p in _python_executables(engine._python) if p != os.path.realpath(engine._python)), None)
    if launcher is None:
        return normal
    direct = command.copy()
    direct[python_index] = launcher
    return f"{normal}; same-policy framework launcher {probe(direct)}"
