"""Local model access (Ollama). No cloud model is used anywhere in Finance."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import socket
import time
import urllib.parse
import urllib.request
from typing import Any

from . import netguard

# The ONLY model Finance uses (disk space is limited: one model, no fallbacks). The exact tag could not be verified from
# the build sandbox; resolve() also accepts a single installed model whose name starts with "ministral".
DEFAULT_MODEL = "ministral-3:3b"
MIN_TIME_LEFT_SECONDS = 0.5  # less than this left of the time allowed: stop instead of starting a call
SEED = 7  # a fixed seed: the same file gets the same answer every time


def pick_installed(names: list[str], preferred: str) -> tuple[str, str]:
    """(the model to use, "") or ("", why not). The configured model if it is installed; else the one installed model of the same family; never some other installed model, so a
    different model is never used by surprise."""
    have = set(names) | {n.removesuffix(":latest") for n in names}
    if preferred in have:
        return preferred, ""
    family = preferred.split(":", maxsplit=1)[0].split("-", maxsplit=1)[0].lower()
    same_family = [n for n in names if n.lower().startswith(family)]
    if len(same_family) == 1:
        return same_family[0], ""
    if same_family:
        return "", f"Several {preferred.split(':', maxsplit=1)[0]} models are installed ({', '.join(same_family)}): pick one in Settings."
    return "", f"Model {preferred!r} is not installed (installed: {', '.join(names) or 'none'}). Run:  ollama pull {preferred}"


def configured_model() -> str:
    """The model every part is meant to use: ATLAS_MODEL, otherwise the default (see kit.config, which also takes an app's own setting)."""
    from . import config

    return config.model()


def is_local_host(name: str) -> bool:
    """True only for this computer or its private network: loopback, a private IP, localhost, or a name under the private-use `.internal` suffix.
    The model server is never allowed to be anywhere else, so what you type can never be sent over the internet."""
    name = (name or "").strip().lower().strip("[]")
    try:
        ip = ipaddress.ip_address(name)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return name == "localhost" or name.endswith(".internal")


def host() -> str:
    """The Ollama server address from OLLAMA_HOST, without a trailing slash."""
    return os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


KEEP = os.environ.get(
    "ATLAS_MODEL_KEEP", "2m"
)  # how long the model stays in memory after a question: short by default, because on an 8 GB Mac it holds about 3 GB; ATLAS_MODEL_KEEP=10m on a bigger one
WARM_AT_START = os.environ.get("ATLAS_WARM_MODEL") == "1"  # off: nothing loads the model when the computer or the apps start; the first question does


class Slow(RuntimeError):
    """The model did not answer within the time allowed for this reply."""


class OllamaClient:
    """A minimal client for the local Ollama model server, with an optional call deadline."""

    deadline: float | None = None  # a time.monotonic() moment; calls made after it fail at once, and no call may run past it

    def __init__(self, base: str | None = None):
        self.base = base or host()
        name = urllib.parse.urlparse(self.base).hostname or ""
        if urllib.parse.urlparse(self.base).scheme not in ("http", "https") or not is_local_host(name):
            raise ValueError(f"The model server must be on this computer or its private network, not {name or self.base!r}")
        netguard.allow_local(urllib.parse.urlparse(self.base).hostname or "localhost")

    def _call(self, path: str, body: dict[str, Any] | None = None, timeout: float = 300) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base}{path}", data, {"Content-Type": "application/json"})
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= MIN_TIME_LEFT_SECONDS:
                raise Slow("out of time")
            timeout = min(timeout, left)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310 - the scheme is checked to be http or https before this call
                result: dict[str, Any] = json.load(r)
                return result
        except OSError as e:
            if (self.deadline is not None and isinstance(e, TimeoutError | socket.timeout)) or "timed out" in str(e):
                raise Slow("out of time") from e
            raise RuntimeError(f"Cannot reach the local model server at {self.base} ({e}). Is Ollama running?") from e

    def installed(self) -> list[str]:
        """The names of the models the local server has installed."""
        return [m["name"] for m in self._call("/api/tags", timeout=10).get("models", [])]

    def resolve(self, preferred: str) -> str:
        """The configured model if installed; else the one installed Ministral model; else a helpful error."""
        chosen, why = pick_installed(self.installed(), preferred)
        if why:
            raise RuntimeError(why)
        return chosen

    def warm(self, model: str) -> None:
        """Load the model into memory now (so the first message does not wait for it). Failures are ignored: it is only a head start."""
        with contextlib.suppress(RuntimeError):
            self._call("/api/generate", {"model": model, "prompt": "", "stream": False, "keep_alive": KEEP, "options": {"num_ctx": 4096}}, timeout=120)

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        num_ctx: int = 4096,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """`schema` forces the answer to be JSON of that shape (Ollama's constrained output). `max_tokens` caps a short answer (a routing choice needs a handful)."""
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "keep_alive": KEEP,
            "options": {"temperature": 0.0 if schema else 0.2, "seed": SEED, "num_ctx": num_ctx, "num_predict": max_tokens or (600 if schema else 350)},
        }
        if schema:
            body["format"] = schema
        if tools:
            body["tools"] = tools
        message: dict[str, Any] = self._call("/api/chat", body)["message"]
        return message
