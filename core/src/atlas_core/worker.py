"""The model worker: a separate process that holds the inference engine and can open no network socket.

It reads one JSON command per line on standard input and answers on a private copy of standard output (anything a library prints goes to standard error, which the parent discards).
Before it imports or loads anything it installs the operating-system network denial (`sandbox.install_network_deny`) and reports the mechanism in its first message; if that cannot
be done it exits and the parent refuses to use it. It never sees a grant, a source or a question: only a prompt string, and it returns text plus fixed numeric diagnostics.

Commands: {"op":"load","path":...} {"op":"unload"} {"op":"stream","prompt":...,"max_tokens":n} {"op":"cancel"} (during a stream) {"op":"quit"}.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import resource
import sys
import threading
from collections import deque
from typing import Any

from . import sandbox


def _engine(spec: str, allow_custom: bool) -> Any:
    if spec == "mlx":
        from .mlx_runtime import MlxEngine

        return MlxEngine()
    if spec == "llama_cpp":
        from .gguf_runtime import GgufEngine

        return GgufEngine()
    if not allow_custom:
        raise SystemExit(3)  # only the built-in engine may be named unless the parent explicitly allows another (tests)
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)()


class _Inbox:
    """One cancellation token belongs to one queued stream, never the next prompt."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._pending: deque[tuple[dict[str, Any], threading.Event | None]] = deque()
        self._latest_stream: threading.Event | None = None

    def put(self, command: dict[str, Any]) -> None:
        """Queue a command for the worker, setting its cancel signal when the command is a cancel."""
        with self._condition:
            op = command.get("op")
            if op == "cancel":
                if self._latest_stream is not None:
                    self._latest_stream.set()
                return
            token = threading.Event() if op == "stream" else None
            if token is not None:
                self._latest_stream = token
            self._pending.append((command, token))
            self._condition.notify()

    def take(self) -> tuple[dict[str, Any], threading.Event | None]:
        """Wait for the next command and return it with its cancel signal, if it has one."""
        with self._condition:
            self._condition.wait_for(lambda: bool(self._pending))
            return self._pending.popleft()


class _Channel:
    """The parent protocol has its own stdout and a confined reader thread."""

    def __init__(self) -> None:
        self._out = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
        os.dup2(2, 1)
        self._lock = threading.Lock()
        self._inbox = _Inbox()
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, message: dict[str, Any]) -> None:
        """Write a message to the output as one JSON line and flush it."""
        with self._lock:
            self._out.write(json.dumps(message) + "\n")
            self._out.flush()

    def _read(self) -> None:
        for line in sys.stdin:
            try:
                command = json.loads(line)
            except ValueError:
                continue
            if isinstance(command, dict):
                self._inbox.put(command)
        self._inbox.put({"op": "quit"})

    def next(self) -> tuple[dict[str, Any], threading.Event | None]:
        """Return the next queued command, waiting if there is none."""
        return self._inbox.take()


def _resource_metrics(engine: Any) -> dict[str, int]:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result = {"process_peak_bytes": peak * (1 if sys.platform == "darwin" else 1024)}
    model_metrics = getattr(engine, "memory_metrics", None)
    if not callable(model_metrics):
        return result
    try:
        return {**result, **model_metrics()}
    except Exception:  # noqa: BLE001 (no driver errors or local paths across the worker boundary)
        return result


def _handle(engine: Any, channel: _Channel, command: dict[str, Any], cancel: threading.Event | None) -> bool:
    """Run one command; False means quit."""
    op = command.get("op")
    if op == "quit":
        return False
    if op == "load":
        path = str(command["path"])
        if "context_tokens" in command:
            engine.load(path, command["context_tokens"])
        else:
            engine.load(path)
        channel.send({"ok": True})
    elif op == "unload":
        engine.unload()
        channel.send({"ok": True})
    elif op == "stream":
        if not (cancel is not None):
            raise RuntimeError("invariant violated")
        if hasattr(engine, "cancelled"):
            engine.cancelled = cancel.is_set  # an engine that can stop while it still reads a long prompt asks this
        if not cancel.is_set():
            for chunk in engine.stream(str(command["prompt"]), int(command["max_tokens"])):
                if cancel.is_set():
                    break
                channel.send({"chunk": chunk})
        cancelled = cancel.is_set()
        usage = None if cancelled else getattr(engine, "last_usage", None)
        done = {"done": True, "cancelled": cancelled, "resources": {} if cancelled else _resource_metrics(engine)}
        channel.send({**done, "usage": usage} if usage else done)
    else:
        channel.send({"error": "bad_command"})
    return True


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point for the worker: it parses the arguments, runs the worker and returns an exit code."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", default="mlx")
    parser.add_argument("--allow-custom-engine", action="store_true")
    # Linux: the one staged model folder the worker may read (the parent passes it; nothing else).
    parser.add_argument("--read-root", action="append", default=[])
    args = parser.parse_args(argv)
    # Install before constructing the channel: its reader is a thread and
    # Linux seccomp and Landlock installed on this thread are inherited only by new threads.
    try:
        mechanism = sandbox.install_network_deny(
            allow_unix=args.allow_custom_engine
        )  # Linux: installs the filter; macOS: verifies with the OS that the launcher's profile really is in force
        filesystem = None
        if sys.platform.startswith("linux"):
            module_roots = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]  # set by the parent to the module roots only
            filesystem = sandbox.install_filesystem_deny(read_roots=args.read_root, module_roots=module_roots)
            sandbox.install_resource_bounds()  # core dumps, file size and descriptors (SEC-04); the worker writes only /dev/null
    except sandbox.SandboxUnavailable:
        sys.stdout.write(json.dumps({"hello": False}) + "\n")
        sys.stdout.flush()
        return 2
    channel = _Channel()
    engine = _engine(args.engine, args.allow_custom_engine)
    hello = {"hello": True, "network_denied": mechanism}
    if filesystem is not None:
        hello["filesystem"] = filesystem
    channel.send(hello)
    while True:
        try:
            if not _handle(engine, channel, *channel.next()):
                return 0
        except Exception:  # noqa: BLE001  (an engine error is reported as a code, never as text that could carry content)
            channel.send({"error": "failed"})


if __name__ == "__main__":
    sys.exit(main())
