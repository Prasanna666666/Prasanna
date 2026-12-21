"""SCR-06: the website's signed link to the Core (API 1.1, over the Core's local Unix socket).

The website never opens the Health, Finance or Travel stores. It asks the Core, through this link, for exactly three paths: the health summary,
the finance summary and a travel comparison. Every other path is refused here before anything is sent. The request is signed with the owner's key
(read from a private file the owner created), and the Core applies the owner's grants. A failed or refused call returns None, which the screens show
as "not connected". The live connection needs an owner device enrolled with the Core (the outside step, not this module).
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src"), str(Path(__file__).resolve().parents[1] / "client")]
from atlas_client import AtlasClient, ClientError  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

WEBSITE_CLIENT = "atlas-website"
FETCH_PATHS = frozenset({"/v1/health/summary", "/v1/finance/summary"})
POST_PATHS = frozenset({"/v1/travel/compare"})
SEED_BYTES = 32


class LinkError(Exception):
    """The owner's key file cannot be used. The message names the fix and never shows key material."""


def load_owner_key(path: Path) -> Ed25519PrivateKey:
    """The owner's Ed25519 seed (32 raw bytes). Refused unless it is a regular file, not a link, owned by this user, and private (no group or other access)."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise LinkError("The key file must be a private file (mode 600) that you own, and not a link.")
        seed = path.read_bytes()
    except OSError:
        raise LinkError("The key file cannot be read.") from None
    if len(seed) != SEED_BYTES:
        raise LinkError("The key file has the wrong length.")
    return Ed25519PrivateKey.from_private_bytes(seed)


class CoreLink:
    """The three website calls. Each returns the Core's JSON object, or None when the Core cannot answer or refuses."""

    def __init__(self, client: AtlasClient) -> None:
        self._client = client

    def fetch(self, path: str) -> dict[str, Any] | None:
        if path not in FETCH_PATHS:
            return None
        try:
            value = self._client.get(path)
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
