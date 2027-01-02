"""Release qualification: one HTTPS GET to the reserved example domain, no owner data or settings."""

from __future__ import annotations

import json
import secrets
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .access import FakeOSPermissions
from .api import Request
from .app import Core, CoreConfig
from .designation import InMemoryAnchor
from .egress import AuditRecord, EgressGateway, Response, UrllibTransport
from .fetch_worker import IsolatedTransport
from .identity import ClientRegistry, sign_request
from .intelligence import RuntimeFailure
from .isolated import IsolatedEngine
from .mlx_runtime import MlxRuntime
from .models import Manifest

_HOST = "example.com"
_URL = "https://example.com/"
_OWNER = "atlas-release-web-owner"
_PHONE = "atlas-release-web-phone"
_READ = "/v1/web/read"
_HOSTS = "/v1/web/hosts"


class _OneAllowedRead:
    def __init__(self, transport: UrllibTransport | IsolatedTransport) -> None:
        self.transport = transport
        self.count = 0

    def get(self, url: str, max_bytes: int, *, address: str, deadline: float, still_allowed: Callable[[], None] | None = None) -> Response:
        """Return the fixed response for the single allowed URL; any other URL or a second request is refused."""
        if url != _URL or self.count != 0:
            raise RuntimeFailure("release_public_egress_unexpected_destination")
        self.count += 1
        return self.transport.get(url, max_bytes, address=address, deadline=deadline, still_allowed=still_allowed)


def _signed(
    core: Core, signer: Ed25519PrivateKey, client: str, method: str, path: str, *, payload: dict[str, str] | None = None, expected: int = 200
) -> dict[str, Any]:
    raw = b"" if payload is None else json.dumps(payload).encode("utf-8")
    headers = sign_request(signer, client, method, path, raw, datetime.now(UTC), version="1.1")
    reply = core.api.handle(Request(method, path, headers, raw)).for_delivery()
    if reply.status != expected:
        raise RuntimeFailure("release_public_egress_wrong_gate")
    value = json.loads(reply.body)
    if not isinstance(value, dict):
        raise RuntimeFailure("release_public_egress_bad_reply")
    return value


def verify_packaged_public_egress(
    *,
    transport: UrllibTransport | IsolatedTransport | None = None,
    resolve: Callable[[str], Iterable[str]] | None = None,
) -> None:
    """Check deny, allow exactly one, and revoke using a temporary signed-owner Core."""
    counted = _OneAllowedRead(transport or IsolatedTransport())
    audit: list[AuditRecord] = []
    gateway = EgressGateway(counted, resolve=resolve, audit=audit.append) if resolve is not None else EgressGateway(counted, audit=audit.append)
    owner = Ed25519PrivateKey.from_private_bytes(secrets.token_bytes(32))
    phone = Ed25519PrivateKey.from_private_bytes(secrets.token_bytes(32))
    clients = ClientRegistry()
    clients.register(_OWNER, owner.public_key(), owner=True)
    clients.register(_PHONE, phone.public_key(), owner=False)
    with TemporaryDirectory(prefix="atlas-release-public-https-") as directory:
        root = Path(directory)
        core = Core(
            CoreConfig(
                data_dir=root / "core",
                socket_path=root / "unused.sock",
                task_key=secrets.token_hex(32),
                designation_key=secrets.token_hex(32),
                documents_key=secrets.token_hex(32),
                mail_key=secrets.token_hex(32),
                anchor=InMemoryAnchor(),
                os_permissions=FakeOSPermissions(),
                manifest=Manifest(()),
                model_record_key=secrets.token_bytes(32),
                runtime=MlxRuntime(IsolatedEngine("mlx")),
                clients=clients,
                web_public_pages=gateway,
            )
        )
        try:
            _exercise(core, owner, phone, counted, audit)
        finally:
            if not core.close():
                raise RuntimeFailure("release_public_egress_shutdown")


def _exercise(core: Core, owner: Ed25519PrivateKey, phone: Ed25519PrivateKey, counted: _OneAllowedRead, audit: list[AuditRecord]) -> None:
    request = {"url": _URL}
    if _signed(core, owner, _OWNER, "GET", _HOSTS) != {"hosts": []}:
        raise RuntimeFailure("release_public_egress_not_off_by_default")
    _signed(core, owner, _OWNER, "POST", _READ, payload=request, expected=403)
    _signed(core, owner, _OWNER, "POST", _HOSTS, payload={"host": _HOST})
    _signed(core, phone, _PHONE, "POST", _READ, payload=request, expected=403)
    if counted.count != 0:
        raise RuntimeFailure("release_public_egress_early_connection")
    page = _signed(core, owner, _OWNER, "POST", _READ, payload=request)
    if (
        page.get("url") != _URL
        or page.get("domain") != _HOST
        or page.get("trust") != "untrusted"
        or page.get("authority") != "none"
        or "Example Domain" not in page.get("text", "")
        or page.get("truncated") is not False
    ):
        raise RuntimeFailure("release_public_egress_bad_reply")
    _signed(core, owner, _OWNER, "POST", _HOSTS + "/remove", payload={"host": _HOST})
    _signed(core, owner, _OWNER, "POST", _READ, payload=request, expected=403)
    if counted.count != 1 or [(item.host, item.purpose, item.status) for item in audit] != [(_HOST, "owner_public_page", "ok")]:
        raise RuntimeFailure("release_public_egress_bad_audit")


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point for the release egress check; it takes no arguments and returns an exit code."""
    if sys.argv[1:] if argv is None else argv:
        return 2
    try:
        verify_packaged_public_egress()
    except (RuntimeFailure, OSError, ValueError):
        print("Atlas release public HTTPS qualification did not pass.", file=sys.stderr)
        return 1
    print("Atlas release public HTTPS qualification passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
