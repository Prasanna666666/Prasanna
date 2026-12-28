"""`IsolatedEngine`: the model engine in a separate worker process whose network access the operating system denies.

The worker is started with a clean environment (no secrets, no tokens), its standard error discarded, and is trusted only after it reports that the denial is in force; a worker
that cannot enforce it is never used (the engine fails closed with RuntimeFailure `isolation_unavailable`). A dead, silent or slow worker is a RuntimeFailure, never a hang.
What crosses the boundary is a prompt string one way and text the other: no grant, no source, no question outside the prompt, no model context object.
"""

from __future__ import annotations

import json
import os
import select
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from typing import Any

from . import sandbox
from .gate import usage_numbers
from .intelligence import Preempted, RuntimeFailure

STARTUP_SECONDS = 60.0
CANCEL_DRAIN_SECONDS = 5.0
MAX_WORKER_FRAME_BYTES = 1_048_576
IDLE_SECONDS = 300.0  # the longest the worker may stay silent while producing (a load of a very large model counts)


class IsolatedEngine:
    """Engine that runs a model in a separate isolated process and streams its output."""

    def __init__(
        self,
        engine: str = "mlx",
        *,
        allow_custom_engine: bool = False,
        python: str | None = None,
        silence_limit: float = IDLE_SECONDS,
        owner_scope: sandbox.WorkerReadScope | None = None,
        strict_cpu_candidate: bool = False,
        strict_mlx_candidate: bool = False,
    ) -> None:
        if strict_cpu_candidate and strict_mlx_candidate:
            raise sandbox.SandboxUnavailable("conflicting_model_sandbox_profiles")
        if strict_mlx_candidate and (engine != "mlx" or allow_custom_engine):
            raise sandbox.SandboxUnavailable("strict_mlx_candidate_requires_builtin_mlx")
        if strict_cpu_candidate and engine != "llama_cpp" and not allow_custom_engine:
            raise sandbox.SandboxUnavailable("strict_cpu_candidate_requires_cpu")
        self._spec, self._custom, self._python, self._limit = engine, allow_custom_engine, python or sys.executable, silence_limit
        self._owner_scope = owner_scope
        self._strict_cpu_candidate = strict_cpu_candidate
        self._strict_mlx_candidate = strict_mlx_candidate
        self._proc: subprocess.Popen[bytes] | None = None
        self._buffer = (
            b""  # bytes read from the worker but not yet a whole line (select() cannot see what a buffered reader already holds, so lines are cut here)
        )
        self._read_roots: tuple[str, ...] = ()  # the only folder (beyond the runtime and the system) the sandboxed worker may read: the staged model
        self.network_denied: str | None = None  # the mechanism the worker reported (tests, diagnostics)
        self.filesystem_confined: str | None = None  # Linux: "landlock" once the worker reported its file allow-list in force

        self.last_resources: dict[str, int] = {}
        self.last_usage: dict[str, float] = {}  # token counts the worker's engine reported for the latest completed stream
        self.completed_streams = 0  # model preflight distinguishes a fresh measurement from a retained older one
        self.successful_loads = 0  # observable cold loads, never inferred from request order

    # -- the process -----------------------------------------------------------------------------------------------------------------------
    def _module_roots(self) -> tuple[str, ...]:
        own = os.path.realpath(os.path.dirname(os.path.dirname(__file__)))
        if not self._custom:
            # A caller's PYTHONPATH must never widen the model's file-read exceptions.
            # The worker also imports the kit package from this checkout (its sibling kit/src), so that root is read-only code it needs.
            kit = os.path.realpath(os.path.join(os.path.dirname(os.path.dirname(own)), "kit", "src"))
            return (own, kit) if os.path.isdir(kit) else (own,)
        # The package's own root comes first: a stale copy of `atlas_core` on a caller's path (an editable install, say) must never be the one the worker imports.
        others = {os.path.realpath(p) for p in sys.path if p and os.path.isdir(p)} - {own}
        return (own, *sorted(others))

    def _command(self) -> list[str]:
        prefix = sandbox.launch_prefix(
            self._read_roots,
            module_roots=self._module_roots(),
            owner_scope=self._owner_scope,
            python=self._python,
            strict_cpu_candidate=self._strict_cpu_candidate,
            strict_mlx_candidate=self._strict_mlx_candidate,
        )
        command = [*prefix, self._python, "-P", "-B", "-m", "atlas_core.worker", "--engine", self._spec]
        if self._custom:
            command.append("--allow-custom-engine")
        if sys.platform.startswith("linux"):
            for root in self._read_roots:  # the staged model folder is the only folder the Linux worker may read (Landlock, applied by the worker at start)
                command += ["--read-root", root]
        return command

    def _start(self) -> subprocess.Popen[bytes]:
        expected = "launcher" if sys.platform == "darwin" else "seccomp"
        if self._proc is not None:
            if self._proc.poll() is None and self.network_denied == expected:
                return self._proc
            self.close()
        try:
            self._proc = self._spawn(self._command())
            hello = self._read(STARTUP_SECONDS)
        except (OSError, ValueError, sandbox.SandboxUnavailable):
            self.close()
            raise RuntimeFailure("isolation_unavailable") from None
        except RuntimeFailure:
            self.close()
            raise
        linux = sys.platform.startswith("linux")
        keys = {"hello", "network_denied", "filesystem"} if linux else {"hello", "network_denied"}
        if set(hello) != keys or hello["hello"] is not True or hello["network_denied"] != expected or (linux and hello["filesystem"] != "landlock"):
            self.close()
            raise RuntimeFailure("isolation_unavailable")
        self.network_denied = expected
        self.filesystem_confined = "landlock" if linux else None
        return self._proc

    def _spawn(self, command: list[str], *, capture_diagnostic_stderr: bool = False) -> subprocess.Popen[bytes]:
        # Only bounded synthetic startup probes opt in; real model workers never expose stderr.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}
        env["PYTHONPATH"] = os.pathsep.join(self._module_roots())
        env["PYTHONNOUSERSITE"] = "1"
        return subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if capture_diagnostic_stderr else subprocess.DEVNULL,
            bufsize=0,
            env=env,
            close_fds=True,
            cwd="/",  # not the caller's folder (it may be private)
        )

    def _read(self, timeout: float, interrupted: Callable[[], bool] | None = None) -> dict[str, Any]:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise RuntimeFailure("worker_gone")
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            if interrupted is not None and interrupted():
                raise Preempted  # `_stream` then cancels the request, and closes a worker that does not stop in time
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise RuntimeFailure("worker_silent")
            try:
                ready = select.select([proc.stdout], [], [], min(remaining, 0.05) if interrupted is not None else remaining)[0]
                if not ready:
                    continue
                block = os.read(proc.stdout.fileno(), 65536)
            except (OSError, ValueError):
                self.close()
                raise RuntimeFailure("worker_gone") from None
            if not block:
                self.close()
                raise RuntimeFailure("worker_gone")
            self._buffer += block
            newline = self._buffer.find(b"\n")
            if newline > MAX_WORKER_FRAME_BYTES or (newline < 0 and len(self._buffer) > MAX_WORKER_FRAME_BYTES):
                self.close()
                raise RuntimeFailure("worker_confused")
        line, _, self._buffer = self._buffer.partition(b"\n")
        try:
            message = json.loads(line)
        except ValueError:
            self.close()
            raise RuntimeFailure("worker_confused") from None
        if not isinstance(message, dict):
            self.close()
            raise RuntimeFailure("worker_confused")
        return message

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._start()
        try:
            if not (proc.stdin is not None):
                raise RuntimeError("invariant violated")
            proc.stdin.write((json.dumps(message) + "\n").encode())
            proc.stdin.flush()
        except (OSError, ValueError):
            self.close()
            raise RuntimeFailure("worker_gone") from None

    def close(self) -> None:
        """Close the isolated process and clear its buffers and network state."""
        self.network_denied = None
        self._buffer = b""
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None:
                with suppress(ProcessLookupError):  # it may exit between poll and signal
                    proc.kill()
                proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            # Keep the process identity so a later start cannot silently orphan it.
            raise RuntimeFailure("worker_cleanup_unconfirmed") from None
        else:
            self._proc = None
        finally:
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    stream.close()

    # -- Engine ----------------------------------------------------------------------------------------------------------------------------
    def _ok(self, message: dict[str, Any], limit: float) -> None:
        reply = self._read(limit)
        if not reply.get("ok"):
            raise RuntimeFailure("load_failed" if message["op"] == "load" else "worker_failed")

    def load(self, path: str) -> None:
        """Load a model file in the isolated process."""
        self._load(path, {})

    def load_with_context(self, path: str, context_tokens: int) -> None:
        """Load a model file in the isolated process with a given context size."""
        self._load(path, {"context_tokens": context_tokens})

    def _load(self, path: str, options: dict[str, int]) -> None:
        if self._read_roots != (path,):
            self.close()  # a worker confined to another model folder must not be reused
            self._read_roots = (path,)
        try:
            self._send({"op": "load", "path": path, **options})
            self._ok({"op": "load"}, self._limit)
            self.successful_loads += 1
        except RuntimeFailure:
            self.close()
            raise

    def unload(self) -> None:
        """Unload the model from the isolated process."""
        if self._proc is None:
            return
        self._send({"op": "unload"})
        self._ok({"op": "unload"}, STARTUP_SECONDS)

    def stream(self, prompt: str, max_tokens: int) -> Iterator[str]:
        """Stream the tokens generated for a prompt, up to a maximum number of tokens."""
        return self._stream(prompt, max_tokens, None)

    def stream_interruptible(self, prompt: str, max_tokens: int, interrupted: Callable[[], bool]) -> Iterator[str]:
        """Stream the tokens generated for a prompt and stop when the interruption check returns True."""
        return self._stream(prompt, max_tokens, interrupted)

    def _stream(self, prompt: str, max_tokens: int, interrupted: Callable[[], bool] | None) -> Iterator[str]:
        self.last_resources, self.last_usage = {}, {}
        self._send({"op": "stream", "prompt": prompt, "max_tokens": max_tokens})
        finished = False
        try:
            while True:
                reply = self._read(self._limit, interrupted)
                if "chunk" in reply:
                    yield str(reply["chunk"])
                elif reply.get("done"):
                    if not reply.get("cancelled"):
                        self.last_resources = _validated_resources(reply.get("resources"))
                        self.last_usage = usage_numbers(reply.get("usage"))
                        self.completed_streams += 1
                    finished = True
                    return
                else:
                    finished = True
                    raise RuntimeFailure("inference_failed")
        finally:
            if (
                not finished and self._proc is not None
            ):  # the consumer stopped early: tell the worker, then drain to the end of that stream so the pipe stays in step
                self._cancel()  # the model stays loaded; only a worker that does not stop in time is closed

    def resident(self) -> bool:
        """True while the worker that holds the loaded model is still there."""
        return self._proc is not None

    def _cancel(self) -> None:
        proc = self._proc
        try:
            if not (proc is not None and proc.stdin is not None):
                raise RuntimeError("invariant violated")
            proc.stdin.write((json.dumps({"op": "cancel"}) + "\n").encode())
            proc.stdin.flush()
            deadline = time.monotonic() + CANCEL_DRAIN_SECONDS
            while (remaining := deadline - time.monotonic()) > 0:
                reply = self._read(remaining)
                if reply.get("done") or "error" in reply:
                    return
        except (OSError, ValueError, RuntimeFailure):
            pass
        self.close()


def _validated_resources(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {
        name: number
        for name in ("process_peak_bytes", "mlx_peak_bytes", "recommended_working_set_bytes")
        if type(number := value.get(name)) is int and 0 < number <= 1 << 50
    }
