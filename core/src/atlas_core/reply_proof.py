"""Application authentication of paired-device replies; confidentiality still belongs to the transport."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping

WANT = "x-atlas-reply-proof"
SIGNATURE = "x-atlas-reply-signature"
PUBLIC_KEY = "x-atlas-reply-core-key"
_TOKEN = re.compile(r"[A-Za-z0-9._-]{8,120}\Z")
_REQ_SIG = re.compile(r"[A-Za-z0-9+/]{86}==\Z")
_METHODS = frozenset({"GET", "POST"})


def request_binding(method: str, target: str, headers: Mapping[str, str]) -> tuple[str, str] | None:
    """Return the client, nonce and signature from the request headers as a binding, or None if one is missing."""
    client, nonce, sign = (headers.get(name, "") for name in ("x-atlas-client", "x-atlas-nonce", "x-atlas-signature"))
    if headers.get(WANT) != "v1" or method not in _METHODS or not target.startswith("/v1/"):
        return None
    if not target.isascii() or any(ch.isspace() or ch < "!" or ch == "\x7f" for ch in target) or not _TOKEN.fullmatch(client) or not _TOKEN.fullmatch(nonce):
        return None
    return (client, nonce) if _REQ_SIG.fullmatch(sign) else None


def canonical_reply(  # noqa: PLR0913 - the exact wire binding requires each independent field
    method: str,
    target: str,
    client: str,
    nonce: str,
    request: bytes,
    status: int,
    version: str,
    *,
    response: bytes,
) -> bytes:
    """Build the canonical text of a reply from its fields, which the signature must cover exactly."""
    return "\n".join(
        (
            "atlas-core-reply/v1",
            method,
            target,
            client,
            nonce,
            hashlib.sha256(request).hexdigest(),
            str(status),
            version,
            hashlib.sha256(response).hexdigest(),
        )
    ).encode("ascii")
