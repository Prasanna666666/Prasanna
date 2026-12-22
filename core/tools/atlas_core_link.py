"""SCR-06: the website's signed link to the Core (API 1.1, over the Core's local Unix socket).

The website never opens the Health, Finance or Travel stores. It asks the Core, through this link, for exactly three paths: the health summary,
the finance summary and a travel comparison. Every other path is refused here before anything is sent. The request is signed with the owner's key
(read from a private file the owner created), and the Core applies the owner's grants. A failed or refused call returns None, which the screens show
as "not connected". The live connection needs an owner device enrolled with the Core (the outside step, not this module).
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src"), str(Path(__file__).resolve().parents[1] / "client")]
from atlas_client import AtlasClient, ClientError  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

WEBSITE_CLIENT = "atlas-website"
FETCH_PATHS = frozenset(
    {
        "/v1/health/summary",
        "/v1/finance/summary",
        "/v1/consent",
        "/v1/photos/timeline",
        "/v1/settings/public-research",
        "/v1/occasions",
        "/v1/occasions/drafts",
        "/v1/occasions/preferences",
    }
)
CONSENT_PATH = "/v1/consent"
ENABLEABLE = frozenset({"documents", "finance", "health", "photos"})
NONCE = re.compile(r"[A-Za-z0-9_-]{8,64}")
POST_PATHS = frozenset(
    {
        "/v1/travel/compare",
        "/v1/index/run",
        "/v1/index/documents-folder",
        "/v1/settings/public-research",
        "/v1/fetch",
        "/v1/tasks",
        "/v1/occasions/date",
        "/v1/occasions/preference",
        "/v1/occasions/done",
        "/v1/occasions/reschedule",
        "/v1/occasions/draft",
        "/v1/occasions/draft/open",
        "/v1/occasions/draft/discard",
        "/v1/occasions/held/discard",
        "/v1/occasions/draft/edit",
    }
)
TASK_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
APPLE_ACTIONS = frozenset(
    {"apple_reminders.create", "apple_reminders.complete", "apple_notes.create", "apple_notes.append"}
)  # APL-01: the only gateway actions the website may run
ACTION_ID = re.compile(r"[0-9a-f]{16}")  # a task id from the Core; only this shape is ever put in a path
SEED_BYTES = 32


class LinkError(Exception):
    """The owner's key file cannot be used. The message names the fix and never shows key material."""


def load_owner_key(path: Path) -> Ed25519PrivateKey:
    """The owner's Ed25519 seed (32 raw bytes). Opened without following links, then checked on the open file itself: a regular file, owned by this user, private (no group or other access)."""
    refused = "The key file cannot be read, or it is not a private file (mode 600) that you own."
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise LinkError(refused) from None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise LinkError(refused)
        seed = handle.read(SEED_BYTES + 1)
    if len(seed) != SEED_BYTES:
        raise LinkError("The key file has the wrong length.")
    return Ed25519PrivateKey.from_private_bytes(seed)


class CoreLink:
    """The three website calls. Each returns the Core's JSON object, or None when the Core cannot answer or refuses."""

    def __init__(self, client: AtlasClient) -> None:
        self._client = client

    def task(self, task_id: str, part: str) -> dict[str, Any] | None:
        """The owner's own task: its record ("" part), its answer ("answer") or what was found without a model ("found"). Signed GET only."""
        if part not in ("", "answer", "found") or not TASK_ID.fullmatch(task_id):
            return None
        try:
            value = self._client.get(f"/v1/tasks/{task_id}" + (f"/{part}" if part else ""))
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def fetch(self, path: str) -> dict[str, Any] | None:
        if path not in FETCH_PATHS:
            return None
        try:
            value = self._client.get(path)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def enable(self, source: str, nonce: str) -> dict[str, Any] | None:
        """Turn one source on for the owner. Only sources in ENABLEABLE, with a fresh single-use nonce."""
        if source not in ENABLEABLE or not NONCE.fullmatch(nonce):
            return None
        try:
            value = self._client.enable_sources([source], nonce)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def apple_action(self, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Run one Apple Reminders or Notes change through the Core's Action Gateway (APL-01). Only the names in APPLE_ACTIONS are sent,
        each with a fresh idempotency key; every other action stays out of the website's reach."""
        if name not in APPLE_ACTIONS:
            return None
        body = {"action": name, "payload": dict(payload), "idempotency_key": secrets.token_urlsafe(24)}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def undo(self, action_id: str) -> dict[str, Any] | None:
        """Undo one action this site ran; the Core's gateway decides whether it can still be undone."""
        if not ACTION_ID.fullmatch(action_id):
            return None
        try:
            value = self._client.post_json("/v1/actions/undo", {"action_id": action_id})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        if path not in POST_PATHS:
            return None
        try:
            value = self._client.post_json(path, body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None


def connect(socket_path: Path, key_file: Path) -> CoreLink:
    """A link to the Core at `socket_path`, signed with the owner's key from `key_file`."""
    key = load_owner_key(key_file)
    return CoreLink(AtlasClient(str(socket_path), key, WEBSITE_CLIENT))
