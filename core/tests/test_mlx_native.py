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
def test_default_deny_mlx_candidate_loads_and_generates_without_falling_back():
    import shutil
    import tempfile
    from pathlib import Path

    from atlas_core.sandbox import WorkerReadScope

    with tempfile.TemporaryDirectory(dir="/private/var/tmp") as local:
        base = Path(local).resolve()
        state = base / "atlas"
        stage = state / "models" / ".load" / "synthetic"
        stage.parent.mkdir(parents=True)
        shutil.copytree(Path(MODEL or "").resolve(strict=True), stage)
        engine = IsolatedEngine("mlx", owner_scope=WorkerReadScope(str(state)), strict_mlx_candidate=True)
        try:
            assert "(deny default)" in engine._command()[2]
            engine.load(str(stage))
            assert engine.network_denied == "launcher"
            assert "".join(engine.stream("The capital of France is", 12)).strip()
        finally:
            engine.close()
