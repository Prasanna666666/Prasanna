"""Test harness for the confined fetch worker: the worker itself, with the public address redirected to a local TLS server whose test certificate it trusts.

Arguments: port, CA file, then optionally `probe <canary file>` to report what the confined process can still do.
"""

from __future__ import annotations

import json
import socket
import ssl
import sys
from pathlib import Path

from atlas_core import egress, fetch_worker

PORT, CA = int(sys.argv[1]), sys.argv[2]
connect, context = socket.create_connection, ssl.create_default_context
egress.public_address = lambda host, resolve: True
socket.create_connection = lambda target, timeout=None: connect(("127.0.0.1", PORT), timeout=timeout)
ssl_data = Path(CA).read_text()  # the fixture's certificate lives outside the worker's allow-list, so it is read before confinement
ssl.create_default_context = lambda *a, **k: context(cadata=ssl_data)
fetch_worker.PORTS = (PORT,)


def _refused(action) -> bool:
    try:
        action()
    except PermissionError:
        return True
    return False


def probe(canary: str) -> int:
    other = socket.socket()
    other.bind(("127.0.0.1", 0))
    other.listen()
    confined = fetch_worker.confine()
    client = socket.socket()
    print(
        json.dumps(
            {
                "confined": confined,
                "read": _refused(lambda: Path(canary).read_text()),
                "write": _refused(lambda: Path(canary + ".new").write_text("x")),
                "other_port": _refused(lambda: client.connect(other.getsockname())),
                "listen": _refused(lambda: socket.socket().bind(("127.0.0.1", 0))),
                "local_socket": _refused(lambda: socket.socket(socket.AF_UNIX)),
            }
        )
    )
    return 0


raise SystemExit(probe(sys.argv[4]) if sys.argv[3:4] == ["probe"] else fetch_worker.main())
