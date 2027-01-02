"""Stand-in engines the test worker process can be told to use (`--allow-custom-engine`). They run INSIDE the sandboxed worker, so what they do is what a real engine could do."""

from __future__ import annotations

import json
import os
import socket
import time


class EchoEngine:
    """Loads nothing; answers a fixed JSON reply in pieces, and records what folder it was given."""

    def __init__(self) -> None:
        self.path = ""

    def load(self, path: str) -> None:
        self.path = path
        if not os.path.isdir(path):
            raise FileNotFoundError(path)

    def unload(self) -> None:
        self.path = ""

    def stream(self, prompt, max_tokens):
        reply = json.dumps({"answer": "Due 1250.50", "citations": [{"passage": 1, "quote": "1250.50"}]})
        for at in range(0, len(reply), 7):
            yield reply[at : at + 7]


class ProbeEngine(EchoEngine):
    """The prompt is `host:port`. Reports what the process can do with the network, with Unix sockets and with its environment."""

    def stream(self, prompt, max_tokens):
        host, _, port = prompt.partition(":")
        result: dict[str, object] = {}
        for label, kind in (("tcp", socket.SOCK_STREAM), ("udp", socket.SOCK_DGRAM)):
            try:
                s = socket.socket(socket.AF_INET, kind)
                if label == "tcp":
                    s.connect((host, int(port)))
                    result[label] = "CONNECTED"
                else:  # creating a datagram socket is not the leak; sending data out is
                    s.sendto(b"exfiltrated", (host, int(port)))
                    result[label] = "SENT"
                s.close()
            except OSError as e:
                result[label] = f"blocked:{e.errno}"
        try:
            a, b = socket.socketpair()
            a.close()
            b.close()
            result["unix"] = "ok"
        except OSError as e:
            result["unix"] = f"blocked:{e.errno}"
        for label, where in (
            ("write_tmp", "/tmp"),
            ("write_home", os.path.expanduser("~")),
        ):  # file writes: denied by the macOS profile; Linux confines the network only
            try:
                with open(os.path.join(where, f"atlas-probe-{os.getpid()}"), "w") as handle:
                    handle.write("x")
                os.unlink(handle.name)
                result[label] = "WROTE"
            except OSError as e:
                result[label] = f"blocked:{e.errno}"
        result["secret_in_env"] = "ATLAS_TEST_SECRET" in os.environ
        result["python_usersite_disabled"] = os.environ.get("PYTHONNOUSERSITE") == "1"
        result["env_keys"] = sorted(os.environ)
        yield json.dumps(result)


class SlowEngine(EchoEngine):
    """Streams many pieces slowly, so a consumer can stop early."""

    def stream(self, prompt, max_tokens):
        for n in range(200):
            time.sleep(0.02)
            yield f"p{n} "


class SilentEngine(EchoEngine):
    def stream(self, prompt, max_tokens):
        time.sleep(30)
        yield "never"


class OversizeEngine(EchoEngine):
    """One piece larger than the parent's worker frame cap, so the parent must refuse it instead of buffering it."""

    def stream(self, prompt, max_tokens):
        yield "a" * 1_200_000


class CrashEngine(EchoEngine):
    def stream(self, prompt, max_tokens):
        os._exit(7)
        yield ""


class ReadProbe(EchoEngine):
    """The prompt is JSON: {"read": [paths], "exec": [programs], "resolve": host}. Reports what the sandboxed process can read, run and resolve."""

    def stream(self, prompt, max_tokens):
        import subprocess

        request = json.loads(prompt)
        result: dict[str, object] = {"read": {}, "exec": {}}
        for path in request.get("read", []):
            try:
                with open(path, "rb") as handle:
                    result["read"][path] = "READ:" + handle.read(64).decode("utf-8", "replace")  # type: ignore[index]
            except OSError as e:
                result["read"][path] = f"blocked:{e.errno}"  # type: ignore[index]
        for program in request.get("exec", []):
            try:
                subprocess.run([program, "--version"], capture_output=True, check=False, timeout=10)
                result["exec"][program] = "RAN"  # type: ignore[index]
            except OSError as e:
                result["exec"][program] = f"blocked:{e.errno}"  # type: ignore[index]
        if request.get("resolve"):
            try:
                socket.getaddrinfo(request["resolve"], 80)
                result["resolve"] = "RESOLVED"
            except OSError as e:
                result["resolve"] = f"blocked:{type(e).__name__}"
        yield json.dumps(result)


class FileProbeEngine(EchoEngine):
    """The prompt is JSON {"read": path, "write": path}. Reports whether this process can read the first and create or write the second (Linux: the Landlock allow-list)."""

    def stream(self, prompt, max_tokens):
        spec = json.loads(prompt)
        result: dict[str, object] = {}
        try:
            with open(spec["read"], "rb") as handle:
                handle.read(1)
            result["read"] = "READ"
        except OSError as e:
            result["read"] = f"blocked:{e.errno}"
        try:
            with open(spec["write"], "w") as handle:
                handle.write("x")
            result["write"] = "WROTE"
        except OSError as e:
            result["write"] = f"blocked:{e.errno}"
        yield json.dumps(result)


class LimitProbeEngine(EchoEngine):
    """Reports the soft resource limits this worker process is running under (core dump, file size, open descriptors)."""

    def stream(self, prompt, max_tokens):
        import resource

        yield json.dumps({name: resource.getrlimit(getattr(resource, name))[0] for name in ("RLIMIT_CORE", "RLIMIT_FSIZE", "RLIMIT_NOFILE")})


class EnvProbeEngine(EchoEngine):
    """The prompt is a marker. Reports where the marker appears in this process: its environment values, its command line and its environment block."""

    def stream(self, prompt, max_tokens):
        def read(path: str) -> bytes:
            try:
                with open(path, "rb") as handle:
                    return handle.read()
            except OSError:
                return b""

        env_hits = sorted(k for k, v in os.environ.items() if prompt in k or prompt in v)
        cmdline_hit = prompt.encode() in read("/proc/self/cmdline")
        environ_hit = prompt.encode() in read("/proc/self/environ")
        yield json.dumps({"env_hits": env_hits, "cmdline_hit": cmdline_hit, "environ_hit": environ_hit})


class LongReadEngine:
    """Reads a prompt slowly, as a large model does, and stops when asked. It says how many times the model was loaded."""

    def __init__(self) -> None:
        self.loads = 0
        self.cancelled = lambda: False

    def load(self, path: str) -> None:
        self.loads += 1

    def unload(self) -> None:
        pass

    def stream(self, prompt: str, max_tokens: int):
        for _ in range(200 if prompt == "long" else 0):
            if self.cancelled():
                return
            time.sleep(0.05)
        yield f"loads={self.loads}"
